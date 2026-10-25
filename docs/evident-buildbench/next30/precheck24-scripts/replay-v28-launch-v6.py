import pathlib,json,sys,importlib.util,subprocess,time,traceback
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());src=R/'runner-practical-v6.py';spec=importlib.util.spec_from_file_location('practical_v6',src);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);item=next(i for i in mod.read(R/'selection-freeze-v1.json') if i['id'].startswith('lib2geom-'))
assert mod.read(N/'runs'/(item['id']+'-practical-v3')/'receipt.json')['status']=='environment_error';assert 'have choice for libjpeg-dev' in (N/'runs'/(item['id']+'-practical-v3')/'obs-results/build.log').read_text();assert not (N/'runs'/(item['id']+'-practical-v6')).exists()
def profile(source,i):
 s=source.read_text();a=s.index(" series=contract['original_platform']['series'];");b=s.index(' configpath=case/',a);env={'read':mod.read,'sha':mod.sha,'TEMPLATES':mod.TEMPLATES,'pathlib':pathlib};exec('def profile(contract,item):\n'+s[a:b]+' return base,cfg,deltas\n',env);return env['profile'](mod.read(i['official_contract']['path']),i)
delta=[]
for i in mod.read(R/'selection-freeze-v1.json'):
 a=profile(R/'runner-practical-v5.py',i);b=profile(src,i)
 if a[1]!=b[1]:delta.append({'candidate_id':i['id'],'old_config_sha256':mod.hashlib.sha256(a[1]).hexdigest(),'new_config_sha256':mod.hashlib.sha256(b[1]).hexdigest(),'not_automatically_applied_to_other_cases':True})
print('WAIT_CAPACITY: v5 reserves1 worker, v6 reserves1, require at most1 active v3 and all6 v3 tasks already admitted',flush=True)
while True:
 first=mod.read(R/'followup-freeze-v3.json');all_admitted=all((N/'runs'/(k+'-practical-v3')/'freeze.json').exists() for k in first['candidates']);active=subprocess.check_output(['docker','ps','--filter','name=bb-replay-','--format','{{.Names}}'],text=True).splitlines();assert all(n.endswith(('practical-v3','practical-v5')) for n in active),active
 if all_admitted and sum(n.endswith('practical-v3') for n in active)<=1:break
 time.sleep(10)
mod.save(R/'followup-freeze-v6.json',{'at_utc':mod.utc(),'runner':mod.identity(src),'launcher':mod.identity(__file__),'candidate':item['id'],'resource_policy':mod.identity(R/'resource-policy-v2.json'),'concurrent_containers':active,'all_six_v3_tasks_admitted':True,'v3_remaining_concurrent_slots_at_most':1,'v5_reserved_slots':1,'v6_reserved_slots':1,'global_max_workers':3,'v5_to_v6_potential_profile_changes':delta,'only_actual_replay_this_revision':[item['id']],'reason':'Only lib2geom hit unresolved JPEG real/virtual choice. Six offline tests RED/GREEN; retain source/locks/test commands. Existing other profiles stay at their actual frozen config.'})
errors=[]
try:mod.run(item,'practical-v6')
except Exception as exc:
 errors.append({'candidate_id':item['id'],'exception':str(exc),'traceback':traceback.format_exc(),'at_utc':mod.utc()});mod.save(R/'lib2geom-v6-orchestration-error.json',errors[-1]);print('ERROR',errors[-1],flush=True)
mod.save(R/'queue-closed-v6.json',{'at_utc':mod.utc(),'submitted':1,'errors':errors,'all_futures_observed':True});print('V6_CLOSED',len(errors),flush=True);sys.exit(bool(errors))
