"""Native source preparation only. No Agent, model, package build or mutation of inputs."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import time


def helper(name):
    path=Path(__file__).with_name(name+'.py')
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def prepare(request,job,*,executor=None):
    w=helper('worker');p=helper('vm_posix_archive');executor=executor or w.Executor()
    job=w.normal_path(job);route=request['route'];original=w.normal_path(Path(route['root'])/route['case_relative'])
    raw=dict(schema='evident-vm-receipt-v1',phase='source_preparation',source_preparation_only=True,
        Agent_executed=False,model_calls=0,Case_builds=0,request_sha256=hashlib.sha256(w.json.dumps(
            request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest(),
        status='environment_failure',returncode=2,files=[],started_at=time.time())
    for key in ('attempt_id','case_id','round','candidate_hash'):raw[key]=request[key]
    with w.held_lock(Path(request['serial_root'])/'.worker.lock'),w.held_lock(route['global_lock']) as lock_fd:
        first=w.probe_idle(executor,request)
        raw.update(vm_uuid=first['vm_uuid'],engine_id=first['engine_id'],boot_id=first['boot_id'])
        w.check_guest_resources()
        w.need(request.get('source_preparation_only') is True and request.get('Agent_executed') is False
            and request.get('model_permission') is False,'Native preparation authority changed')
        w.need(str(original).startswith('/opt/buildbench-local/') and '..' not in original.parts,
            'Native source outside reviewed material root')
        serial=Path(request['serial_root'])/'active.json'
        if serial.exists():
            claim=json.loads(serial.read_text());w.need(claim.get('state')=='completed','Unresolved build claim')
            receipt=Path(claim['job_dir'])/'receipt.json'
            w.need(receipt.is_file() and w.sha(receipt)==claim.get('receipt_sha256'),'Prior terminal receipt changed')
        before=w.inventory(original);modes=w.modes(original)
        w.need(before==request['case_inventory'],'Source preparation Case identity mismatch')
        source_rows=w.normalized_inventory(request['source_files'],key='name')
        w.need(w.inventory(original/'input')==source_rows,'Original input identity mismatch')
        dscs=[r for r in source_rows if r['path'].endswith('.dsc')]
        w.need(len(dscs)==1,'Exactly one original DSC required')
        auxiliary=w.verify_original_dsc(original/'input'/dscs[0]['path'],source_rows,w.inventory(original/'input'))
        w.write_json(job/'preparation-claim.json',dict(state='running',pid=os.getpid(),
            process_start_token=w.process_token(os.getpid()),request_sha256=raw['request_sha256']))
        try:
            code=executor.run(['/usr/bin/dpkg-source','-x',str(original/'input'/dscs[0]['path']),str(job/'source')],
                cwd=job,env=dict(os.environ),timeout=300,stdout=job/'extract.stdout.log',
                stderr=job/'extract.stderr.log',pass_fds=(lock_fd,))
            raw['returncode']=code
            w.need(code==0,'Native dpkg-source extraction failed')
            index=p.capture_trees({'source':job/'source'},job/'source.tar')
            p.restore_archive(job/'source.tar',job/'restored',expected=index['entries'],roots=['source'])
            restored=p.capture_trees({'source':job/'restored/source'},job/'roundtrip.tar')
            w.need(restored['entries']==index['entries'],'Native restored type/link/mode identity mismatch')
            source=p.source_inventory(index,'source')
            proof=dict(schema='buildbench-native-source-proof-v1',case_id=request['case_id'],
                tree_sha256=hashlib.sha256(p.encoded(source)).hexdigest(),source_inventory=source,source_index=index,
                restored_index_matches=True,Agent_executed=False,model_calls=0,Case_builds=0,
                source_files=request['source_files'],original_auxiliary_inputs=auxiliary,
                input_archive_sha256=request['input_archive_sha256'])
            w.write_json(job/'source-proof.json',proof)
            w.need(w.inventory(original)==before and w.modes(original)==modes,'Immutable source material changed')
            raw.update(status='passed',returncode=0)
        except Exception as error:
            raw.update(status='environment_failure',returncode=raw['returncode'] or 2,error=str(error))
        (job/'preparation.log').write_text('Native source preparation only; no Agent/model/build.\n'+
            '\n'.join((job/name).read_text(errors='replace') for name in ('extract.stdout.log','extract.stderr.log') if (job/name).exists()))
        final=w.probe_idle(executor,request);raw['final_probe']=final;raw['finished_at']=time.time()
        for name in ('source.tar','source-proof.json','extract.stdout.log','extract.stderr.log','preparation.log','preparation-claim.json'):
            path=job/name
            if path.is_file():raw['files'].append(dict(path=name,bytes=path.stat().st_size,sha256=w.sha(path)))
        w.write_json(job/'receipt.json',raw)
    return raw


def execute(request,job,*,executor=None):
    """A proven preparation precheck refusal also gets a terminal receipt."""
    try:return prepare(request,job,executor=executor)
    except Exception as error:
        import traceback
        w=helper('worker');job=w.normal_path(job);executor=executor or w.Executor()
        forbidden=('source','restored','preparation-claim.json','extract.stdout.log','extract.stderr.log','receipt.json')
        w.need(not any((job/name).exists() for name in forbidden),'Preparation outcome unknown; preserve claim')
        w.need(request.get('source_preparation_only') is True and request.get('Agent_executed') is False
            and request.get('model_permission') is False,'Preparation authority mismatch')
        with w.held_lock(Path(request['serial_root'])/'.worker.lock'),w.held_lock(request['route']['global_lock']):
            probe=w.probe_idle(executor,request)
            (job/'precheck-error.log').write_text(traceback.format_exc())
            raw=dict(schema='evident-vm-receipt-v1',phase='source_preflight',status='environment_failure',
                source_preparation_only=True,native_extraction_started=False,Agent_executed=False,model_calls=0,Case_builds=0,
                request_sha256=w.hashlib.sha256(w.json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest(),
                returncode=2,wrapper_returncode=2,extraction_returncode=None,error=str(error),final_probe=probe,
                vm_uuid=probe['vm_uuid'],engine_id=probe['engine_id'],files=[])
            for key in ('attempt_id','case_id','round','candidate_hash'):raw[key]=request[key]
            for path in sorted(job.iterdir()):
                if path.name=='transport.log':continue
                w.need(path.is_file() and not path.is_symlink(),'Unexpected preparation precheck output')
                raw['files'].append(dict(path=path.name,bytes=path.stat().st_size,sha256=w.sha(path)))
            w.write_json(job/'receipt.json',raw)
            return raw


if __name__=='__main__':
    if hasattr(signal,'SIGHUP'):signal.signal(signal.SIGHUP,signal.SIG_IGN)
    value=execute(json.loads(Path(sys.argv[1]).read_bytes()),Path(sys.argv[2]))
    print(json.dumps(dict(status=value['status'],Case_builds=0,Agent_executed=False)))
    raise SystemExit(0 if value['status']=='passed' else 2)
