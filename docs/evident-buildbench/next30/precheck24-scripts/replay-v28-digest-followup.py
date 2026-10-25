import pathlib,json,sys,importlib.util,subprocess,time,traceback,os
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());src=R/'runner-practical-v6.py';spec=importlib.util.spec_from_file_location('practical_digest6',src);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);item=next(i for i in mod.read(R/'selection-freeze-v1.json') if i['id'].startswith('r-cran-digest-'))
assert mod.read(N/'runs'/(item['id']+'-practical-v3')/'receipt.json')['status']=='environment_error';assert 'have choice for libjpeg-dev' in (N/'runs'/(item['id']+'-practical-v3')/'obs-results/build.log').read_text();assert not (N/'runs'/(item['id']+'-practical-v6')).exists()
results=[]
for rev,expected,label in [('v5',1,'jpeg-shared-red-v1.log'),('v6',0,'bootstrap-green-v6-shared.log')]:
 env={**os.environ,'EVIDENT_PRACTICAL_RUNNER':str(R/('runner-practical-'+rev+'.py'))};q=subprocess.run(['python3',str(W/'tmp/replay-v28-test-bootstrap-v6.py')],capture_output=True,text=True,env=env);assert q.returncode==expected,q.stdout+q.stderr
 with (R/label).open('x') as f:f.write(q.stdout+q.stderr)
 results.append({'runner':rev,'exit_code':q.returncode,'log':mod.identity(R/label)})
mod.save(R/'bootstrap-test-result-v6-shared.json',results);print('7 tests RED/GREEN; WAIT_V3_CLOSED before digest full build',flush=True)
while not (R/'queue-closed-v3.json').exists():time.sleep(10)
active=subprocess.check_output(['docker','ps','--filter','name=bb-replay-','--format','{{.Names}}'],text=True).splitlines();assert len(active)<=2 and all(n.endswith(('practical-v5','practical-v6')) for n in active),active
mod.save(R/'followup-freeze-v6-digest.json',{'at_utc':mod.utc(),'runner':mod.identity(src),'launcher':mod.identity(__file__),'candidate':item['id'],'resource_policy':mod.identity(R/'resource-policy-v2.json'),'concurrent_containers':active,'v3_all_closed':mod.identity(R/'queue-closed-v3.json'),'global_max_workers':3,'this_workers':1,'reason':'Same observed JPEG real/virtual choice as lib2geom; retain all3 exact packages. This is the affected official-positive control. Candidate/source/tests unchanged. Seven config tests RED/GREEN; actual full verdict required.'})
errors=[]
try:mod.run(item,'practical-v6')
except Exception as exc:
 errors.append({'candidate_id':item['id'],'exception':str(exc),'traceback':traceback.format_exc(),'at_utc':mod.utc()});mod.save(R/'digest-v6-orchestration-error.json',errors[-1]);print('ERROR',errors[-1],flush=True)
mod.save(R/'queue-closed-v6-digest.json',{'at_utc':mod.utc(),'submitted':1,'errors':errors,'all_futures_observed':True});print('DIGEST6_CLOSED',len(errors),flush=True);sys.exit(bool(errors))
