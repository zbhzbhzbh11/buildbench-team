"""Resume only postflight for a persisted terminal backend; never invoke a Case build."""
import pathlib,json,hashlib,datetime,time,sys,shutil
W=pathlib.Path('/mnt/d/竞赛/build-bench');G=W/'buildbench-team';sys.path.insert(0,str(G));R=pathlib.Path((W/'tmp/replay-v24-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text())
from tools.evident_eval.locked_builder import tree_manifest,verify_dsc,verify_materials,runtime_code_identity,backend_status
from tools.evident_eval.validator import verify_artifacts
def read(p):return json.loads(pathlib.Path(p).read_text(encoding='utf-8-sig'))
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def identity(p):p=pathlib.Path(p);return {'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size}
def check_ref(ref):
 p=pathlib.Path(ref['path'])
 if not p.is_file() or sha(p)!=ref['sha256']:raise ValueError('frozen_file_changed:'+str(p))
def exclusive_json(p,value):
 with pathlib.Path(p).open('x',encoding='utf-8') as f:f.write(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
class DefaultChecks:
 def validate(self,freeze,out):
  for ref in [freeze['strict_official_contract'],freeze['runner_script'],freeze['manifest_original'],freeze['candidate']['dependency_lock'],freeze['candidate']['verified_dependencies']]:check_ref(ref)
  if runtime_code_identity()!=freeze['production_helpers']:raise ValueError('production_runtime_changed')
  contract=read(freeze['strict_official_contract']['path']);source=freeze['source_identity'];actual=verify_dsc(next((out/'case/input').glob('*.dsc')))
  if actual['dsc']['sha256']!=source['dsc']['sha256'] or actual['identity']!=source['identity']:raise ValueError('candidate_dsc_changed')
  key=freeze['candidate']['id'];attestation=N/'candidates'/key/'attestation/tree'
  if tree_manifest(attestation)!=source['tree']:raise ValueError('attested_source_tree_changed')
  deps=read(freeze['candidate']['verified_dependencies']['path']);verify_materials(contract,{d['sha256']:d['path'] for d in deps})
  return {'source_identity':source,'contract':contract,'attestation':attestation}
 def artifacts(self,context,out):return verify_artifacts(out/'obs-results/artifacts',context['contract'],context['contract']['target_arch'],context['attestation'],source_evidence_path=out/'source-changes-verification-recovered.json')
def recover_finished(out,mirror,checks=None):
 out=pathlib.Path(out);mirror=pathlib.Path(mirror);checks=checks or DefaultChecks();start=time.monotonic()
 if (out/'receipt.json').exists() or (mirror/'receipt.json').exists():raise FileExistsError('preserve_existing_receipt')
 freeze=read(out/'freeze.json');result=out/'obs-results';backend=read(result/'build-result.json');diagnostics=read(result/'build-diagnostics.json')
 if backend.get('status') not in ['succeeded','failed','timeout','timed_out','passed','success']:raise ValueError('backend_not_terminal')
 if tree_manifest(out/'case')['sha256']!=freeze['prepared_input_tree_sha256']:raise ValueError('prepared_input_changed')
 context=checks.validate(freeze,out);status=backend_status(backend,diagnostics);artifacts=[];artifact_error=None
 if status=='succeeded':
  try:artifacts=checks.artifacts(context,out)
  except Exception as exc:artifact_error=str(exc);status='invalid_artifacts'
 duration=backend.get('duration_seconds')
 if duration is None:raise ValueError('backend_duration_missing')
 if duration>freeze.get('wall_guard_seconds',3600):status='inconclusive_unsupervised_guard'
 key=freeze['candidate']['id'];access=R/'recovery-access-proof-v1.json';receipt={'case_id':freeze['case_id'],'candidate_id':key,'revision':out.name[len(key)+1:],'started_at_utc':freeze['started_at_utc'],'ended_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'preparation_seconds':freeze['preparation_seconds'],'backend_seconds':duration,'backend_seconds_origin':'persisted Runner duration_seconds; original wrapper monotonic measurement unavailable','postflight_and_total_seconds':None,'recovery_postflight_seconds':time.monotonic()-start,'exit_code':None,'status':status,'backend_result':backend,'backend_diagnostics':diagnostics,'artifact_error':artifact_error,'verified_artifacts':artifacts,'official_equivalence':False,'candidate_unchanged':True,'locked_dependencies_pre_post_verified':True,'quality_status':'separate review, not altered by build verdict','source_identity':context['source_identity'],'freeze':identity(out/'freeze.json'),'build_log':identity(result/'build.log'),'launcher_log':identity(out/'build.log') if (out/'build.log').exists() else None,'diagnostic_guard_reached':None,'installed_observation_available':(out/'installed-observation.json').exists(),'recovered_postflight':True,'recovery_script':identity(__file__),'recovery_access_proof':identity(access) if access.exists() and out.resolve().is_relative_to(N.resolve()) else None,'recovery_note':'Original wrapper process absent after coordinator transition; exact worker-loss mechanism not independently proved. Backend finished persistently. No source/build rerun. Original full-wrapper timing is unknown; no synthetic elapsed time is invented.','guard_supervision':'Not continuous after wrapper loss; compare persisted backend duration to the frozen diagnostic cap, never to official timeout equivalence.','backend_result_file_mtime_utc_observed':datetime.datetime.fromtimestamp((result/'build-result.json').stat().st_mtime,datetime.timezone.utc).isoformat()}
 exclusive_json(out/'receipt.json',receipt);mirror.mkdir(parents=True,exist_ok=True);exclusive_json(mirror/'receipt.json',receipt)
 for name in ['build-result.json','build-diagnostics.json','build-events.jsonl','build-events.ndjson','build.log']:
  source=result/name
  if source.exists():
   dest=mirror/('backend-'+name)
   if dest.exists():
    if sha(dest)!=sha(source):raise ValueError('preserve_different_mirror_evidence:'+str(dest))
   else:shutil.copy2(source,dest)
 return receipt
if __name__=='__main__':
 out=(N/'runs'/sys.argv[1]).resolve();assert out.is_relative_to((N/'runs').resolve());receipt=recover_finished(out,R/out.name);print(receipt['candidate_id'],receipt['status'],'backend',receipt['backend_seconds'],'recovered postflight; original wrapper total unknown')
