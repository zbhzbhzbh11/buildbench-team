import pathlib,json,hashlib,subprocess,sys,datetime
import ast,re
W=pathlib.Path('/mnt/d/竞赛/build-bench');G=W/'buildbench-team';sys.path.insert(0,str(G));D=G/'docs/evident-buildbench/next30';R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());version=sys.argv[1]
from tools.evident_eval.locked_builder import tree_manifest,verify_dsc,runtime_code_identity
def read(p):return json.loads(pathlib.Path(p).read_text())
def ident(p):p=pathlib.Path(p);return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size)
checked={}
def check(x):
 assert set(['path','sha256','bytes'])<=set(x)
 if x['path'] not in checked:assert ident(x['path'])=={k:x[k] for k in ['path','sha256','bytes']},x['path'];checked[x['path']]=x
def walk(x):
 if isinstance(x,dict):
  if set(['path','sha256','bytes'])<=set(x):check(x)
  else:
   for v in x.values():walk(v)
 elif isinstance(x,list):
  for v in x:walk(v)
rows=read(D/('precheck24-cases-'+version+'.json'));summary=read(D/('precheck24-summary-'+version+'.json'));h=read(D/'handoff.json');prior=read(D/'handoff-v28.json');scope=read(R/'scope-freeze.json')
assert len(rows)==24 and len({r['case_id'] for r in rows})==24
assert set(r['case_id'] for r in rows)==set(r['case_id'] for r in h['official24_gate'])
assert (D/'handoff.json').read_bytes()==(D/('handoff-'+version+'.json')).read_bytes()
assert runtime_code_identity()==scope['strict_modules'];walk(scope['strict_modules']);check(summary['budget']['ledger'])
for key in ['local_uniform029_evaluation','local_directed010_evaluation','completed_scoped_model_results','riscv6_gate','models']:
 assert h[key]==prior[key],key
for gate in h['official24_gate']:
 old=next(g for g in prior['official24_gate'] if g['case_id']==gate['case_id'])
 assert {k:v for k,v in gate.items() if k!='practical_precheck_latest'}=={k:v for k,v in old.items() if k!='practical_precheck_latest'}
 assert gate['practical_precheck_latest']['version']==version
for row in rows:
 cur=row['current'];check(cur['receipt']);check(cur['freeze'])
 if not row['new_replay_this_round']:continue
 rec=read(cur['receipt']['path']);freeze=read(cur['freeze']['path']);check(rec['freeze']);check(rec['build_log']);check(rec['launcher_log']);walk(freeze['production_helpers']);walk(freeze['experimental_profile']['buildconfig_source']);walk(freeze['experimental_profile']['buildconfig_actual'])
 source=read(N/'candidates'/row['candidate_id']/'attestation/source-identity.json');assert tree_manifest(N/'candidates'/row['candidate_id']/'attestation/tree')==source['tree']
 original=read(N/'candidates'/row['candidate_id']/'original-attestation/source-identity.json');assert tree_manifest(N/'candidates'/row['candidate_id']/'original-attestation/tree')==original['tree'];walk(row['quality_review']['original_source_identity']);walk(row['quality_review']['submitted_source_identity'])
 dsc=next((N/'runs'/cur['attempt']/'case/input').glob('*.dsc'));actual=verify_dsc(dsc);assert actual['dsc']['sha256']==source['dsc']['sha256']==row['uploaded_source']['dsc']['sha256']
 assert actual['source_files']==source['source_files'];assert rec['candidate_unchanged'] and rec['locked_dependencies_pre_post_verified'];assert not rec['diagnostic_guard_reached']
 walk(row['official_scope']);check(row['uploaded_source']['source_identity']);check(row['uploaded_source']['bundle']);check(row['uploaded_source']['task_link']);check(row['strict_contract'])
 assert row['first_effective_error_adjudication']['status']=='reviewed'
 for attempt in row['attempts']:
  if attempt.get('receipt'):check(attempt['receipt'])
  if attempt.get('freeze'):check(attempt['freeze'])
for filename in ['artifact-audit-final.json','installed-closure-check-final.json','bootstrap-test-result-v1.json','bootstrap-test-result-v3.json','bootstrap-test-result-v4.json','installed-audit-test-result-v2.json','first-queue-error-adjudication-v1.json','freeze-metadata-clarification-v1.json','resource-policy-v2.json','upload-bindings-v1.json','case-source-target-binding-v1.json','original-source-fixed-list-binding-v1.json','v5-queue-skip-adjudication-v1.json']:
 check(ident(R/filename))
check(read(R/'fixed-selection-file-identity-v1.json'))
walk(summary['supplemental_evidence'])
proofs={}
for filename,count in [('bootstrap-green-v1.log',2),('bootstrap-green-v3.log',3),('bootstrap-green-v4.log',4),('bootstrap-green-v5.log',5),('bootstrap-green-v6.log',6),('bootstrap-green-v6-shared.log',7),('installed-audit-green-v2.log',1)]:
 p=R/filename;s=p.read_text();assert re.search(r'Ran '+str(count)+r' tests? in ',s) and re.search(r'\nOK\s*$',s),filename;check(ident(p));proofs[filename]={'tests':count,'success':True}
for filename,count in [('bootstrap-red-v2.log',2),('ncurses-red-v1.log',1),('support-red-v1.log',3),('bash-completion-red-v1.log',2),('jpeg-shared-red-v1.log',2),('installed-audit-red-v1.log',1)]:
 p=R/filename;s=p.read_text();assert 'FAILED (failures='+str(count)+')' in s,filename;check(ident(p));proofs[filename]={'failures_or_subfailures':count,'expected_red':True}
for row in read(D/'precheck24-scripts'/('index-'+version+'.json')):
 check(row['executed_or_analysis_source']);p=G/row['repository_snapshot'];assert ident(p)['sha256']==row['executed_or_analysis_source']['sha256'];ast.parse(p.read_text(),str(p))
audit=read(R/'artifact-audit-final.json');assert not audit['missing_package_cases'] and not audit['elf_mismatch_packages'];installed=read(R/'installed-closure-check-final.json');assert not installed['outside_pool_observations']
candidates=read(D/('precheck24-candidates-'+version+'.json'));assert len(candidates)==28 and len({r['candidate_id'] for r in candidates})==28
valid=[r for r in candidates if r['valid_current_source_verdict']];assert len(valid)==summary['current_chain_unique_candidates'];assert sum(len(r['official_observations']) for r in valid)==summary['current_chain_official_observations']
assert not subprocess.check_output(['docker','ps','--filter','name=bb-replay-','--format','{{.Names}}'],text=True).strip()
for oldfile in ['status-v23.md','calibration-pairs-v23.json','calibration-cases-v23.json','calibration-findings-v23.json','status-v27.md','replay-candidates-v27.json']:
 assert subprocess.check_output(['git','-C',str(G),'hash-object',str(D/oldfile)],text=True).strip()==subprocess.check_output(['git','-C',str(G),'rev-parse','860982d:docs/evident-buildbench/next30/'+oldfile],text=True).strip(),oldfile
report={'at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'verified_unique_file_identities':len(checked),'current_cases':24,'unique_candidates':28,'strict_agent_gates_and_historical_model_results_unchanged':True,'source_dsc_attachments_clean_tree_and_execution_bindings_verified':True,'red_green_proofs':proofs,'snapshots_match_executed_or_analysis_bytes':True,'no_live_case_workers':True,'budget_identity_unchanged':True,'all_checks_passed':True,'checked_files':list(checked.values())}
with (R/('verification-'+version+'.json')).open('x') as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
print('VERIFIED',len(checked),'file identities;24cases/28candidates; strict gates/history/ledger unchanged; no live workers')
