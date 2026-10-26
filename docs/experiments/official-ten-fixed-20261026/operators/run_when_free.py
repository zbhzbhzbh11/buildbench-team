"""Wait for the shared owner to release its slot, then use normal guarded APIs."""
from pathlib import Path
import datetime,json,subprocess,sys,time
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import vm_authority as auth,vm_bridge as bridge
alias=sys.argv[1];assert alias=='rust'
run=BASE/'测试结果/t10-20261026'/alias
deadline=time.monotonic()+4000;previous=None
while True:
    with auth.host_lock(bridge.HOST_SERIAL.with_suffix('.lock'),blocking=True):
        active=auth.HostSerialGuard()._state()['active']
    identity=active.get('identity') if active else None
    if identity!=previous:
        print(json.dumps(dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(),waiting_for_shared_slot=identity)),flush=True)
        previous=identity
    if active is None:break
    if time.monotonic()>deadline:
        print('shared_slot_still_owned_no_execution',flush=True);sys.exit(3)
    time.sleep(10)
config=json.loads((run/'vm/run-config.json').read_text(encoding='utf-8'))
expires=datetime.datetime.fromisoformat(config['pricing']['valid_until'])
assert (expires-datetime.datetime.now(datetime.timezone.utc)).total_seconds()>1210,'new_tariff_freeze_required_no_execution'
subprocess.run([sys.executable,'-X','utf8','-B',str(OUT/'stage_case.py'),alias],cwd=REPO,check=True)
result=subprocess.run([sys.executable,'-X','utf8','-B','-m','tools.evident_eval.case_batch','run',str(run/'batch'),'--vm-experiment',str(run/'vm')],cwd=REPO)
sys.exit(result.returncode)
