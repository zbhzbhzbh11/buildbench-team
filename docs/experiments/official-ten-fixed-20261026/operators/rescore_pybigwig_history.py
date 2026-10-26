"""Read-only reuse of actual Pybigwig rounds; never runs a fourth/new episode."""
from pathlib import Path
import hashlib,json,sys
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1]
SCORER=BASE/'tmp/dual-score-final-evidence-20261026';REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path[:0]=[str(SCORER),str(REPO)]
from tools.buildbench_results.capture import capture_runner,ref
from tools.buildbench_results.identity import digest,validate_config
from tools.buildbench_results.adapters import adapt_local_rounds,_base
from tools.buildbench_results.snapshot import Snapshot
import tools.evident_eval as execution
execution.__path__.append(str(REPO/'tools/evident_eval'))
from tools.evident_eval.controlled_runtime import verified_delivery
from tools.evident_eval.vm_bridge import verify_receipt
CID='launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce'
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def pin(r):
    data=Path(r['path']).read_bytes();assert hashlib.sha256(data).hexdigest()==r['sha256'];return json.loads(data)
def once(p,v):
    raw=(json.dumps(v,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode();p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():assert p.read_bytes()==raw;return
    with p.open('xb') as stream:stream.write(raw)
audit=read(OUT/'history-audit.json');h=audit['Pybigwig'];old=Path(h['book']['path']).parent;book=pin(h['book'])
rows=book['cases'][CID];assert [r['round'] for r in rows]==[1,2]
for row in rows:verified_delivery(Path(row['workspace']),row['delivery'])
row=rows[0];feedback=row['validation'];raw=pin(feedback['vm_receipt_evidence']);request=pin(feedback['vm_request_evidence'])
verify_receipt(request,raw,Path(feedback['vm_receipt_evidence']['path']).parent)
diagnostics=read(OUT/'retained-history-diagnostics.json');diagnostic=next(r['diagnosis'] for r in diagnostics['samples'] if r['sample']=='Pybigwig-non-PIC')
assert diagnostic['category']=='source_failure' and diagnostic['trusted_feedback'] is True
assert feedback['vm_receipt_evidence']['sha256'] in {r['sha256'] for r in diagnostic['evidence']}
last=rows[-1]
assert last['status']=='unchanged' and last['quality']['net_modified'] is False
assert last['delivery']['roundtrip_inventory_sha256']==last['original_hash']
assert last['result']['model_status']=='completed' and last['result']['stop_reason']=='model_finish'
directory=OUT/'scoring-pybigwig-history-v1';directory.mkdir(exist_ok=True)
cutoff='2026-10-26T04:36:21+00:00'
scoring=dict(ref(SCORER/'docs/buildbench-results/scoring/agent.fe19b62.md'),commit='fe19b62cb0341daba3ab563355c0ea5de456fbe3')
catalog=ref(BASE/'数据集/buildbench-development-cases-v0.1-full/buildbench-development-cases-v0.1/manifest.json')
config=capture_runner(old,scoring,catalog,cutoff,experiment_id='official-ten-Pybigwig-history-readonly-v1')
config['cases']=[c for c in config['cases'] if c['case_id']==CID];config['case_set_sha256']=digest(config['cases'])
config['provenance'].update(scope='Pybigwig subset of fixed ten; real Oct25 R1 and R2; explicit stop after original-tree reversal',historical_reuse=True,no_new_Agent_or_build=True,converter=ref(Path(__file__)))
snapshot=Snapshot(directory/'producer-store');source={**h['book'],'observed_at':cutoff}
events=adapt_local_rounds(config,{**book,'cases':{CID:rows}},source,snapshot);assert len(events)==2
first=events[0];first['checks']['clean_build']=dict(status='failed',evidence=diagnostic['evidence'])
first['failure']=dict(category='source_build',reason='trusted complete R1 build: non-PIC libBigWig static-library relocation',evidence=diagnostic['evidence'])
events[1]['failure']=dict(category='no_fix',reason='R2 reverted to exact original tree and stopped; no new basis for R3',evidence=[h['book'],last['vm_agent_evidence']])
events.append(dict(**_base(config,'case',CID,source),lifecycle='ended',reason='actual R2 original-tree reversal; user explicitly retains stop without R3'))
once(directory/'events.json',dict(schema_version='buildbench.events.v1',simulation=False,events=events))
config['inputs']=[dict(**ref(directory/'events.json'),format='buildbench.events.v1')];validate_config(config)
once(directory/'experiment.json',config)
once(directory/'verification.json',dict(schema='official-ten-Pybigwig-history-conversion-v1',no_source_edits=True,no_Agent_or_model_calls=True,no_build=True,diagnosis=ref(OUT/'retained-history-diagnostics.json'),issues=snapshot.issues))
print(json.dumps(dict(config=str(directory/'experiment.json'),events=len(events),issues=snapshot.issues),ensure_ascii=False))
