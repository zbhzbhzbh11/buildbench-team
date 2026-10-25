"""Bounded batches retain the critical prefix on partial worker failure."""
import inspect
import json
import unittest

from tools.evident_eval.trace_capture import TraceSession,MAX_RECORD,parse_record
from tools.evident_eval.tests.test_failure_index import command,later_stuck_parser,StuckSink


def wrong_sequence(raw,sequence):
    return parse_record(raw,sequence+1)


class TraceBatchTests(unittest.TestCase):
    def session(self,**kwargs):
        self.assertIn('parser_batch',inspect.signature(TraceSession).parameters,'bounded batch policy absent')
        session=TraceSession('batch',parser_batch=True,worker_policy='trusted_pre_target',**kwargs)
        self.addCleanup(session.close)
        return session

    def test_count_byte_bounds_order_and_sparse_chunk_flush(self):
        session=self.session()
        observations=[]
        def offer(record):
            observations.append((record.source_sequence,session.state.last_sequence))
            return False
        session.detail_offer=offer
        def chunks():
            yield command()+b'10 +++ exited with 7 +++\n'
            self.assertEqual(session.snapshot()['failures'][0]['exit_code'],7)
            yield b'10 close(3) = 0\n'*100
        session.consume_chunks(chunks())
        stats=session.snapshot()['capture']
        self.assertEqual(stats['records'],102)
        self.assertGreater(stats['parser_batches'],1)
        self.assertLess(stats['parser_batches'],102)
        self.assertLessEqual(stats['parser_batch_peak_records'],32)
        self.assertLessEqual(stats['parser_batch_peak_bytes'],65536)
        self.assertEqual(observations,[(i,i) for i in range(1,103)])

    def test_partial_batch_timeout_preserves_accepted_failure_and_gaps_rest(self):
        session=self.session(parser=later_stuck_parser,parser_timeout=.1,detail_sink=StuckSink())
        session.consume_chunks([command()+b'10 +++ exited with 7 +++\n'+b'10 close(3) = 0\n'*20])
        result=session.snapshot()
        self.assertEqual(result['failures'][0]['exit_code'],7)
        self.assertIn('critical_parser_unavailable',result['failures'][0]['missing_context'])
        self.assertEqual(result['capture']['records'],22)
        self.assertEqual(result['capture']['gap_records'],20)
        self.assertEqual(result['capture']['parser_status'],'timeout')

    def test_oversize_gap_keeps_batch_sequence_and_no_raw_secret(self):
        session=self.session()
        session.consume_chunks([command()+b'CANARY'*(MAX_RECORD//6+1)+b'\n'+b'10 +++ exited with 7 +++\n'])
        result=session.snapshot()
        self.assertEqual(result['capture']['records'],3)
        self.assertEqual(result['failures'][0]['sequence'],3)
        self.assertEqual(result['capture']['oversize_records'],1)
        self.assertNotIn('CANARY',json.dumps(result))

    def test_wire_boundary_and_original_framer_limit_select_protocol_once(self):
        session=self.session()
        # Wire just fits / just exceeds 64KiB including the 12-byte request header.
        session.prepare()
        session._queue_record(1,b'x'*(65536-12),65536-12)
        session._flush_batch()
        session._queue_record(2,b'x'*(65536-11),65536-11)
        # Existing frame limit includes the newline: 65536 is legal, 65537 is a gap.
        session.framer.sequence=2
        session.consume_chunks([b'x'*65535+b'\n',b'x'*65536+b'\n'])
        stats=session.snapshot()['capture']
        self.assertEqual(stats['records'],4)
        self.assertEqual(stats['parser_batches'],1)
        self.assertEqual(stats['parser_batch_peak_bytes'],65536)
        self.assertEqual(stats['parser_single_requests'],2)
        self.assertEqual(stats['oversize_records'],1)

    def test_bad_response_sequence_gaps_whole_unaccepted_batch(self):
        session=self.session(parser=wrong_sequence)
        session.consume_chunks([command()+b'10 +++ exited with 7 +++\n'])
        stats=session.snapshot()['capture']
        self.assertEqual(stats['parser_status'],'failed')
        self.assertEqual(stats['gap_records'],2)
        self.assertEqual(session.snapshot()['failures'],[])

    def test_batch_redactions_remain_private_before_critical_then_detail(self):
        session=self.session()
        payloads=[]
        session.detail_offer=lambda record:payloads.append(record.payload) or False
        session.consume_chunks([command(args='"ld", "--token", "CANARY-private", "CANARY-private"')+
                                b'10 +++ exited with 7 +++\n'])
        self.assertEqual(session.snapshot()['failures'][0]['exit_code'],7)
        self.assertNotIn('CANARY-private',json.dumps(session.snapshot()))
        self.assertFalse(any(b'CANARY-private' in payload for payload in payloads))
