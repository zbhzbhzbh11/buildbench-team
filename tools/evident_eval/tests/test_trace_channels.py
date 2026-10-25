"""Offline channel tests; all pressure files live on Linux temporary ext4."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from unittest import mock

from tools.evident_eval.trace_capture import DetailedRecord

MIB = 1024 * 1024


class SlowLog:
    def __init__(self, directory):
        self.directory = directory
    def write(self, data, offset=None):
        time.sleep(30)
    def finish(self, **kwargs):
        pass


class ExceptionalLog:
    def __init__(self, directory, stage):
        self.directory, self.stage = directory, stage
    def write(self, data, offset=None):
        if self.stage == 'write':
            raise ValueError('CANARY-exception-before-save')
        with open(Path(self.directory)/'saved.log','ab') as f:
            f.write(data)
    def finish(self, **kwargs):
        if self.stage == 'finish':
            raise ValueError('CANARY-finish-exception')
        return dict(failure='worker_failed',log_complete=False)


@contextmanager
def receipt_writes(mode, successful_opens=0):
    original = Path.open
    opens = 0
    class File:
        def __init__(self, raw):
            self.raw, self.writes = raw, 0
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.raw.close()
        def write(self, data):
            self.writes += 1
            if mode == 'zero':
                return 0
            if mode == 'negative':
                return -1
            if mode == 'none':
                return None
            if mode == 'error' and self.writes > 1:
                raise OSError(28,'CANARY-receipt-error')
            return self.raw.write(data[:7])
    def opened(path, *args, **kwargs):
        nonlocal opens
        raw=original(path,*args,**kwargs)
        if path.name in ('build-log-summary.tmp','trace-summary.tmp'):
            opens += 1
            if opens > successful_opens:
                return File(raw)
        return raw
    with mock.patch.object(Path,'open',opened):
        yield


def observer(window):
    needle = b'OFFICIAL-MARKER'
    at = window.raw.find(needle)
    return [] if at < 0 else [('marker', window.start + at, window.start + at + len(needle))]


def hang_observer(window):
    time.sleep(30)
    return []


class ChannelsTests(unittest.TestCase):
    def setUp(self):
        try:
            self.mod = importlib.import_module('tools.evident_eval.trace_channels')
        except ModuleNotFoundError:
            self.fail('new trace_channels API is absent')
        self.temp = tempfile.TemporaryDirectory(prefix='t3-', dir='/tmp')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def detail(self, **kwargs):
        return self.mod.DetailedTraceSink(self.root / 'trace', **kwargs)

    def test_detail_default_64m_pressure_complete_records_and_restart_receipt(self):
        sink = self.detail()
        payload = b'{"safe":"' + b'a' * 60000 + b'"}\n'
        count = 64 * MIB // len(payload) + 2
        for seq in range(1, count + 1):
            sink.write(DetailedRecord(seq, len(payload) + 17, len(payload), payload))
        # No close: T2's worker may be terminated here. All confirmed records on disk.
        result = self.mod.read_trace(self.root / 'trace')
        records, summary = result['records'], result['summary']
        self.assertEqual(summary['input_bytes'], count * (len(payload) + 17))
        self.assertEqual(summary['sanitized_bytes'], count * len(payload))
        self.assertEqual(records[0]['sequence'], 1)
        self.assertEqual(records[-1]['sequence'], count)
        self.assertGreater(records[-1]['sequence'] - records[-2]['sequence'], 0)
        self.assertLess(sum(p.stat().st_size for p in (self.root/'trace').glob('*.bin')), 16*MIB+1)
        self.assertEqual(summary['retained_bytes'], sum(len(r['payload']) for r in records))
        self.assertEqual(summary['dropped_bytes'], summary['sanitized_bytes']-summary['retained_bytes'])
        self.assertEqual(summary['dropped_records'], count-len(records))
        self.assertFalse(summary['stream_closed'])
        self.assertTrue(summary['trace_truncated'])
        self.assertFalse(summary['context_complete'])
        self.assertLess((self.root/'trace'/'trace-summary.json').stat().st_size, 65537)

    def test_detail_small_rollover_sequences_redaction_and_eof(self):
        sink = self.detail(head_bytes=128, tail_bytes=256)
        for seq in [1, 2, 6, 7, 8, 9]:
            sink.write(DetailedRecord(seq, 1000, 30, b'x'*30))
        sink.finish(stream_closed=True)
        result = self.mod.read_trace(self.root/'trace')
        seqs = [r['sequence'] for r in result['records']]
        self.assertEqual(seqs[0], 1)
        self.assertEqual(seqs[-1], 9)
        self.assertEqual(result['summary']['source_gap_records'], 3)
        self.assertEqual(result['summary']['input_bytes'], 6000)
        self.assertEqual(result['summary']['sanitized_bytes'], 180)
        self.assertTrue(result['summary']['stream_closed'])
        self.assertFalse(result['summary']['context_complete'])

    def test_detail_rejects_oversize_mismatch_and_integer_overflow_without_raw(self):
        sink = self.detail()
        for rec in [DetailedRecord(1, 70000, 70000, b'SECRET'*12000),
                    DetailedRecord(2, 9, 8, b'bad'),
                    DetailedRecord(2**64, 2, 2, b'ok')]:
            with self.assertRaises((ValueError, OverflowError)):
                sink.write(rec)
        self.assertFalse(any(b'SECRET' in p.read_bytes() for p in (self.root/'trace').glob('*')))

    def test_detail_write_fault_has_unconfirmed_receipt_no_exception_text(self):
        sink = self.detail(head_bytes=128, tail_bytes=256)
        sink.write(DetailedRecord(1, 2, 2, b'ok'))
        with unittest.mock.patch('os.pwrite', side_effect=OSError(28, 'SECRET')):
            with self.assertRaises(OSError):
                sink.write(DetailedRecord(2, 2, 2, b'xx'))
        data = (self.root/'trace'/'trace-summary.json').read_bytes()
        self.assertNotIn(b'SECRET', data)
        self.assertTrue(json.loads(data)['unconfirmed'])
        with self.assertRaises(ValueError):
            sink.write(DetailedRecord(3,2,2,b'yy'))

    def test_log_gap_counts_actual_sink_input_and_trailing_drop_cannot_publish_complete(self):
        sink=self.mod.BuildLogSink(self.root/'gap',limit_bytes=64,tail_bytes=16)
        sink.write(b'hello',10)
        s=sink.finish(stream_closed=True,source_bytes=20)
        self.assertEqual(s['input_bytes'],5)
        self.assertEqual(s['stream_bytes'],20)
        self.assertEqual(s['missing_input_bytes'],15)
        self.assertFalse(s['log_complete'])
        self.assertFalse(s['status_evidence']['complete'])
        self.assertEqual(s['fragments'],[])
        sink=self.mod.BuildLogSink(self.root/'tailgap',limit_bytes=64,tail_bytes=16)
        sink.write(b'hello')
        s=sink.finish(stream_closed=True,source_bytes=10)
        self.assertFalse(s['log_complete'])
        self.assertEqual(s['missing_input_bytes'],5)

    def test_real_permission_failure_and_private_filesystem_exhaustion(self):
        script = '''
import json,os,pathlib,subprocess,sys,tempfile
from tools.evident_eval.trace_channels import BuildLogSink,DetailedTraceSink
base=pathlib.Path(tempfile.mkdtemp(prefix='t3-fault-',dir='/tmp'))
os.chmod(base,0o777)
if sys.argv[1]=='permission':
    sink=BuildLogSink(base/'log',limit_bytes=65536,tail_bytes=8192)
    os.chmod(base/'log',0o555)
    os.chmod(base/'log'/'build.log',0o444)
    os.seteuid(65534)
    sink.write(b'x'*100000)
    s=sink.finish(stream_closed=True)
    assert s['failure']=='write_failed' and s['input_bytes']==100000 and not s['log_complete']
    trace=DetailedTraceSink(base/'log'/'forbidden-trace')
    from tools.evident_eval.trace_capture import DetailedRecord
    try: trace.write(DetailedRecord(1,2,2,b'ok'))
    except PermissionError: pass
    else: raise AssertionError('trace permission unexpectedly allowed')
    os.seteuid(0)
else:
    subprocess.run(['mount','-t','tmpfs','-o','size=1m','tmpfs',str(base)],check=True)
    sink=BuildLogSink(base/'log',limit_bytes=4*1024*1024,tail_bytes=1024)
    for i in range(32): sink.write(b'x'*65536)
    s=sink.finish(stream_closed=True)
    assert s['failure']=='write_failed' and s['input_bytes']==2097152 and not s['log_complete']
    # A separately budgeted result receipt shares the exhausted physical FS.
    try:
        with (base/'independent-result.json').open('wb') as f: f.write(b'fact'*65536)
    except OSError as e:
        assert e.errno==28
    else: raise AssertionError('shared filesystem was not exhausted')
    trace=DetailedTraceSink(base/'trace')
    from tools.evident_eval.trace_capture import DetailedRecord
    try: trace.write(DetailedRecord(1,2,2,b'ok'))
    except OSError as e: assert e.errno==28
    else: raise AssertionError('trace shared filesystem was not exhausted')
    subprocess.run(['umount',str(base)],check=True)
import shutil
shutil.rmtree(base)
print('actual-'+sys.argv[1]+'-verified')
'''
        for fault in ['permission','full']:
            command=[sys.executable,'-c',script,fault]
            if fault=='full':
                command=['unshare','-m','--propagation','private',*command]
            result=subprocess.run(command,capture_output=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
            self.assertIn(b'verified',result.stdout)

    def test_log_default_256m_boundary_then_overflow_exact_ranges_and_hash(self):
        sink = self.mod.BuildLogSink(self.root/'log')
        chunk = b'a'*MIB
        for _ in range(256):
            sink.write(chunk)
        self.assertEqual((self.root/'log'/'build.log').stat().st_size, 256*MIB)
        for _ in range(64):
            sink.write(b'b'*MIB)
        sink.write(b'ERROR end\xff\n')
        summary = sink.finish(stream_closed=True)
        self.assertFalse((self.root/'log'/'build.log').exists())
        self.assertFalse(summary['log_complete'])
        self.assertEqual(summary['input_bytes'], 320*MIB+11)
        self.assertEqual(summary['retained_bytes'], 256*MIB)
        self.assertEqual(summary['dropped_bytes'], 64*MIB+11)
        self.assertEqual(summary['fragments'][0]['ranges'], [[0, 224*MIB]])
        self.assertEqual(summary['fragments'][1]['ranges'], [[288*MIB+11,320*MIB+11]])
        for fragment in summary['fragments']:
            data = (self.root/'log'/fragment['path']).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), fragment['sha256'])
        self.assertTrue((self.root/'log'/'build.tail.log').read_bytes().endswith(b'ERROR end\xff\n'))
        self.assertEqual(sum(p.stat().st_size for p in (self.root/'log').glob('*.log')),256*MIB)

    def test_log_small_original_format_offsets_many_rollovers_and_partial(self):
        sink = self.mod.BuildLogSink(self.root/'log', limit_bytes=64, tail_bytes=16)
        for part in [b'A'*48, b'B'*16, b'C'*16, b'D'*16, b'E'*16, b'partial']:
            sink.write(part)
        s = sink.finish(stream_closed=False)
        self.assertEqual((self.root/'log'/'build.head.log').read_bytes(), b'A'*48)
        self.assertEqual((self.root/'log'/'build.tail.log').read_bytes(), b'E'*9+b'partial')
        self.assertEqual(s['fragments'][1]['ranges'], [[55+48,119]])
        self.assertEqual(s['dropped_bytes'],55)
        self.assertFalse(s['stream_closed'])

    def test_log_known_secret_across_chunks_never_persisted_and_counts(self):
        sink = self.mod.BuildLogSink(self.root/'log', known_secrets=[b'CANARY-SECRET'])
        sink.write(b'first CANARY-')
        sink.write(b'SECRET last\n')
        s = sink.finish(stream_closed=True)
        self.assertEqual((self.root/'log'/'build.log').read_bytes(), b'first ************* last\n')
        self.assertEqual(s['input_bytes'],25)
        self.assertEqual(s['sanitized_bytes'],25)
        self.assertTrue(s['content_redacted'])
        self.assertFalse(any(b'CANARY-SECRET' in p.read_bytes() for p in (self.root/'log').iterdir()))

    def test_status_exact_raw_windows_split_utf8_and_marker_and_overflow(self):
        status = self.mod.StatusEvidence(observer, chunk_bytes=16)
        data = b'\xe4\xbd\xa0\xff OFFICIAL-MARKER!'
        for at in range(0, len(data),3):
            status.feed(data[at:at+3],at)
        status.finish()
        s = status.snapshot()
        self.assertTrue(s['capable'])
        self.assertTrue(s['complete'])
        e = s['evidence'][0]
        self.assertEqual(e['range'],[5,20])
        self.assertEqual(e['sha256'],hashlib.sha256(b'OFFICIAL-MARKER').hexdigest())
        broken = self.mod.StatusEvidence(lambda w: [('marker',-1,999999)])
        broken.feed(b'ok',0)
        broken.finish()
        self.assertFalse(broken.snapshot()['complete'])
        self.assertEqual(broken.snapshot()['evidence'],[])

    def test_status_exception_and_large_evidence_do_not_leak(self):
        def bad(w):
            raise ValueError('CANARY-SECRET')
        status = self.mod.StatusEvidence(bad)
        status.feed(b'CANARY-SECRET',0)
        status.finish()
        self.assertNotIn('CANARY',json.dumps(status.snapshot()))
        self.assertFalse(status.snapshot()['complete'])
        def endless(w):
            while True:
                yield ('marker',w.start,w.start+1)
        status = self.mod.StatusEvidence(endless)
        status.feed(b'x',0)
        status.finish()
        self.assertFalse(status.snapshot()['complete'])
        self.assertLess(len(json.dumps(status.snapshot())),65537)

    def test_status_incremental_utf8_exact_decoded_ranges_no_redecode_replacement(self):
        seen=[]
        status=self.mod.StatusEvidence(lambda w: seen.append(w) or [],chunk_bytes=2,overlap_bytes=4)
        raw='你好'.encode()+b'\xe4'
        status.feed(raw[:1],0)
        status.feed(raw[1:],1)
        status.finish()
        self.assertEqual(''.join(w.text for w in seen),'你好\ufffd')
        self.assertEqual([w.decoded_range for w in seen if w.text],[(0,3),(3,6),(6,7)])
        for window in seen:
            self.assertEqual(raw[window.start:window.end],window.raw)

    def test_detail_final_source_gaps_and_bad_encoding_partial_cannot_be_complete(self):
        from tools.evident_eval.trace_capture import BoundedFramer,parse_record
        from dataclasses import asdict
        sink=self.detail()
        gaps=[]
        def emit(seq,raw,n):
            payload=json.dumps(asdict(parse_record(raw,seq))).encode()
            sink.write(DetailedRecord(seq,n,len(payload),payload))
        frame=BoundedFramer(emit,lambda seq,n,reason:gaps.append((seq,n,reason)))
        frame.feed(b'1 unknown \xff\n'+b'SECRET'*20000+b'\n1 <... execve resumed>')
        frame.finish()
        self.assertEqual([g[2] for g in gaps],['oversize_record','partial_record'])
        s=sink.finish(stream_closed=True,source_sequence=3,source_input_bytes=120035)
        self.assertEqual(s['source_gap_records'],2)
        self.assertEqual(s['source_input_bytes'],120035)
        self.assertTrue(s['trace_truncated'])
        self.assertFalse(s['context_complete'])
        self.assertFalse(any(b'SECRET' in p.read_bytes() for p in (self.root/'trace').glob('*')))

    def test_actual_t2_worker_incremental_files_survive_termination_without_close(self):
        from tools.evident_eval.trace_capture import TraceSession
        sink=self.detail()
        session=TraceSession('t3-worker',detail_sink=sink)
        session.prepare()
        try:
            session.framer.feed(b'91 execve("/bin/cc", ["cc"], []) = 0\n91 +++ exited with 7 +++\n')
            until=time.monotonic()+3
            while time.monotonic()<until:
                if getattr(session,'detail_written').value==2:
                    break
                time.sleep(.01)
            self.assertEqual(session.detail_written.value,2)
        finally:
            session.close()
        recovered=self.mod.read_trace(self.root/'trace')
        self.assertEqual([r['sequence'] for r in recovered['records']],[1,2])
        self.assertFalse(recovered['summary']['stream_closed'])
        self.assertFalse(recovered['summary']['unconfirmed'])

    def test_pump_hung_status_callback_keeps_source_fd_open_and_bounded_cancel(self):
        sink=self.mod.BuildLogSink(self.root/'hang',status_observer=self.mod.StatusEvidence(hang_observer))
        r,w=os.pipe()
        writer=subprocess.Popen([sys.executable,'-c','import os; os.write(1,b"x"*1048576)'],stdout=w)
        os.close(w)
        pump=self.mod.BuildLogPump(sink)
        result=pump.drain(r,deadline=time.monotonic()+3)
        self.assertEqual(writer.wait(timeout=2),0)
        self.assertEqual(result['input_bytes'],MIB)
        self.assertFalse(result['log_complete'])
        self.assertTrue(result['unconfirmed_bytes'])
        self.assertFalse(pump.process.is_alive())
        # Caller still owns read end; drain did not close it during degradation.
        self.assertEqual(os.read(r,1),b'')
        os.close(r)

    def test_log_full_and_permission_failures_drain_no_raw_errors(self):
        for fault in [OSError(28,'CANARY'),PermissionError(13,'CANARY')]:
            directory = self.root/str(fault.errno)
            sink = self.mod.BuildLogSink(directory,limit_bytes=64,tail_bytes=16)
            with unittest.mock.patch('os.pwrite',side_effect=fault):
                sink.write(b'a'*100)
            sink.write(b'b'*100)
            s = sink.finish(stream_closed=True)
            self.assertFalse(s['log_complete'])
            self.assertEqual(s['input_bytes'],200)
            self.assertNotIn('CANARY',json.dumps(s))

    def test_pump_real_writer_survives_slow_worker_no_pipe_or_thread_leak(self):
        readfd, writefd = os.pipe()
        writer = subprocess.Popen([sys.executable,'-c',
            'import os; d=b"z"*65536\nfor i in range(1024): os.write(1,d)'],stdout=writefd)
        os.close(writefd)
        before = threading.active_count()
        pump = self.mod.BuildLogPump(SlowLog(str(self.root/'slow')), queue_packets=4)
        started=time.monotonic()
        s=pump.drain(readfd, deadline=time.monotonic()+10)
        os.close(readfd)
        writer.wait(timeout=2)
        self.assertEqual(writer.returncode,0)
        self.assertEqual(s['input_bytes'],64*MIB)
        self.assertGreater(s['dropped_bytes'],0)
        self.assertLess(time.monotonic()-started,10)
        self.assertFalse(pump.process.is_alive())
        self.assertEqual(threading.active_count(),before)
        self.assertFalse(s['log_complete'])

    def test_pump_normal_worker_eof_confirmation_and_fault_worker(self):
        for error in [False,True]:
            directory = self.root/str(error)
            directory.mkdir()
            sink = self.mod.BuildLogSink(directory,limit_bytes=64,tail_bytes=16)
            if error:
                (directory/'build.log').unlink()
                (directory/'build.log').mkdir()
            r,w=os.pipe()
            os.write(w,b'hello\xff\n')
            os.close(w)
            pump=self.mod.BuildLogPump(sink)
            s=pump.drain(r,deadline=time.monotonic()+5)
            os.close(r)
            self.assertEqual(s['input_bytes'],7)
            self.assertFalse(pump.process.is_alive())
            self.assertEqual(s['log_complete'],not error)

    def test_fix1_generic_write_finish_failures_never_acknowledge_offered_bytes(self):
        for stage in ['write','finish','invalid_summary']:
            with self.subTest(stage=stage):
                directory=self.root/stage
                directory.mkdir()
                r,w=os.pipe()
                os.write(w,b'small proof')
                os.close(w)
                pump=self.mod.BuildLogPump(ExceptionalLog(str(directory),stage))
                try:
                    result=pump.drain(r,deadline=time.monotonic()+3)
                finally:
                    os.close(r)
                self.assertTrue(result['stream_closed'])
                self.assertEqual(result['input_bytes'],11)
                self.assertEqual(result['offered_bytes'],11)
                self.assertFalse(result['worker_confirmed'])
                self.assertEqual(result['unconfirmed_bytes'],11)
                self.assertIsNone(result.get('persisted_bytes','missing'))
                self.assertEqual(result.get('worker_consumed_bytes'),11)
                self.assertEqual(result.get('worker_write_completed_bytes'),0 if stage=='write' else 11)
                self.assertFalse(result['log_complete'])
                self.assertNotIn('CANARY',json.dumps(result))
                self.assertFalse(pump.process.is_alive())
                self.assertEqual((directory/'saved.log').exists(),stage!='write')

    def test_fix1_terminal_ack_distinguishes_consumed_and_saved_bytes(self):
        for fail in [False,True]:
            directory=self.root/str(fail)
            sink=self.mod.BuildLogSink(directory)
            if fail:
                (directory/'build.log').unlink()
                (directory/'build.log').mkdir()
            r,w=os.pipe()
            os.write(w,b'small proof')
            os.close(w)
            pump=self.mod.BuildLogPump(sink)
            try:
                result=pump.drain(r,deadline=time.monotonic()+3)
            finally:
                os.close(r)
            self.assertTrue(result['worker_confirmed'])
            self.assertEqual(result['worker_consumed_bytes'],11)
            self.assertEqual(result['worker_write_completed_bytes'],11)
            self.assertEqual(result['unconfirmed_bytes'],0)
            self.assertEqual(result['persisted_bytes'],None if fail else 11)
            self.assertEqual(result['log_complete'],not fail)

    def test_fix1_receipt_repeated_short_writes_publish_full_valid_json(self):
        sink=self.mod.BuildLogSink(self.root/'log')
        sink.write(b'abc')
        with receipt_writes('short'):
            summary=sink.finish(stream_closed=True)
        self.assertTrue(summary['log_complete'])
        self.assertEqual(json.loads((self.root/'log'/'build-log-summary.json').read_bytes()),summary)
        detail=self.detail()
        with receipt_writes('short'):
            detail.write(DetailedRecord(1,2,2,b'ok'))
        recovered=self.mod.read_trace(self.root/'trace')
        self.assertEqual(recovered['records'][0]['payload'],b'ok')
        self.assertFalse(recovered['summary']['unconfirmed'])

    def test_fix1_receipt_zero_negative_none_error_preserve_previous_unconfirmed(self):
        for mode in ['zero','negative','none','error']:
            with self.subTest(mode=mode):
                directory=self.root/mode
                sink=self.mod.BuildLogSink(directory)
                sink.write(b'abc')
                # Allow write-ahead publication; fail final receipt publication.
                with receipt_writes(mode,successful_opens=1):
                    summary=sink.finish(stream_closed=True)
                self.assertFalse(summary['log_complete'])
                self.assertTrue(summary['unconfirmed'])
                self.assertEqual(summary['failure'],'write_failed')
                disk=json.loads((directory/'build-log-summary.json').read_bytes())
                self.assertTrue(disk['unconfirmed'])
                self.assertFalse(disk['log_complete'])
                self.assertNotIn('CANARY',json.dumps(disk))

    def test_fix1_trace_receipt_failure_keeps_write_ahead_and_recovery_unavailable(self):
        sink=self.detail()
        sink.write(DetailedRecord(1,2,2,b'ok'))
        with receipt_writes('zero',successful_opens=1):
            with self.assertRaises(OSError):
                sink.write(DetailedRecord(2,2,2,b'xx'))
        result=self.mod.read_trace(self.root/'trace')
        self.assertTrue(result['summary']['unconfirmed'])
        self.assertEqual(result['records'],[])

    def test_compression_post_finish_budget_failure_hash_and_original_preserved(self):
        sink=self.mod.BuildLogSink(self.root/'log',limit_bytes=64,tail_bytes=16)
        sink.write(b'a'*100)
        sink.finish(stream_closed=True)
        summary=sink.compress(deadline=time.monotonic()+5)
        self.assertEqual(summary['status'],'complete')
        import gzip
        for f in summary['fragments']:
            raw=(self.root/'log'/f['source']).read_bytes()
            self.assertEqual(gzip.decompress((self.root/'log'/f['path']).read_bytes()),raw)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),f['uncompressed_sha256'])
        self.assertEqual(sink.compress(deadline=time.monotonic()-1)['status'],'budget_exhausted')

    def test_compression_failure_cancel_and_changed_source_are_honest(self):
        sink=self.mod.BuildLogSink(self.root/'log',limit_bytes=64,tail_bytes=16)
        sink.write(b'a'*100)
        sink.finish(stream_closed=True)
        (self.root/'log'/'build.head.log.gz.partial').mkdir()
        self.assertEqual(sink.compress(deadline=time.monotonic()+5)['status'],'failed')
        self.assertEqual(sink.compress(deadline=time.monotonic()+5,cancel=lambda:True)['status'],'cancelled')
        (self.root/'log'/'build.head.log.gz.partial').rmdir()
        (self.root/'log'/'build.head.log').write_bytes(b'b'*48)
        self.assertEqual(sink.compress(deadline=time.monotonic()+5)['status'],'failed')
        self.assertFalse((self.root/'log'/'build.head.log.gz').exists())

    def test_status_many_windows_stats_stay_in_atomic_64k_total_budget(self):
        def one(w):
            return [('marker',w.end-1,w.end)]
        status=self.mod.StatusEvidence(one,chunk_bytes=1,overlap_bytes=0)
        status.feed(b'x'*1000,0)
        status.finish()
        self.assertFalse(status.snapshot()['complete'])
        # Two receipts coexist during atomic replace; keep their combined <=64KiB.
        self.assertLess(len(json.dumps(status.snapshot()))*2+4096,65537)


if __name__ == '__main__':
    from unittest import mock
    unittest.main()
