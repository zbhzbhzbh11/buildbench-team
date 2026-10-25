"""Test-only fault entry. Executes the original CLI and production supervisor."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from tools.evident_eval import official_capture_entry,layered_official,build_evidence


def main():
    config=json.loads(Path('/evident-joint-fixture.json').read_bytes())
    if config.get('late_conflict'):
        import hashlib
        target=layered_official.run_target
        def late_target(spec,writer,cancel):
            initial=target(spec,writer,cancel)
            assert initial['result_known'] and initial['exit_code']==0
            document=json.loads(writer.raw_path.read_bytes());document['payload']['exit_code']=7
            document['sha256']=hashlib.sha256(json.dumps(document['payload'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            writer.raw_path.write_text(json.dumps(document))
            refreshed=target(spec,writer,cancel)
            Path(writer.path).parent.joinpath('late-conflict.json').write_text(json.dumps(dict(initial=initial,refreshed=refreshed)))
            return refreshed
        layered_official.run_target=late_target
    if config.get('detail_pressure'):
        from tools.evident_eval import trace_channels
        from tools.evident_eval.trace_capture import DetailedRecord
        original_sink=trace_channels.DetailedTraceSink
        class PressureSink(original_sink):
            def __init__(self,directory,*args,**kwargs):
                super().__init__(directory,*args,**kwargs)
                # Independent controlled sanitized source, not target syscalls.
                payload=b'{"synthetic_noise":"'+b'x'*60000+b'"}'
                count=64*1024**2//len(payload)+2
                for sequence in range(1,count+1):self.write(DetailedRecord(sequence,len(payload),len(payload),payload))
                record=trace_channels.read_trace(directory)['summary']
                assert record['input_bytes']>64*1024**2 and record['dropped_records']>0
                assert sum(p.stat().st_size for p in Path(directory).glob('*.bin'))<=16*1024**2
                Path(directory).parent.joinpath('synthetic-detail-pressure.json').write_text(json.dumps(record,indent=2))
        trace_channels.DetailedTraceSink=PressureSink
    install=layered_official.install_official_hooks
    def bind(cli,identity,tools):
        capture=install(cli,identity,tools)
        if config.get('observer_fail'):capture.native_tools=('/bin/false',)
        original=cli.run_build
        def run(manifest,case_root,workspace,log_path,*args,**kwargs):
            if config.get('view_fail'):Path(log_path).parent.parent.joinpath('agent-build-view.log').mkdir()
            if config.get('receipt_fail'):
                writer=build_evidence.OutcomeWriter(Path(log_path).parent/'target-outcome.json')
                writer.raw_path.mkdir(parents=True)
            if config.get('cancel_reentry'):
                import threading,time,os,signal
                def cancel_after_child():
                    until=time.monotonic()+45
                    while not Path(log_path).parent.joinpath('synthetic-child-pid').exists() and time.monotonic()<until:time.sleep(.02)
                    os.kill(os.getpid(),signal.SIGTERM)
                thread=threading.Thread(target=cancel_after_child,daemon=True);thread.start()
                result=original(manifest,case_root,workspace,log_path,*args,**kwargs)
                thread.join(1)
                assert not thread.is_alive()
                fact=dict(capture.outcome)
                repeated=original(manifest,case_root,workspace,log_path,*args,**kwargs)
                assert capture.outcome==fact and fact['control_state']=='cancelled'
                pid=int(Path(log_path).parent.joinpath('synthetic-child-pid').read_text())
                proc=Path('/proc')/str(pid)/'stat'
                assert not proc.exists() or proc.read_text().rsplit(')',1)[1].split()[0]=='Z'
                Path(log_path).parent.joinpath('cancel-reentry.json').write_text(json.dumps(dict(outcome=fact,
                    repeated_exit=repeated.exit_code,starts=Path('/evident-joint-starts').read_text().splitlines(),descendant_alive=False)))
                return result
            return original(manifest,case_root,workspace,log_path,*args,**kwargs)
        cli.run_build=run
        if config.get('channel_fail'):
            send=capture.sender.send
            capture.sender.send=lambda kind,**kw: False if kind in ('terminal','official_result') else send(kind,**kw)
        return capture
    layered_official.install_official_hooks=bind
    if 'conflicting_receipt_exit' in config:
        root=Path('/tmp/evident-joint-supervisor');root.mkdir()
        source=str(Path(__file__).resolve().parents[3])
        script=('import sys\nsys.path.insert(0,'+repr(source)+')\n'
            'from tools.evident_eval import build_supervisor as s\n'
            'original=s.OutcomeWriter.publish\n'
            'def publish(self,kind,payload):\n'
            ' if kind=="terminal" and payload.get("result_known"):\n'
            '  payload={**payload,"exit_code":'+repr(config['conflicting_receipt_exit'])+',"signal":None,"terminal_kind":"exit"}\n'
            ' return original(self,kind,payload)\n'
            's.OutcomeWriter.publish=publish\ns.main()\n')
        (root/'build_supervisor.py').write_text(script)
        build_evidence.__file__=str(root/'build_evidence.py')
    return official_capture_entry.main()


if __name__=='__main__':raise SystemExit(main())
