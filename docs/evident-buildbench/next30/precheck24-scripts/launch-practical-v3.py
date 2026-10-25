import pathlib,json,sys,concurrent.futures,importlib.util,time,traceback,subprocess,datetime,hashlib
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());keys=['cysignals-1d850c1b9cf7','libgnomecanvasmm2.6-0c2a97c67e7f','python-reportlab-247126d954b3','lib2geom-06eed86b67cf','r-cran-digest-27024132cd4a','pyml-c5b51d3a2010'];src=R/'runner-practical-v3.py';spec=importlib.util.spec_from_file_location('practical_followup',src);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
print('WAIT_FIRST_QUEUE; followup only6 affected profiles; no new candidate or source edits',flush=True)
while not (R/'queue-closed-v1.json').exists():time.sleep(10)
first=mod.read(R/'queue-closed-v1.json');skips={x['candidate_id'] for x in mod.read(R/'skip-known-bootstrap-plan-v1.json')['items']};unexpected=[x for x in first['errors'] if x['candidate_id'] not in skips or 'File exists' not in x['exception']];assert not subprocess.check_output(['docker','ps','--filter','name=bb-replay-','--format','{{.Names}}'],text=True).strip(),'Existing replay container active; preserve capacity boundary'
items=[i for i in mod.read(R/'selection-freeze-v1.json') if i['id'] in keys];assert len(items)==6
for i in items:
 old=N/'runs'/(i['id']+'-practical-v1');assert (old/'intentional-skip.json').exists() or mod.read(old/'receipt.json')['status']=='environment_error';assert not (N/'runs'/(i['id']+'-practical-v3')).exists()
mod.save(R/'followup-freeze-v3.json',{'started_at_utc':mod.utc(),'selection':mod.identity(R/'selection-freeze-v1.json'),'runner':mod.identity(src),'launcher':mod.identity(__file__),'candidates':keys,'why':'Reproduce known bootstrap defects only after bounded minimum profile repair. No repeat of source verdicts already obtained; strict SHA/locks and candidates unchanged.','first_queue':mod.identity(R/'queue-closed-v1.json'),'intentional_pre_execution_skips':sorted(skips),'unexpected_first_queue_errors':unexpected,'max_concurrent_full_builds':2,'models':0,'uploads':0});errors=[]
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 jobs={pool.submit(mod.run,i,'practical-v3'):i for i in items}
 for job in concurrent.futures.as_completed(jobs):
  i=jobs[job]
  try:job.result()
  except Exception as exc:
   e={'candidate_id':i['id'],'exception':str(exc),'traceback':traceback.format_exc(),'at_utc':mod.utc()};mod.save(R/(i['id']+'-followup-error.json'),e);errors.append(e);print('FOLLOWUP_ERROR',i['id'],repr(exc),flush=True)
mod.save(R/'queue-closed-v3.json',{'at_utc':mod.utc(),'submitted':len(items),'errors':errors,'all_futures_observed':True});print('FOLLOWUP_CLOSED',len(items),'errors',len(errors),flush=True);sys.exit(bool(errors))
