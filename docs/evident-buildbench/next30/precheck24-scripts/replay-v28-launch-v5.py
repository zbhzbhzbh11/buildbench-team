import pathlib,json,sys,importlib.util,subprocess,traceback
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());src=R/'runner-practical-v5.py'
spec=importlib.util.spec_from_file_location('practical_v5',src);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
assert (R/'queue-closed-v4.json').exists();items=[i for i in mod.read(R/'selection-freeze-v1.json') if i['id'].startswith(('kdsoap-','xsimd-'))];assert len(items)==2
active=subprocess.check_output(['docker','ps','--filter','name=bb-replay-','--format','{{.Names}}'],text=True).splitlines();assert len(active)<=2 and all(n.endswith('practical-v3') for n in active)
def profile(source,item):
 s=source.read_text();a=s.index(" series=contract['original_platform']['series'];");b=s.index(' configpath=case/',a);env={'read':mod.read,'sha':mod.sha,'TEMPLATES':mod.TEMPLATES,'pathlib':pathlib};exec('def profile(contract,item):\n'+s[a:b]+' return base,cfg,deltas\n',env);return env['profile'](mod.read(item['official_contract']['path']),item)
delta=[]
for item in mod.read(R/'selection-freeze-v1.json'):
 a=profile(R/'runner-practical-v4.py',item);b=profile(src,item)
 if a[1]!=b[1]:delta.append({'candidate_id':item['id'],'old_config_sha256':mod.hashlib.sha256(a[1]).hexdigest(),'new_config_sha256':mod.hashlib.sha256(b[1]).hexdigest(),'deltas':b[2]})
assert {d['candidate_id'] for d in delta}=={i['id'] for i in items}
for item in items:
 prior=N/'runs'/(item['id']+'-practical-v4');assert mod.read(prior/'receipt.json')['status']=='environment_error';assert 'nothing provides bash-completion' in (prior/'obs-results/build.log').read_text();assert not (N/'runs'/(item['id']+'-practical-v5')).exists()
mod.save(R/'followup-freeze-v5.json',{'at_utc':mod.utc(),'runner':mod.identity(src),'launcher':mod.identity(__file__),'prior_queue':mod.identity(R/'queue-closed-v4.json'),'resource_policy':mod.identity(R/'resource-policy-v2.json'),'concurrent_other_containers':active,'this_queue_workers':1,'global_max_workers':3,'configuration_delta_only_two_candidates':delta,'reason':'Actual prep failures support removing extra shell-completion Support token, tested RED/GREEN. No repeat of valid source verdicts; exact candidate/DSC/payloads unchanged.'})
errors=[]
for i in items:
 try:mod.run(i,'practical-v5')
 except Exception as exc:
  e={'candidate_id':i['id'],'exception':str(exc),'traceback':traceback.format_exc(),'at_utc':mod.utc()};mod.save(R/(i['id']+'-v5-orchestration-error.json'),e);errors.append(e);print('ERROR',e,flush=True)
mod.save(R/'queue-closed-v5.json',{'at_utc':mod.utc(),'submitted':len(items),'errors':errors,'all_futures_observed':True});print('V5_CLOSED',len(items),'errors',len(errors),flush=True);sys.exit(bool(errors))
