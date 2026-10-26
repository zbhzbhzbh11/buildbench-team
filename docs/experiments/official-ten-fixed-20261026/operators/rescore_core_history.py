"""Read-only compatibility export into the existing dual-score event protocol.

Only the explicitly reused Core history is in this scoring scope. Original
records are never edited. Full-build checks use both the archived terminal
report's explicit assertions and the bound raw VM receipt, full log, artifact
bytes and source legality record. A bare exit-zero is insufficient.
"""
from pathlib import Path
import copy,datetime,hashlib,json,subprocess,sys
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1]
REPO=BASE/'tmp/official-ten-fixed-eval';SCORER=BASE/'tmp/dual-score-final-evidence-20261026'
sys.path[:0]=[str(SCORER),str(REPO)]
from tools.buildbench_results.capture import capture_runner,ref
from tools.buildbench_results.identity import digest,validate_config
from tools.buildbench_results.adapters import adapt_local_rounds,adapt_official_final
from tools.buildbench_results.official_terminal import adapt_official_terminal
from tools.buildbench_results.snapshot import Snapshot
# The scorer checkout has no execution modules; extend only this import namespace.
import tools.evident_eval as execution
execution.__path__.append(str(REPO/'tools/evident_eval'))
from tools.evident_eval import vm_bridge as bridge
from tools.evident_eval.controlled_runtime import verified_delivery

CID='launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280'
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def pin(r):
    p=Path(r['path']);data=p.read_bytes()
    assert hashlib.sha256(data).hexdigest()==r['sha256'],str(p)
    if 'bytes' in r:assert len(data)==r['bytes']
    return read(p) if p.suffix=='.json' else data
def once(p,v):
    raw=(json.dumps(v,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode()
    p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():assert p.read_bytes()==raw;return
    with p.open('xb') as stream:stream.write(raw)

def complete_checks(summary,row,raw,legal,log,all_artifacts):
    episode=next(x for x in summary['episodes'] if x['round']==row['round'])
    return (
        episode['new_complete_build_after_Agent'] is True,
        episode['source_changed'] is True and episode['Agent_exit_code']==0,
        summary['all_output_hashes_verified'] is True,
        summary['explicit_rule_violation_found'] is False,
        raw['case_id']==row['case_id']==summary['case_id']==CID,
        raw['candidate_hash']==row['delivery']['roundtrip_inventory_sha256']==summary['source_tree_sha256'],
        raw['dsc_sha256']==row['delivery']['dsc_sha256']==summary['selected_DSC_sha256'],
        raw['status']=='passed' and raw['build_exit_code']==raw['check_exit_code']==0,
        raw['input_verified'] is True and raw['immutable_case_verified'] is True and raw['log_complete'] is True,
        raw['validator_result']['status']=='succeeded' and raw['validator_result']['timed_out'] is False,
        raw['validator_result']['artifact_validation_passed'] is True and all_artifacts,
        '100% tests passed, 0 tests failed out of 19' in log,
        legal['candidate_hash']==raw['candidate_hash'] and legal['dsc_sha256']==raw['dsc_sha256'],
        legal['rules_CMake_source_tests_unchanged'] is True,
        legal['check_level_changed'] is False and legal['new_optional_arch_or_wildcard_tags'] is False,
        legal['explicit_rule_violation_found'] is False,
    )

assert subprocess.check_output(['git','-C',str(SCORER),'rev-parse','HEAD'],text=True).strip()=='6b3fd7386c27fc20823c414a85942bf0f9113d24'
assert not subprocess.check_output(['git','-C',str(SCORER),'status','--porcelain=v1'],text=True).strip()
audit=read(OUT/'history-audit.json');h=audit['Core'];old=Path(h['book']['path']).parent
terminal_report=pin(h['report']);assert terminal_report['schema']=='evident-two-case-terminal-local-report-v1'
summary=next(x for x in terminal_report['cases'] if x['case_id']==CID)
book=pin(h['book']);rows=book['cases'][CID];assert [x['round'] for x in rows]==[1,2]
row=rows[1];feedback=row['validation'];raw=pin(feedback['vm_receipt_evidence']);request=pin(feedback['vm_request_evidence'])
bridge.verify_receipt(request,raw,Path(feedback['vm_receipt_evidence']['path']).parent)
verified_delivery(Path(row['workspace']),row['delivery'])
legal=pin(summary['finite_legality_review'])
for item in legal['source_evidence']:pin(item)
log_path=Path(feedback['log_path']);assert ref(log_path)['sha256']==feedback['log_sha256'];log=log_path.read_text(encoding='utf-8',errors='replace')
artifact_refs=[]
for artifact in raw['validator_result']['artifacts']:
    path=Path(feedback['artifact_dir'])/Path(artifact['path']).name
    item=dict(path=str(path),sha256=artifact['sha256'],bytes=artifact['size_bytes']);pin(item) if path.suffix=='.json' else None
    assert path.stat().st_size==item['bytes'] and ref(path)['sha256']==item['sha256'];artifact_refs.append(item)
assert all(complete_checks(summary,row,raw,legal,log,bool(artifact_refs)))
negative_checks=[]
for key,value in [('log_complete',False),('candidate_hash','0'*64),('status','environment_failure')]:
    damaged=copy.deepcopy(raw);damaged[key]=value
    assert not all(complete_checks(summary,row,damaged,legal,log,True));negative_checks.append(key)
assert not all(complete_checks(summary,row,raw,legal,'',True));negative_checks.append('required_test_completion_missing')
assert not all(complete_checks(summary,row,raw,legal,log,False));negative_checks.append('artifact_integrity_missing')

directory=OUT/'scoring-core-history-v1';directory.mkdir(exist_ok=True)
cutoff=terminal_report['updated_at']
scoring=dict(ref(SCORER/'docs/buildbench-results/scoring/agent.fe19b62.md'),commit='fe19b62cb0341daba3ab563355c0ea5de456fbe3')
catalog=ref(BASE/'数据集/buildbench-development-cases-v0.1-full/buildbench-development-cases-v0.1/manifest.json')
config=capture_runner(old,scoring,catalog,cutoff,experiment_id='official-ten-Core-history-readonly-v1')
config['cases']=[x for x in config['cases'] if x['case_id']==CID];config['case_set_sha256']=digest(config['cases'])
config['provenance'].update(scope='Core subset of the authorized fixed ten; Digest excluded before reduction',
    historical_reuse=True,conversion='explicit archived full-build and source-review assertions plus exact raw receipt/log/artifact verification',
    no_new_Agent_or_build=True,terminal_report=h['report'],converter=ref(Path(__file__)))
snapshot=Snapshot(directory/'producer-store')
source={**h['book'],'observed_at':cutoff}
events=adapt_local_rounds(config,{**book,'cases':{CID:rows}},source,snapshot)
assert len(events)==2
first=next(x for x in events if x['round']==1)
assert first['candidate']['net_modified'] is False and rows[0]['quality']['changed_paths']==[]
first['failure']=dict(category='no_fix',reason='R1 delivered original tree; prior original failure reused, no new full build',evidence=[h['book'],h['report'],rows[0]['vm_agent_evidence']])
second=next(x for x in events if x['round']==2)
proofs=[h['report'],feedback['vm_receipt_evidence'],feedback['vm_request_evidence'],ref(log_path),summary['finite_legality_review'],*artifact_refs]
for name in ('clean_build','recipe','required_checks'):
    second['checks'][name]=dict(status='passed',evidence=proofs,basis='explicit archival full-build assertion with bound raw receipt, full 19-test completion and verified artifacts; source recipe/tests unchanged')
second['extra_checks']['historical_abi']='unknown_nonblocking; no new ABI or hardware requirement'
official_root=Path(h['official_receipt']['path']).parent.parent
def descriptor(root,path):
    return dict(**ref(path),freeze=ref(root/'freeze.json'),selection=ref(root/'final-selection.json'),
        upload_intent=ref(root/'final-upload-intent.json'),local_rounds=ref(root/'local-rounds.json'))
for root in (old,official_root):
    path=root/'final-upload-reconciliation.json'
    converted=adapt_official_final(config,read(path),descriptor(root,path),snapshot)
    events.extend(x for x in converted if x['case_id']==CID)
terminal=pin(h['official_receipt']);desc=descriptor(official_root,Path(h['official_receipt']['path']))
desc['reconciliation']=ref(official_root/'final-upload-reconciliation.json')
converted=adapt_official_terminal(config,terminal,desc,snapshot);assert len(converted)==1
events.extend(converted);assert all(x['case_id']==CID for x in events)
once(directory/'events.json',dict(schema_version='buildbench.events.v1',simulation=False,events=events))
config['inputs']=[dict(**ref(directory/'events.json'),format='buildbench.events.v1')]
validate_config(config);once(directory/'experiment.json',config)
once(directory/'verification.json',dict(schema='official-ten-Core-history-conversion-verification-v1',
    source_report=h['report'],source_book=h['book'],converter=ref(Path(__file__)),negative_checks_rejected=negative_checks,
    no_source_edits=True,no_Agent_or_model_calls=True,no_build=True,official_parser_unchanged=True,
    issues=snapshot.issues,events=len(events),case_ids=[CID]))
print(json.dumps(dict(config=str(directory/'experiment.json'),event_count=len(events),negative_checks=len(negative_checks),issues=snapshot.issues),ensure_ascii=False))
