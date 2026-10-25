import pathlib,json,sys,importlib.util,time,traceback,subprocess,datetime
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());src=R/'runner-practical-v4.py';spec=importlib.util.spec_from_file_location('practical_overlap',src);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
keys=['lua-struct-e446c1cb600b','kdsoap-b4fa0f68d5ce','xsimd-f8500642f49b'];policy=mod.read(R/'resource-policy-v2.json');assert policy['global_max_concurrent_cases']==3 and policy['v3_group_workers']==2 and policy['v4_group_workers']==1
print('WAIT_V3_ADMISSION; then one sequential worker alongside at most two v3 workers; global cap3',flush=True)
while not (R/'followup-freeze-v3.json').exists():time.sleep(10)
assert (R/'queue-closed-v1.json').exists(),'Initial2 worker group must have closed'
items=[i for i in mod.read(R/'selection-freeze-v1.json') if i['id'] in keys];assert len(items)==3
for i in items:
 old=N/'runs'/(i['id']+'-practical-v1');assert (old/'intentional-skip.json').exists() or mod.read(old/'receipt.json')['status']=='environment_error';assert not (N/'runs'/(i['id']+'-practical-v4')).exists()
mod.save(R/'followup-freeze-v4.json',{'started_at_utc':mod.utc(),'runner':mod.identity(src),'launcher':mod.identity(__file__),'selection':mod.identity(R/'selection-freeze-v1.json'),'candidates':keys,'why':'Minimum obsolete-Support profile repair; exact candidate/closure preserved. Sequential v4 group overlaps2-worker v3 group only after initial group closes.','resource_policy':mod.identity(R/'resource-policy-v2.json'),'admission_barrier':mod.identity(R/'followup-freeze-v3.json'),'this_group_workers':1,'global_max_concurrent_cases':3,'per_case_limits_unchanged':{'cpus':2,'memory':'8g','pids':2048},'models':0,'uploads':0});errors=[]
for i in items:
 try:
  active=subprocess.check_output(['docker','ps','--filter','name=bb-replay-','--format','{{.Names}}'],text=True).splitlines();assert len(active)<=2,('Would exceed3 case capacity',active);receipt=mod.run(i,'practical-v4')
 except Exception as exc:
  e={'candidate_id':i['id'],'exception':str(exc),'traceback':traceback.format_exc(),'at_utc':mod.utc()};mod.save(R/(i['id']+'-final-followup-error.json'),e);errors.append(e);print('FINAL_FOLLOWUP_ERROR',i['id'],repr(exc),flush=True)
mod.save(R/'queue-closed-v4.json',{'at_utc':mod.utc(),'submitted':len(items),'errors':errors,'all_results_observed':True});print('FINAL_FOLLOWUP_CLOSED',len(items),'errors',len(errors),flush=True);sys.exit(bool(errors))
