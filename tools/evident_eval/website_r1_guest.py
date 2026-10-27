"""Linux source-only preflight and one-R1 workspace preparation. No Agent launch."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time

from . import vm_worker as w,vm_posix_archive as arc
from .source import source_filename,save,inventory,sha,export_worktree
from .website_r1_agent import original_log_limit,ORIGINAL_LOG_VERSIONS


def prepare_agent_workspace(request,job,config):
    from .source import prepare_case
    w.need(request['round']==1 and request.get('previous',{}).get('rows')==[]
        and config['external_max_rounds']==1,'website_R1_only_original_input')
    workspace=Path(job)/'workspace';case=request['case']
    options={}
    if config.get('agent_version') in ORIGINAL_LOG_VERSIONS:
        options['max_initial_log_bytes']=original_log_limit(config)
    prepare_case(request['source_archive']['path'],case,workspace,website_r1=True,**options)
    digest=lambda value:hashlib.sha256(arc.encoded(value)).hexdigest()
    original=digest(inventory(workspace/'original-source'))
    # The Agent's external-round contract predates the compact native-proof
    # digest. Keep the proof unchanged, but pass the Agent its own hash format.
    def agent_hash(root):
        files={name:value for name,value in inventory(root).items()
               if '__pycache__' not in Path(name).parts}
        return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()
    external=dict(number=1,max_rounds=1,case_id=case['case_id'],original_hash=agent_hash(workspace/'original-source'),
        round_start_hash=agent_hash(workspace/'work/repo'),history=[],feedback_source='local_development',
        log_sha256=sha(workspace/'input/initial-build.log'))
    save(workspace/'input/external-history.json',external)
    save(workspace/'input/case.json',{**case,'external_round':external})
    binding=config['website_r1_frozen_inputs'][case['case_id']]
    if config.get('agent_version') in ORIGINAL_LOG_VERSIONS:
        w.need(binding.get('initial_log_delivery')=='original_bytes'
            and (workspace/'input/initial-build.log').stat().st_size==binding.get('initial_log_bytes')
            and sha(workspace/'input/initial-build.log')==binding.get('agent_log_sha256')==binding['initial_log_sha256'],
            'website_R1_actual_Agent_log_input_changed')
    w.need(original==binding['tree_sha256'] and json.loads((workspace/'input/log-input.json').read_bytes())['original']['sha256']==binding['initial_log_sha256'],
        'website_R1_original_tree_or_log_mismatch')
    return external


def native_preflight(spec,job):
    w.need(os.name=='posix','Linux_native_preflight_required');job=w.normal_path(job)
    w.need(str(job).startswith('/opt/buildbench-results/runner-vm-v1/sessions/') and not job.exists(),'new_scoped_preflight_job_required')
    job.mkdir();start=time.time();request=spec['identity']
    raw=dict(schema='evident-vm-receipt-v1',**request,status='environment_failure',returncode=2,
        source_preparation_only=True,Agent_executed=False,model_calls=0,Case_builds=0,started_at=start)
    executor=w.Executor()
    with w.held_lock(Path(spec['serial_root'])/'.worker.lock'),w.held_lock(spec['global_lock']):
        probe=executor.probe();w.need(probe['processes']==[] and probe['containers']==[],'shared_VM_not_idle')
        w.need(probe['vm_uuid']==spec['vm_uuid'] and probe['engine_id']==spec['engine_id'],'preflight_VM_identity_mismatch')
        raw.update(vm_uuid=probe['vm_uuid'],engine_id=probe['engine_id'],boot_id=probe['boot_id'])
        try:
            source=Path(spec['source_archive']['path']);w.need(sha(source)==spec['source_archive']['sha256'],'preflight_archive_changed')
            workspace=job/'workspace';(workspace/'input/source').mkdir(parents=True);(workspace/'output').mkdir();(workspace/'work').mkdir()
            expected=spec['source_files'];seen=set()
            with tarfile.open(source,'r:') as bundle:
                for item in bundle:
                    w.need(item.isfile() and item.name.startswith('input/'),'preflight_flat_regular_source_required')
                    name=source_filename(item.name[6:]);w.need(name in expected and name not in seen,'preflight_source_member_set_changed');seen.add(name)
                    dest=workspace/'input/source'/name
                    with bundle.extractfile(item) as incoming,dest.open('xb') as output:shutil.copyfileobj(incoming,output,1048576)
                    w.need(dest.stat().st_size==expected[name]['bytes'] and sha(dest)==expected[name]['sha256'],'preflight_source_bytes_changed')
            w.need(seen==set(expected),'preflight_missing_source_file')
            log=Path(spec['log_input']['path']);w.need(sha(log)==spec['log_input']['sha256'],'preflight_log_changed')
            shutil.copyfile(log,workspace/'input/initial-build.log');save(workspace/'input/case.json',spec['case'])
            with (job/'extract.log').open('wb') as output:
                process=subprocess.run(['/usr/bin/dpkg-source','-x',str(workspace/'input/source'/spec['dsc']),str(workspace/'work/repo')],
                    cwd=job,stdout=output,stderr=subprocess.STDOUT,timeout=300)
            raw['extraction_returncode']=process.returncode;w.need(process.returncode==0,'dpkg_source_extraction_failed')
            index=arc.capture_trees({'source':workspace/'work/repo'},job/'source.tar')
            arc.restore_archive(job/'source.tar',job/'restored',expected=index['entries'],roots=['source'])
            roundtrip=arc.capture_trees({'source':job/'restored/source'},job/'restored.tar')
            w.need(roundtrip['entries']==index['entries'],'source_type_link_mode_roundtrip_mismatch')
            proof=dict(schema='buildbench-website-r1-native-proof-v1',case_id=request['case_id'],
                input_archive_sha256=spec['source_archive']['sha256'],source_inventory=arc.source_inventory(index,'source'),
                source_index=index,type_link_mode_roundtrip_verified=True,Case_builds=0,Agent_executed=False,
                source_origin='unmodified_preflight_not_a_repair',python=sys.version,tools={name:shutil.which(name) for name in ('python3','git','dpkg-source','patch','tar','xz')})
            proof['tree_sha256']=hashlib.sha256(arc.encoded(proof['source_inventory'])).hexdigest()
            package=Path(spec['agent_package']['path']);w.need(sha(package)==spec['agent_package']['sha256'],'frozen_Agent_ZIP_changed')
            sys.path.insert(0,str(package))
            from src.case_adapter import CaseContext
            from src.debian_tools import log_excerpt
            context=CaseContext.load(workspace,'development')
            proof['Agent_input_contract']=dict(case_id=context.case_id,source_arch=context.source_arch,target_arch=context.target_arch,
                initial_log_sha256=sha(context.log),Agent_started=False)
            proof['initial_prompt_log']=log_excerpt(context.log)
            if any(':' in name for name in expected):
                shutil.copytree(workspace/'work/repo',workspace/'original-source',symlinks=True)
                exported=export_worktree(workspace,job/'unmodified-export-calibration')
                proof['unmodified_export_calibration']=exported
            save(job/'source-proof.json',proof);raw.update(status='passed',returncode=0)
        except Exception as error:raw.update(error=str(error),returncode=2)
        raw.update(finished_at=time.time(),final_probe=executor.probe())
        raw['files']=[dict(path=name,bytes=(job/name).stat().st_size,sha256=sha(job/name)) for name in ('source-proof.json','extract.log') if (job/name).is_file()]
        save(job/'receipt.json',raw)
    return raw


if __name__=='__main__':
    spec=json.loads(Path(sys.argv[1]).read_bytes());print(json.dumps(native_preflight(spec,Path(sys.argv[2]))))
