"""Fresh read-only provider and VM observations; no model POST or claim changes."""
from pathlib import Path
import datetime,json,sys
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1]
sys.path.insert(0,str(BASE/'tmp/official-ten-fixed-eval'))
from tools.evident_eval import vm_credential,vm_account,vm_authority as a,vm_bridge as bridge
credential=vm_credential.load_configured()
observation=vm_account.observe_account(credential.profile,credential.secret,OUT/'account-current',
    account_identity_sha256=credential.metadata['account_identity_sha256'],ledger_path=a.CANONICAL_LEDGER)
credential.secret=b''
account=json.loads(Path(observation.evidence_path).read_text(encoding='utf-8'))
with a.host_lock(str(a.CANONICAL_LEDGER)+'.lock',blocking=True):book=json.loads(a.CANONICAL_LEDGER.read_text(encoding='utf-8-sig'))
spent,held=a._totals(book['records']);batch=json.loads((OUT/'batch-budget.json').read_text(encoding='utf-8'))
new=[r for r in book['records'] if r.get('budget_batch_id')==batch['id']];new_spent,new_held=a._totals(new)
assert len(new)==0 and new_spent==new_held==0
result=dict(schema='official-ten-final-resource-snapshot-v1',at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    provider_model=account['model_id'],account_balance_cny=account['balance_cny'],account_observation=dict(path=observation.evidence_path,sha256=observation.evidence_sha256),
    shared_limit_cny=200,shared_spent_cny=str(spent),historical_held_cny=str(held),shared_remaining_cny=str(a.D(200)-spent-held),
    historical_unknown_count=sum(r['status']!='settled' for r in book['records']),batch_limit_cny=10,new_model_requests=len(new),
    new_spent_cny=str(new_spent),new_held_cny=str(new_held),batch_remaining_cny=str(a.D(10)-new_spent-new_held))
with a.host_lock(bridge.HOST_SERIAL.with_suffix('.lock'),blocking=True):result['shared_VM_claim']=a.HostSerialGuard()._state()['active']
vm=json.loads((BASE/'测试结果/t10-20261026/rust/vm/run-config.json').read_text(encoding='utf-8'))['vm_runner']
client=None
try:
    client=bridge.SshTransport(vm)._connect()
    _,out,err=client.exec_command('/bin/cat /sys/class/dmi/id/product_uuid /proc/sys/kernel/random/boot_id',timeout=15)
    data=out.read().decode();assert out.channel.recv_exit_status()==0
    result['vm_connectivity']=dict(connected=True,identity=data)
except Exception as error:
    result['vm_connectivity']=dict(connected=False,error_type=type(error).__name__,error=str(error)[:300],changes=False)
finally:
    if client:client.close()
path=OUT/('resource-snapshot-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json')
with path.open('x',encoding='utf-8') as stream:json.dump(result,stream,ensure_ascii=False,indent=2)
print(json.dumps(dict(path=str(path),**{k:v for k,v in result.items() if k not in ('account_observation','shared_VM_claim')}),ensure_ascii=False))
