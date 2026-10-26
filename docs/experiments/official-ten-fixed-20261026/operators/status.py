"""Compact read-only status; never prints credentials or model payloads."""
from pathlib import Path
import datetime,json,sys
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import vm_authority as a,vm_bridge
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
batch=read(OUT/'batch-budget.json')
with a.host_lock(str(a.CANONICAL_LEDGER)+'.lock',blocking=True):book=read(a.CANONICAL_LEDGER)
assert book['schema']=='evident.budget.v1' and a._money(book['limit_cny'])==a.D(200)
spent,held=a._totals(book['records']);rows=[x for x in book['records'] if x.get('budget_batch_id')==batch['id']]
new_spent,new_held=a._totals(rows)
result=dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    shared_budget=dict(spent_cny=str(spent),held_cny=str(held),remaining_cny=str(a.D(200)-spent-held),
        unknown_count=sum(x['status']!='settled' for x in book['records'])),
    batch_budget=dict(cap_cny=10,new_spent_cny=str(new_spent),new_held_cny=str(new_held),remaining_cny=str(a.D(10)-new_spent-new_held),requests=len(rows)),cases=[])
with a.host_lock(vm_bridge.HOST_SERIAL.with_suffix('.lock'),blocking=True):result['active']=a.HostSerialGuard()._state()['active']
for run in (BASE/'测试结果/t10-20261026').iterdir():
    config=run/'vm/run-config.json'
    if not config.exists():continue
    value=dict(alias=run.name,staged=(run/'vm/vm-staging.json').exists())
    status=run/'vm/driver-status.json'
    if status.exists():value['driver']=read(status)
    for path in (run/'batch/cases').glob('*/state.json'):
        state=read(path);value.update(batch_state=state['state'],reason=state['reason'],rounds=len(state['rounds']))
    path=run/'vm/local-rounds.json'
    if path.exists():value['Agent_rows']=[dict(case_id=cid,round=r['round'],status=r['status'],cost_cny=r.get('cost_cny'),
        local_status=r.get('validation',{}).get('status')) for cid,rs in read(path)['cases'].items() for r in rs]
    models=set()
    for path in (run/'vm/vm-agent').glob('*/round-*/broker-journal.json'):
        for request in read(path).get('requests',{}).values():
            model=request.get('response',{}).get('model')
            if model:models.add(model)
    if models:value['returned_models']=sorted(models)
    result['cases'].append(value)
print(json.dumps(result,ensure_ascii=False,indent=2))
