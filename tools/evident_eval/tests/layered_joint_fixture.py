"""Disposable original-driver/CLI/suite fixture. No official package is built."""
import hashlib,json,os,shutil,sys,time,subprocess
from pathlib import Path
from unittest.mock import patch
from tools.evident_eval import official,official_suite
from tools.evident_eval.child_environment import child_environment
from tools.evident_eval.source import sha,save,inventory
from tools.evident_eval.tests import test_official_feedback as agent_fixture


def run_case(root,*,exit_code=7,signal=None,noise_bytes=0,observer_fail=False,receipt_fail=False,
             channel_fail=False,view_fail=False,conflicting_receipt_exit=None,source_io_fail=False,artifacts=False,detail_pressure=False,late_conflict=False,cancel_reentry=False,candidate_chain=False,trace_mode='failure_detail',dependency_failure=False):
    source=Path(__file__).resolve().parents[3];root=Path(root);root.mkdir(parents=True)
    bundle=root/'bundle';case=bundle/'cases/toy-case'
    for name in ('config','dependencies','input'):(case/name).mkdir(parents=True)
    (bundle/'tools').mkdir();driver=Path(official.BUNDLE)/'tools/build-case-docker'
    assert sha(driver)==official.SCRIPT_SHA256
    shutil.copy2(driver,bundle/'tools/build-case-docker')
    manifest=dict(schema_version='1.0',case_id='toy-case',package_type='rpm',security_mode='privileged',
      build=dict(recipe='input/p.dsc',backend='obs-rpm',buildconfig='config/buildconfig',dependency_lock='config/dependency-lock.json',
        dependency_dirs=['dependencies'],architecture='aarch64',timeout_seconds=90,jobs=1,vm_type='docker:privileged'),
      patch_policy=dict(allowed_paths=['input/**'],forbidden_paths=['config/**','dependencies/**']),
      expected_artifacts=dict(binary=['*.rpm'],source=['*.src.rpm']))
    save(case/'manifest.json',manifest);(case/'config/buildconfig').write_text('# synthetic only\n')
    save(case/'config/dependency-lock.json',dict(dependencies=[],dependency_count=0))
    (case/'input/p.dsc').write_text('Source: synthetic\nVersion: 1\n')
    config=dict(observer_fail=observer_fail,receipt_fail=receipt_fail,channel_fail=channel_fail,view_fail=view_fail,detail_pressure=detail_pressure,late_conflict=late_conflict,cancel_reentry=cancel_reentry)
    if conflicting_receipt_exit is not None:config['conflicting_receipt_exit']=conflicting_receipt_exit
    save(root/'fault.json',config);(root/'starts').write_text('')
    program='''import os,sys,time,signal,resource,shutil
from pathlib import Path
a=sys.argv[1:]
if '--wipe' in a:raise SystemExit(0)
with open('/evident-joint-starts','a') as count:count.write('started\\n')
log=Path(a[a.index('--logfile')+1]);log.unlink(missing_ok=True)
if SOURCE_IO:resource.setrlimit(resource.RLIMIT_FSIZE,(1024,1024));signal.signal(signal.SIGXFSZ,signal.SIG_IGN)
try:
 with log.open('wb') as f:
  f.write(b'rpmbuild synthetic fixture only\\n')
  if DEPENDENCY_FAILURE:f.write(b'unresolvable: synthetic fixture missing dependency\\n')
  for n in range(NOISE//65536):f.write(b'x'*65535+b'\\n')
  f.write(b'finished "build p.dsc"\\n' if ARTIFACTS else b'error: synthetic failure at tail\\xff\\n')
except OSError as error:
 log.parent.joinpath('synthetic-source-error.txt').write_text(str(error))
if ARTIFACTS:
 destination=Path(a[a.index('--root')+1])/'home/abuild/rpmbuild'
 for kind in ('RPMS','SRPMS'):shutil.copytree('/evident-synthetic-rpm/'+kind,destination/kind,dirs_exist_ok=True)
if CANCEL:
 child=os.fork()
 if child==0:
  signal.signal(signal.SIGTERM,signal.SIG_IGN)
  time.sleep(30)
  raise SystemExit(0)
 log.parent.joinpath('synthetic-child-pid').write_text(str(child))
 time.sleep(30)
time.sleep(.8)
if SIGNAL:os.kill(os.getpid(),SIGNAL)
raise SystemExit(EXIT)
'''.replace('SOURCE_IO',repr(source_io_fail)).replace('NOISE',repr(noise_bytes)).replace('SIGNAL',repr(signal)).replace('EXIT',repr(exit_code)).replace('ARTIFACTS',repr(artifacts)).replace('CANCEL',repr(cancel_reentry)).replace('DEPENDENCY_FAILURE',repr(dependency_failure))
    build=root/'synthetic-build';build.write_text('#!/usr/bin/python3\n'+program);build.chmod(0o755)
    wrapper=root/'docker-synthetic-only'
    mounts=[str(build)+',dst=/usr/lib/build/build,readonly',str(root/'fault.json')+',dst=/evident-joint-fixture.json,readonly',str(root/'starts')+',dst=/evident-joint-starts']
    if artifacts:
        artifact_pins=json.loads((Path(__file__).parent/'fixtures/layered_acceptance/synthetic_rpm_pins.json').read_bytes())
        for item in artifact_pins['artifacts'].values():assert sha(Path(item['path']))==item['sha256']
        rpmroot=root/'rpm';rpmroot.mkdir()
        for name,item in artifact_pins['artifacts'].items():
            path=rpmroot/Path(name).relative_to('rpm');path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(item['path'],path)
        mounts.append(str(rpmroot)+',dst=/evident-synthetic-rpm,readonly')
    script='#!/usr/bin/python3\nimport os,sys,uuid\na=sys.argv[1:]\nif a and a[0]=="run":\n i=a.index('+repr(official.IMAGE)+')\n'
    script+=' a[i:i]='+repr([v for m in mounts for v in ('--mount','type=bind,src='+m)])+'\n'
    script+=' a[1:1]=["--cidfile",'+repr(str(root/'container-'))+'+uuid.uuid4().hex+".id"]\n'
    script+=' a=["/evident-code/tools/evident_eval/tests/layered_joint_entry.py" if x=="/evident-code/tools/evident_eval/official_capture_entry.py" else x for x in a]\n'
    script+='os.execv("/usr/bin/docker",["/usr/bin/docker",*a])\n';wrapper.write_text(script);wrapper.chmod(0o755)
    tools=Path('/opt/buildbench-official10/offline-checks/investigation2-20261023/native-tools-v2')
    pins={str(p):sha(p) for p in (source/'tools/evident_eval').glob('*.py')}
    pins.update({str(tools/n):sha(tools/n) for n in ('pins.json','loader','bin/strace')})
    profile=official.pin_profile(bundle,'toy-case');profile.update(cpu_quota=2,cpuset_cpus='0,2',failure_capture=dict(
      code_root=str(source),tools_root=str(tools),pins=pins,environment='synthetic',candidate_hash='fixture',trace_mode=trace_mode,
      diagnostic_image='sha256:184acd8f5618cef4f6ea0c50a2de3e26c07c4a22ebb031a2b8cc6abeb7a2cde4'))
    h=agent_fixture.OfficialFeedback(methodName='runTest');h.setUp()
    run=root/'suite';shutil.copytree(h.run,run);h.doCleanups();(run/'implementation').mkdir()
    # A legal provider answer ends this fixture's first real Agent turn, no edit.
    provider=run/'agent/src/provider.py'
    provider.write_text(provider.read_text()+agent_fixture.STUB.replace("if any(x.get('type')=='function_call_output' for x in items) or",
        "if ev['build_attempt']>1 or any(x.get('type')=='function_call_output' for x in items) or" if candidate_chain else 'if True or'))
    if candidate_chain:
        runtime=run/'agent/src/runtime.py'
        runtime.write_text(runtime.read_text()+'''
_joint_start_round=RoundTimeBudget.start_round
def _joint_record_previous_round(self,number):
    if self.round and self.status_path:
        elapsed=self.clock()-self.started
        path=pathlib.Path(self.status_path).parent/'joint-time-accounting.jsonl'
        with path.open('a') as stream:stream.write(json.dumps(dict(round=self.round,elapsed=elapsed,
            active=self.active_elapsed(),paused=self.paused,total=self.total))+'\\n')
    return _joint_start_round(self,number)
RoundTimeBudget.start_round=_joint_record_previous_round
''')
    ws=run/'cases/toy-case/workspace'
    row=dict(case_id='toy-case',workspace=str(ws),initial_tree=inventory(ws/'work/repo'),profile=profile)
    settings={**h.config,'cases':[row],'repair_protocol':'agent-feedback-v2'}
    save(run/'progress.json',[dict(case_id='toy-case',phase='prepared')]);save(run/'results.json',[])
    save(run/'freeze.json',dict(files={str(p.relative_to(run)):sha(p) for p in (run/'agent').rglob('*') if p.is_file()}))
    capture=official.capture_identity;phases=[];real_phase=official_suite.phase
    def binding(*args):
        return {**capture(*args),'build_entry':dict(path='/usr/lib/build/build',sha256=sha(build))}
    def phase(run_,command,cwd,env_,log,output,timeout):
        output=Path(output)
        if command[command.index('-m')+1]=='tools.evident_eval.preflight_v2':
            from tools.evident_eval.official_feedback import candidate_hash
            workspace=Path(command[command.index('--workspace')+1]);export=output/'export';export.mkdir(parents=True)
            recipe=export/'p.dsc';shutil.copy2(case/'input/p.dsc',recipe)
            save(export/'source-audit.json',dict(status='verified',candidate_hash=candidate_hash(workspace/'work/repo'),
                dsc=str(recipe),dsc_sha256=sha(recipe),source_files=[]))
            log=output/'preflight.log';log.write_text('Synthetic prepared export only; not package validation.\n')
            save(output/'preflight.json',dict(status='pass',log_path=str(log),patch_review={'status':'pass'},source_audit=str(export/'source-audit.json')))
            return 0
        assert command[command.index('-m')+1]=='tools.evident_eval.official'
        phases.append(command)
        actual=[sys.executable,'-B','-m','tools.evident_eval.tests.layered_joint_phase',str(root),*command[4:]]
        return real_phase(run_,actual,source,env_,log,output,timeout)
    started=time.monotonic()
    with patch.object(official,'capture_identity',side_effect=binding), \
         patch.object(official_suite,'agent_environment',return_value=child_environment()),patch.object(official_suite,'phase',side_effect=phase):
        if candidate_chain:
            baseline={**h.baseline,'log_path':str(run/'baseline.log')}
            summary=official_suite.run_feedback_episode(run,row,settings,baseline,child_environment(),lambda *a:None,phase_runner=phase)
            result=summary
        else:
            summary=official_suite._execute(run,settings,None)
            result=json.loads((run/'results.json').read_bytes())[0]
    containers=[]
    for cidfile in root.glob('container-*.id'):
        cid=cidfile.read_text().strip()
        inspection=subprocess.run(['/usr/bin/docker','inspect',cid],env={**child_environment(),'DOCKER_HOST':official.SOCKET},capture_output=True,text=True,timeout=10)
        assert inspection.returncode!=0 and 'no such' in inspection.stderr.lower(),inspection.stdout+inspection.stderr
        containers.append(dict(id=cid,absent=True,inspect_returncode=inspection.returncode,stderr=inspection.stderr))
    assert containers
    callfiles=list(run.glob('cases/*/native-agent/workspace/output/offline-calls'))
    calls=sum(int(p.read_text()) for p in callfiles)
    record=dict(result=result,summary=summary,provider_calls=calls,target_starts=len((root/'starts').read_text().splitlines()),
       phases=phases,elapsed=time.monotonic()-started,containers=containers,container_absent=True,driver_sha256=sha(bundle/'tools/build-case-docker'),
       phase_processes=[json.loads(p.read_bytes()) for p in run.rglob('phase-process.json')],
       time_accounting=[json.loads(line) for p in run.rglob('joint-time-accounting.jsonl') for line in p.read_text().splitlines()],
       fixture_sha256={p.name:sha(p) for p in (build,root/'fault.json',wrapper)},models=0,official_cases=0,
       log_fixture_contract=dict(version='joint-log-fixture-v2',sha256=sha(Path(__file__).parent/'fixtures/layered_acceptance/joint-log-fixture-v2.json')))
    save(root/'joint-result.json',record)
    return record
