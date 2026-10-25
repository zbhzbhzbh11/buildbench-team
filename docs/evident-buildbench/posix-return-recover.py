"""Freeze then accept the exact saved Ectrans R1 once. No Agent/model entry."""
import copy
import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

E=Path(__file__).resolve().parents[1];REPO=Path(r'D:\竞赛\build-bench\tmp\runner-posix-return-20261025T105148Z');sys.path.insert(0,str(REPO))
from tools.evident_eval import vm_posix_archive as arc, vm_posix_recovery as recovery, vm_bridge as bridge
from tools.evident_eval.vm_link import VMLink
from tools.evident_eval.vm_resources import host_check
from tools.evident_eval.source import save,sha
from tools.evident_eval import vm_freeze

OLD=Path('D:/竞赛/build-bench/测试结果/pilot-live-20261025T073614Z')
RUN=E/'Ectrans-R1-recovered-acceptance'

def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))

def git(*args):return subprocess.check_output(['git','-C',str(REPO),*args],stderr=subprocess.PIPE).decode().strip()

def evidence():
    origin=read(E/'inputs/saved-R1-origin.json');returned=read(E/'receipts/ectrans-archive-return/archive-import.json')
    native=E/'receipts/ectrans-native-audit';proof=read(native/'audit-proof.json');index=read(native/'source-tree-index.json')
    admission=recovery.verify_saved_r1(origin,returned,proof,native/'source-trees.tar',index,native/'delivered-source')
    raw=read(returned['receipt']['path']);request=read(OLD/'vm-agent/ectrans/round-1/request.json')
    assert bridge.request_digest(request)==origin['request_sha256']
    assert raw['vm_uuid']==bridge.VM_UUID and raw['engine_id']==bridge.ENGINE
    assert read(native/'agent-exit.json')==raw['agent_process']
    with tarfile.open(returned['archive']['path'],'r:') as source:
        entry=next(r for r in raw['files'] if r['path']=='workspace/agent-process-receipt.json')
        assert sha(native/'agent-exit.json')==entry['sha256']
        case_bytes=source.extractfile('workspace/input/case.json').read()
        entry=next(r for r in raw['files'] if r['path']=='workspace/input/case.json')
        assert hashlib.sha256(case_bytes).hexdigest()==entry['sha256']
    case=json.loads(case_bytes);assert case['case_id']==bridge.ECTRANS and case['external_round']['number']==1
    return origin,returned,proof,index,admission,raw,case_bytes

def probe(vm):
    cfg=read(OLD/'run-config.json');request=read(OLD/'vm-agent/ectrans/round-1/request.json')
    code='''import pathlib,json,sys,fcntl
sys.path.insert(0,sys.argv[1])
from tools.evident_eval.vm_worker import Executor,check_guest_resources
p=Executor().probe();assert p['complete'] and p['processes']==[] and p['containers']==[]
with open(sys.argv[2],'r+b') as f:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
print(json.dumps(dict(probe=p,resources=check_guest_resources(),handlers={f.name:f.read_text() for f in pathlib.Path('/proc/sys/fs/binfmt_misc').glob('qemu-*')})))'''
    with VMLink(vm,cfg['vm_session_root']) as link:
        result=json.loads(link.python(code,request['runner_root'],vm['routes'][bridge.ECTRANS]['global_lock'],timeout=60))
    assert result['probe']['vm_uuid']==bridge.VM_UUID and result['probe']['engine_id']==bridge.ENGINE
    return dict(host=host_check(),guest=result)

def verify_protected(expected_baseline_sha=None):
    path=E/'receipts/protected-site-baseline.json'
    if expected_baseline_sha is not None:assert sha(path)==expected_baseline_sha,'protected baseline changed after freeze'
    baseline=read(path)
    for row in baseline['protected_files']:
        assert sha(row['path'])==row['sha256'],row['path']
    return dict(files=len(baseline['protected_files']),ledger_sha256=baseline['protected_files'][-1]['sha256'])

def freeze():
    assert not git('status','--porcelain=v1','--untracked-files=all'),'clean committed Runner required'
    commit=git('rev-parse','HEAD');vm_freeze._agent_identity()
    protected=verify_protected();baseline_sha=sha(E/'receipts/protected-site-baseline.json')
    origin,returned,proof,index,admission,raw,case_bytes=evidence()
    old=read(OLD/'run-config.json');vm=copy.deepcopy(old['vm_runner']);vm['routes']={bridge.ECTRANS:vm['routes'][bridge.ECTRANS]}
    route=vm['routes'][bridge.ECTRANS]
    assert vm['execution_enabled'] is True and route['image_id']==bridge.CORE_IMAGE
    assert route['script_sha256']==bridge.OFFICIAL_SCRIPT_SHA and route['kind']=='ectrans' and route['inner_timeout_seconds']==3600
    fresh=probe(vm);verify_protected(expected_baseline_sha=baseline_sha)
    RUN.mkdir(exist_ok=False);ws=RUN/'validation';(ws/'input').mkdir(parents=True);(ws/'output').mkdir()
    shutil.copyfile(E/'receipts/ectrans-native-audit/agent-exit.json',RUN/'agent-process-receipt.json')
    (ws/'input/case.json').write_bytes(case_bytes)
    delivery=copy.deepcopy(raw['delivery']);delivery['dsc']=str(E/'receipts/ectrans-native-audit/delivered-source'/Path(delivery['dsc']).name)
    save(ws/'input/delivered-source.json',delivery)
    refs=[E/'receipts/protected-site-baseline.json',E/'inputs/saved-R1-origin.json',E/'receipts/ectrans-archive-return/archive-import.json',
        E/'receipts/ectrans-native-audit/audit-proof.json',E/'receipts/ectrans-native-audit/source-tree-index.json',
        E/'receipts/ectrans-native-audit/source-trees.tar',RUN/'agent-process-receipt.json',ws/'input/case.json',ws/'input/delivered-source.json']
    value=dict(schema='evident-linked-source-R1-recovery-freeze-v1',at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        runner_git=commit,operator_sha256=sha(__file__),case_id=bridge.ECTRANS,recovery_of_round=1,
        origin=origin,vm_runner=vm,source_admission=admission,protected=protected,protected_baseline_sha256=baseline_sha,preflight=fresh,
        references=[dict(path=str(p),sha256=sha(p)) for p in refs],
        Agent_started=False,models_allowed=False,website_allowed=False,maximum_full_build_attempts=1,
        budgets=dict(jobs=2,internal_seconds=3600,worker_build_outer_seconds=4200,host_collection_seconds=4500,
            host_D_min_GiB=20,guest_min_GiB=15,host_available_min_GiB=4,guest_MemAvailable_min_GiB=2),
        interpretation='original saved R1 candidate resumed on repaired Runner, never R2')
    save(RUN/'freeze.json',value);save(RUN/'status.json',dict(phase='frozen',models=0,Agent=False,Case_builds=0))
    print(json.dumps(dict(phase='frozen',runner=commit,freeze_sha256=sha(RUN/'freeze.json'),candidate=origin['candidate_hash'],models=0)),flush=True)

def run():
    value=read(RUN/'freeze.json')
    assert value['operator_sha256']==sha(__file__) and value['runner_git']==git('rev-parse','HEAD')
    assert not git('status','--porcelain=v1','--untracked-files=all')
    assert value['case_id']==bridge.ECTRANS and value['recovery_of_round']==1 and value['maximum_full_build_attempts']==1
    assert value['models_allowed'] is False and value['Agent_started'] is False and value['website_allowed'] is False
    for row in value['references']:assert sha(row['path'])==row['sha256'],row['path']
    verify_protected(expected_baseline_sha=value['protected_baseline_sha256'])
    evidence();fresh=probe(value['vm_runner']);save(RUN/'pre-build-probe.json',fresh)
    recovery.claim_build_once(RUN,sha(RUN/'freeze.json'),value['origin']['candidate_hash'])
    save(RUN/'status.json',dict(phase='independent_full_build',case_id=bridge.ECTRANS,round=1,models=0,Agent=False,at=datetime.datetime.now(datetime.timezone.utc).isoformat()))
    import time
    started=time.monotonic()
    try:
        feedback=bridge.VMBridge(RUN/'validation',dict(case_id=bridge.ECTRANS),value['vm_runner'])(value['origin']['candidate_hash'])
        receipt=read(feedback['vm_receipt_evidence']['path'])
        result=dict(schema='evident-recovered-R1-result-v1',recovery_of_round=1,runner_git=value['runner_git'],
            freeze_sha256=sha(RUN/'freeze.json'),source_admission=value['source_admission'],feedback=feedback,
            real_check_exit=receipt.get('check_exit_code'),real_build_exit=receipt.get('build_exit_code'),
            real_validator_result=receipt.get('validator_result'),real_diagnostics=receipt.get('validator_diagnostics'),
            acceptance_seconds=time.monotonic()-started,formal_artifacts=receipt.get('validator_result',{}).get('artifacts',[]),
            Agent_started=False,model_calls=0,maximum_attempts=1,old_trial_unchanged=verify_protected(expected_baseline_sha=value['protected_baseline_sha256']))
        save(RUN/'result.json',result)
        save(RUN/'status.json',dict(phase='terminal',status=feedback['status'],check_exit=result['real_check_exit'],build_exit=result['real_build_exit'],models=0,Agent=False))
        print(json.dumps(dict(phase='terminal',status=feedback['status'],check_exit=result['real_check_exit'],build_exit=result['real_build_exit'],seconds=result['acceptance_seconds'],models=0)),flush=True)
    except Exception as error:
        save(RUN/'status.json',dict(phase='blocked_preserve_no_build_replay',diagnostic=type(error).__name__+':'+str(error),models=0,Agent=False))
        raise

if __name__=='__main__':
    assert len(sys.argv)==2 and sys.argv[1] in ('freeze','run')
    {'freeze':freeze,'run':run}[sys.argv[1]]()
