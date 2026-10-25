"""宿主侧官方工具：仅预检，或在 Agent 退出后独立验证完整源码包。"""
import argparse
import contextlib
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from .source import export_worktree, save, sha, inventory
from .child_environment import child_environment

IMAGE='sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641'
SCRIPT_SHA256='d2f86f6ab79f07142ca78dd98c22d973db3d95dfd82fed8a0df34b63b5717fef'
BUNDLE='/opt/buildbench-official10/buildbench-local-development-v1'
SOCKET='unix:///run/buildbench-official10/docker.sock'


def inside(root, relative):
    root=Path(root).resolve();name=Path(relative)
    if name.is_absolute() or '..' in name.parts or not name.parts:
        raise ValueError('unsafe_official_path')
    target=root/name
    if not target.resolve().is_relative_to(root):raise ValueError('unsafe_official_path')
    return target


def pin_profile(bundle, case_id, docker_host=SOCKET):
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',case_id):raise ValueError('invalid_case_id')
    if not docker_host.startswith('unix:///'):raise ValueError('local_docker_socket_required')
    bundle=Path(bundle).resolve();case=bundle/'cases'/case_id
    if not (case/'manifest.json').is_file():raise ValueError('official_material_unavailable')
    manifest=json.loads((case/'manifest.json').read_text(encoding='utf-8-sig'))
    if manifest.get('case_id')!=case_id:raise ValueError('official_identity_mismatch')
    names=['manifest.json',manifest['build']['buildconfig'],manifest['build']['dependency_lock']]
    return {'case_id':case_id,'case_dir':str(case),'bundle_root':str(bundle),'image':IMAGE,
            'architecture':manifest['build']['architecture'],'docker_host':docker_host,
            'script_sha256':sha(bundle/'tools/build-case-docker'),
            'material_sha256':{name:sha(inside(case,name)) for name in names}}


def verify_profile(profile):
    if profile.get('image')!=IMAGE:raise ValueError('official_runtime_identity_changed')
    case=Path(profile['case_dir']);bundle=Path(profile['bundle_root'])
    if sha(bundle/'tools/build-case-docker')!=profile['script_sha256']:raise ValueError('official_material_changed:script')
    for name,digest in profile['material_sha256'].items():
        if sha(inside(case,name))!=digest:raise ValueError('official_material_changed:'+name)
    manifest=json.loads((case/'manifest.json').read_text(encoding='utf-8-sig'))
    if manifest['case_id']!=profile['case_id'] or manifest['build']['architecture']!=profile['architecture']:
        raise ValueError('official_identity_mismatch')
    return manifest


def _link_or_copy(source, destination):
    # 只对以只读方式挂载的官方配置和冻结依赖复用 inode；跨盘自动复制。
    if Path(source).is_symlink():raise ValueError('official_symlink_not_supported')
    try:os.link(source,destination)
    except OSError as error:
        if error.errno not in (errno.EXDEV,errno.EPERM,errno.EACCES,errno.ENOTSUP):raise
        shutil.copy2(source,destination)


def stage_case(profile, exported, destination):
    manifest=verify_profile(profile);template=Path(profile['case_dir']);exported=Path(exported);destination=Path(destination)
    if destination.exists():raise ValueError('preserve_existing_stage')
    recipe=inside(template,manifest['build']['recipe']).name
    if not recipe.endswith('.dsc') or not (exported/recipe).is_file():raise ValueError('official_source_recipe_mismatch')
    if (exported/recipe).is_symlink():raise ValueError('unsafe_source_package')
    if len(list(exported.glob('*.dsc')))!=1:raise ValueError('expected_one_source_dsc')
    def identity(path):
        text=path.read_text(encoding='utf-8')
        fields=[re.search(r'^'+name+r':\s*(.+)$',text,re.M) for name in ('Source','Version')]
        if not all(fields):raise ValueError('source_identity_missing')
        return tuple(field[1].strip() for field in fields)
    if identity(exported/recipe)!=identity(inside(template,manifest['build']['recipe'])):
        raise ValueError('source_identity_changed')
    shutil.copytree(template,destination,ignore=shutil.ignore_patterns('input'),copy_function=_link_or_copy)
    source=destination/'input';source.mkdir()
    for path in exported.iterdir():
        if path.is_file() and not path.is_symlink() and (path.name.endswith('.dsc') or '.tar.' in path.name or path.name.endswith('.diff.gz')):
            shutil.copy2(path,source/path.name)
    return destination


def result_status(result, diagnostics, profile):
    aliases={'arm64':'aarch64','amd64':'x86_64'}
    actual=aliases.get(result.get('target_arch'),result.get('target_arch'))
    expected=aliases.get(profile['architecture'],profile['architecture'])
    if result.get('case_id')!=profile['case_id'] or actual!=expected:raise ValueError('official_result_identity_mismatch')
    if result.get('timed_out'):return 'timeout'
    if result.get('status')=='succeeded':
        valid=(result.get('build_exit_code')==0 and result.get('artifact_validation_passed') is True
               and any(x.get('kind')=='binary' for x in result.get('artifacts',[])))
        return 'success' if valid else 'environment_error'
    execution=diagnostics.get('execution',{})
    return 'build_failed' if execution.get('stage')=='package_build' and execution.get('reached_real_build') is True else 'environment_error'


def resource_arguments(environment):
    result=[]
    quota=environment.get('EVIDENT_OFFICIAL_CPUS')
    cpuset=environment.get('EVIDENT_OFFICIAL_CPUSET_CPUS')
    if quota is not None:
        try:value=float(quota)
        except (TypeError,ValueError):raise ValueError('invalid_cpu_quota') from None
        if not math.isfinite(value) or value<=0:raise ValueError('invalid_cpu_quota')
        result.append('--cpus='+str(quota))
    if cpuset is not None:
        if not isinstance(cpuset,str) or not re.fullmatch(r'[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*',cpuset):
            raise ValueError('invalid_cpuset_cpus')
        for part in cpuset.split(','):
            bounds=list(map(int,part.split('-')))
            if len(bounds)==2 and bounds[0]>bounds[1]:raise ValueError('invalid_cpuset_cpus')
        result.append('--cpuset-cpus='+cpuset)
    return result


def docker_arguments(arguments, job):
    if not arguments or arguments[0]!='run':return arguments
    valued={'-e','--env','-v','--volume','--user','--group-add','--entrypoint','--mount','--platform','--name','--label','--network'}
    flags={'--rm','--privileged','--read-only','-i','-t'}
    index=1
    while index<len(arguments) and arguments[index].startswith('-'):
        option=arguments[index]
        if option in valued:index+=2
        elif option in flags or '=' in option:index+=1
        else:raise ValueError('unsupported_official_docker_option')
    if index>=len(arguments) or arguments[index]!=IMAGE:raise ValueError('official_runtime_identity_changed')
    if os.environ.get('EVIDENT_CAPTURE_CODE'):
        extra=['-v',os.environ['EVIDENT_CAPTURE_CODE']+':/evident-code:ro',
               '-v',os.environ['EVIDENT_CAPTURE_TOOLS']+':/evident-native:ro',
               '-e','EVIDENT_CAPTURE_IDENTITY='+os.environ['EVIDENT_CAPTURE_IDENTITY'],'--entrypoint','/usr/bin/python3']
        if os.environ.get('EVIDENT_OUTCOME_ROOT'):
            extra+=['-v',os.environ['EVIDENT_OUTCOME_ROOT']+':/evident-outcome:ro',
                '-e','EVIDENT_OUTCOME_SOCKET=/evident-outcome/channel',
                '-e','EVIDENT_OUTCOME_TOKEN='+os.environ['EVIDENT_OUTCOME_TOKEN']]
        arguments=[*arguments[:index],*extra,arguments[index],'/evident-code/tools/evident_eval/official_capture_entry.py',*arguments[index+1:]]
    return ['run','--pull=never','--network=none','--memory=8g',*resource_arguments(os.environ),
            '--label=evident.baseline.official='+job,*arguments[1:]]


def run_docker_shim():
    binary=os.environ['EVIDENT_REAL_DOCKER']
    os.execv(binary,[binary,*docker_arguments(sys.argv[1:],os.environ['EVIDENT_OFFICIAL_JOB'])])


def execution_environment(profile, output):
    if os.name!='posix':raise ValueError('official_tool_requires_linux_host')
    binary=shutil.which('docker')
    if not binary:raise ValueError('docker_unavailable')
    directory=Path(output)/'bin';directory.mkdir()
    script=directory/'docker'
    script.write_text('#!/usr/bin/python3\nfrom tools.evident_eval.official import run_docker_shim\nrun_docker_shim()\n')
    script.chmod(0o755)
    env=child_environment()
    # Only these named resource inputs may cross the runtime boundary.
    for key in ('EVIDENT_OFFICIAL_CPUS','EVIDENT_OFFICIAL_CPUSET_CPUS'):
        if key in os.environ:env[key]=os.environ[key]
    if profile.get('cpu_quota') is not None:env['EVIDENT_OFFICIAL_CPUS']=str(profile['cpu_quota'])
    if profile.get('cpuset_cpus') is not None:env['EVIDENT_OFFICIAL_CPUSET_CPUS']=profile['cpuset_cpus']
    resource_arguments(env)
    env.update(DOCKER_HOST=profile['docker_host'],DOCKER_DEFAULT_PLATFORM='linux/arm64',
        BUILD_CASE_RUNTIME_IMAGE=IMAGE,EVIDENT_REAL_DOCKER=binary,EVIDENT_OFFICIAL_JOB=uuid.uuid4().hex,
        PYTHONPATH=str(Path(__file__).resolve().parents[2]),PATH=str(directory)+os.pathsep+env.get('PATH',''))
    save(Path(output)/'job.json',{'job':env['EVIDENT_OFFICIAL_JOB'],'docker_host':profile['docker_host']})
    return env


def capture_environment(capture,profile,output,candidate,is_candidate):
    code=Path(capture['code_root']).resolve();tools=Path(capture['tools_root']).resolve()
    pins=capture.get('pins',{})
    required=set((code/'tools/evident_eval').glob('*.py'))|{tools/'pins.json',tools/'loader',tools/'bin/strace'}
    if not (code/'tools/evident_eval/official_capture_entry.py').is_file() or not all(p.is_file() for p in required):
        raise ValueError('failure_capture_material_missing')
    if not required.issubset({Path(p).resolve() for p in pins}):raise ValueError('failure_capture_requires_complete_pins')
    for path,digest in pins.items():
        if sha(Path(path))!=digest:raise ValueError('failure_capture_pin_changed')
    native=json.loads((tools/'pins.json').read_text())
    if not native or any(not Path(p).is_file() or sha(Path(p))!=h for p,h in native.items()):raise ValueError('failure_capture_native_pin_changed')
    identity=capture_identity(capture,profile,output,candidate,is_candidate)
    return dict(EVIDENT_CAPTURE_CODE=str(code),EVIDENT_CAPTURE_TOOLS=str(tools),EVIDENT_CAPTURE_IDENTITY=json.dumps(identity))


def capture_identity(capture,profile,output,candidate,is_candidate):
    from .trace_strategy import validate_mode,STRATEGY_VERSION,WORKER_POLICY,PARSER_PROTOCOL,DEFAULT_MODE,capture_policy
    identity=dict(origin='candidate' if is_candidate else 'baseline',candidate_hash=candidate or capture.get('candidate_hash'),
        case_id=profile['case_id'],build_id=hashlib.sha256(str(Path(output).resolve()).encode()).hexdigest()[:24],
        environment=capture['environment'],target=profile['architecture'],image=IMAGE,
        trace_mode=validate_mode(capture.get('trace_mode',DEFAULT_MODE)),trace_strategy_version=STRATEGY_VERSION,
        trace_worker_policy=WORKER_POLICY,trace_parser_protocol=PARSER_PROTOCOL,
        capture_policy=capture_policy(capture.get('trace_mode',DEFAULT_MODE)))
    if not identity['candidate_hash']:raise ValueError('failure_capture_candidate_identity_missing')
    return identity


def cleanup(environment):
    command=[environment['EVIDENT_REAL_DOCKER'],'ps','-q','--filter','label=evident.baseline.official='+environment['EVIDENT_OFFICIAL_JOB']]
    ids=subprocess.run(command,env=environment,capture_output=True,text=True,timeout=10,check=True).stdout.split()
    if ids:subprocess.run([environment['EVIDENT_REAL_DOCKER'],'kill',*ids],env=environment,capture_output=True,timeout=10,check=True)


def run_logged(command, environment, log, timeout, stderr_log=None, *, bridge=None, activity_deadline=None, cancel_file=None):
    with contextlib.ExitStack() as stack:
        stream=stack.enter_context(Path(log).open('wb'))
        errors=stack.enter_context(Path(stderr_log).open('wb')) if stderr_log else subprocess.STDOUT
        process=subprocess.Popen(command,env=environment,stdout=stream,stderr=errors,start_new_session=True)
        try:
            try:
                end=time.monotonic()+timeout
                while True:
                    if cancel_file and Path(cancel_file).exists():raise subprocess.TimeoutExpired(command,timeout)
                    if time.monotonic()>=end or (activity_deadline is not None and time.monotonic()>=activity_deadline+(bridge.wait_seconds if bridge else 0)):
                        raise subprocess.TimeoutExpired(command,timeout)
                    try:return {'exit_code':process.wait(timeout=min(.05,max(.001,end-time.monotonic()))),'timed_out':False}
                    except subprocess.TimeoutExpired:continue
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL);process.wait()
                return {'exit_code':124,'timed_out':True}
        finally:
            if process.poll() is None:os.killpg(process.pid,signal.SIGKILL);process.wait()
            cleanup(environment)


def preflight(profile, output):
    verify_profile(profile);output=Path(output);output.mkdir(parents=True,exist_ok=False)
    environment=execution_environment(profile,output)
    check=subprocess.run(['docker','image','inspect','--format','{{.Id}}',IMAGE],env=environment,capture_output=True,text=True,timeout=15,check=True)
    if check.stdout.strip()!=IMAGE:raise ValueError('official_runtime_identity_changed')
    code=('import json; from pathlib import Path; from build_case.manifest import load_manifest; '
          'from build_case.preflight import inspect_dependencies; m=load_manifest(Path("/case")); '
          'r=inspect_dependencies(m,Path("/case")); print(json.dumps({"case_id":m.case_id,"preflight":r.to_dict()})); '
          'raise SystemExit(0 if r.passed else 1)')
    command=['docker','run','--rm','--entrypoint','python3','-e','PYTHONPATH=/opt/docker-validator/src',
             '-v',profile['case_dir']+':/case:ro',IMAGE,'-c',code]
    execution=run_logged(command,environment,output/'preflight.log',180,output/'stderr.log')
    if execution['exit_code']!=0:raise ValueError('official_preflight_failed:'+str(output/'preflight.log'))
    receipt=json.loads((output/'preflight.log').read_text(encoding='utf-8'))
    if receipt.get('case_id')!=profile['case_id'] or receipt.get('preflight',{}).get('passed') is not True:
        raise ValueError('official_preflight_identity_mismatch')
    verify_profile(profile);receipt.update(image=IMAGE,official_environment=True)
    save(output/'receipt.json',receipt);return receipt


def validate(profile, output, workspace=None, source_dir=None, timeout=None, prepared_export=None, *, phase_file=None, phase_identity=None, activity_deadline=None, cancel_file=None):
    started=time.monotonic();manifest=verify_profile(profile);output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    save(output/'profile.json',profile)
    preflight(profile,output/'preflight')
    staged=Path(profile['case_dir']);candidate=None
    if workspace:
        try:
            if prepared_export:
                audit=json.loads(Path(prepared_export).read_text())
                expected=hashlib.sha256(json.dumps(inventory(Path(workspace)/'work/repo'),sort_keys=True).encode()).hexdigest()
                if audit.get('status')!='verified' or audit.get('candidate_hash')!=expected:raise ValueError('prepared_export_candidate_mismatch')
                dsc=Path(audit['dsc'])
                if dsc.is_symlink() or dsc.parent.resolve()!=Path(prepared_export).parent.resolve() or sha(dsc)!=audit['dsc_sha256']:
                    raise ValueError('prepared_export_changed')
                for ref in audit['source_files']:
                    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',ref['name']):raise ValueError('unsafe_source_name')
                    path=dsc.parent/ref['name']
                    if path.is_symlink() or sha(path)!=ref['sha256'] or path.stat().st_size!=ref['bytes']:raise ValueError('prepared_export_changed')
                save(output/'export/source-audit.json',audit)
            else:audit=export_worktree(Path(workspace),output/'export')
        except ValueError as error:
            # Known source export rejections are actionable candidate feedback.
            # Preserve real exporter logs; do not relabel infrastructure errors.
            code=str(error).split(':',1)[0]
            if code not in {'package_identity_changed','source_command_failed','expected_one_export_dsc',
                           'dsc_checksum_mismatch','missing_source_files','roundtrip_file_or_mode_changed',
                           'patch_sequence_changed'}:raise
            log=output/'export-rejection.log'
            with log.open('wb') as stream:
                stream.write(('Candidate export rejected: '+code+'\n').encode())
                for name in ('source-build.log','roundtrip.log'):
                    path=output/'export'/name
                    if path.is_file():stream.write(('\n'+name+'\n').encode()+path.read_bytes())
            feedback={'case_id':profile['case_id'],'status':'candidate_rejected','reason':code,
                      'candidate_hash':hashlib.sha256(json.dumps(inventory(Path(workspace)/'work/repo'),sort_keys=True).encode()).hexdigest(),
                      'artifacts':[],'log_path':str(log),'official_environment':True,'target_build_started':False,
                      'elapsed_seconds':round(time.monotonic()-started,3)}
            save(output/'feedback.json',feedback);return feedback
        source_dir=Path(audit['dsc']).parent;candidate=audit['candidate_hash']
    if source_dir:staged=stage_case(profile,source_dir,output/'case')
    environment=execution_environment(profile,output)
    command=['bash',str(Path(profile['bundle_root'])/'tools/build-case-docker'),
             '--worker-mode','isolated-chroot','--input',str(staged),'--output',str(output/'official-output')]
    if profile.get('failure_capture'):
        environment.update(capture_environment(profile['failure_capture'],profile,output,candidate,bool(workspace)))
        if phase_identity:
            if phase_identity.get('case_id')!=profile['case_id'] or phase_identity.get('candidate_hash')!=candidate:
                raise ValueError('phase_build_identity_mismatch')
            number=phase_identity.get('round')
            if type(number) is not int or not 1<=number<=3:raise ValueError('phase_build_round')
            capture_identity=json.loads(environment['EVIDENT_CAPTURE_IDENTITY']);capture_identity['round']=number
            environment['EVIDENT_CAPTURE_IDENTITY']=json.dumps(capture_identity)
    limit=manifest['build']['timeout_seconds']
    if timeout is not None:
        if timeout<=0:raise ValueError('invalid_build_timeout')
        limit=min(limit,timeout)
    remaining=limit-(time.monotonic()-started)
    if remaining<=0:raise ValueError('build_budget_consumed_by_preparation')
    save(output/'launch.json',{'command':command,'image':IMAGE,'candidate_hash':candidate,
         'cpu_quota':os.environ.get('EVIDENT_OFFICIAL_CPUS'),
         'cpuset_cpus':os.environ.get('EVIDENT_OFFICIAL_CPUSET_CPUS'),
         'memory_bytes':8*1024**3,'timeout_seconds':limit,'material_sha256':profile['material_sha256']})
    bridge=None;upstream=None
    if profile.get('failure_capture'):
        from .outcome_bridge import Receiver,Sender
        binding=json.loads(environment['EVIDENT_CAPTURE_IDENTITY'])
        upstream=Sender(binding,inherited=True)
        bridge=Receiver(binding,phase_file,phase_identity,forward=upstream)
        environment.update(EVIDENT_OUTCOME_ROOT=bridge.temp.name,EVIDENT_OUTCOME_TOKEN=bridge.token)
    try:
        try:
            options={k:v for k,v in dict(bridge=bridge,activity_deadline=activity_deadline,cancel_file=cancel_file).items() if v is not None}
            execution=run_logged(command,environment,output/'driver.log',remaining,**options)
        finally:
            if bridge:bridge.close()
        feedback={'case_id':profile['case_id'],'candidate_hash':candidate,'validator':'official_build_case_docker',
                  'target_build_started':True,
                  'status':'timeout' if execution['timed_out'] else 'environment_error','artifacts':[],
                  'exit_code':execution['exit_code'],'official_environment':True,
                  'log_path':str(output/'official-output/build.log'),'elapsed_seconds':round(time.monotonic()-started,3)}
        if bridge:
            feedback['target_outcome']=bridge.fact
            feedback['target_wait_seconds']=bridge.wait_seconds
            feedback['outer_outcome_received']=bridge.fact is not None
            feedback['target_build_started']=bool(bridge.fact and bridge.fact.get('launch_state')=='started')
            feedback['outcome_bridge_gaps']=bridge.errors
        if not execution['timed_out']:
            from .bounded_persistence import read_json
            from .outcome_bridge import diagnostic_projection
            result=None;diagnostics=None
            try:
                result=read_json(output/'official-output/build-result.json')
                diagnostics=read_json(output/'official-output/build-diagnostics.json')
            except (OSError,ValueError,TypeError,KeyError,TimeoutError) as error:
                feedback.update(status='environment_error',official_classification='unknown',official_receipt_gap=type(error).__name__)
            if bridge:
                trusted=bridge.official_result
                if trusted and not bridge.classification_conflict:
                    if result is not None and diagnostics is not None and (result!=trusted['result'] or diagnostic_projection(diagnostics)!=trusted['diagnostics']):
                        bridge.reject_official()
                        feedback.update(status='environment_error',official_classification='unknown',
                            official_classification_conflict=True,official_receipt_gap='official_result_conflict');result=diagnostics=None
                    else:
                        result=trusted['result'];diagnostics=trusted['diagnostics']
                        feedback['official_result_received']=True
                else:result=diagnostics=None
                if bridge.classification_conflict:
                    feedback.update(status='environment_error',official_classification='unknown',
                        official_classification_conflict=True,official_receipt_gap='official_result_conflict')
            if result is not None and diagnostics is not None:
                feedback['status']=result_status(result,diagnostics,profile)
                feedback['official_classification']=result['status']
            if feedback['status']=='success':
                for item in result['artifacts']:
                    if item.get('kind')!='binary':continue
                    path=inside(output/'official-output',item['path'])
                    if path.is_symlink() or not path.is_file() or sha(path)!=item['sha256'] or path.stat().st_size!=item['size_bytes']:
                        raise ValueError('official_artifact_changed')
                    feedback['artifacts'].append({**item,'path':str(path)})
        from .log_view import sample
        budget=min(5.,max(0.,activity_deadline+(bridge.wait_seconds if bridge else 0)-time.monotonic())) if activity_deadline else 5.
        feedback['log_observation']=sample(output/'official-output/build.log',output/'agent-build-view.log',seconds=budget,
            cancel=lambda:bool(cancel_file and Path(cancel_file).exists()),final=not execution['timed_out'] and (bridge.cli_finished if bridge else (output/'official-output/build-result.json').is_file()))
        if feedback['log_observation'].get('view_path'):feedback['agent_log_path']=feedback['log_observation']['view_path']
        scene=output/'official-output/failure-scene/diagnostic-scene.json'
        if scene.is_file():feedback['failure_scene']=str(scene)
        verify_profile(profile);save(output/'feedback.json',feedback);return feedback
    finally:
        if upstream:upstream.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bundle',type=Path,default=Path(BUNDLE));p.add_argument('--case-id',required=True)
    p.add_argument('--docker-host',default=SOCKET);p.add_argument('--output',type=Path)
    mode=p.add_mutually_exclusive_group(required=True);mode.add_argument('--check',action='store_true');mode.add_argument('--validate',action='store_true')
    source=p.add_mutually_exclusive_group();source.add_argument('--workspace',type=Path);source.add_argument('--source-dir',type=Path)
    p.add_argument('--timeout',type=int);p.add_argument('--prepared-export',type=Path);p.add_argument('--capture-config',type=Path);p.add_argument('--phase-file',type=Path);p.add_argument('--phase-identity');p.add_argument('--activity-deadline',type=float);p.add_argument('--cancel-file',type=Path);a=p.parse_args()
    if a.prepared_export and not (a.validate and a.workspace):p.error('--prepared-export requires --validate --workspace')
    if a.check and (a.workspace or a.source_dir):p.error('--check does not accept source inputs')
    if a.timeout is not None and a.timeout<=0:p.error('--timeout must be positive')
    profile=pin_profile(a.bundle,a.case_id,a.docker_host)
    if a.capture_config:profile['failure_capture']=json.loads(a.capture_config.read_text())
    if profile['script_sha256']!=SCRIPT_SHA256:p.error('official script version changed; review pins before running')
    output=(a.output or a.bundle.parent/'baseline-official-results'/(a.case_id+'-'+time.strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:8])).resolve()
    if output.is_relative_to(a.bundle.resolve()):p.error('output must be outside official bundle')
    if os.name!='posix':p.error('run on the configured Linux/WSL host')
    import fcntl
    with (a.bundle.parent/'baseline-official.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result=preflight(profile,output) if a.check else validate(profile,output,a.workspace,a.source_dir,a.timeout,a.prepared_export,phase_file=a.phase_file,phase_identity=json.loads(a.phase_identity) if a.phase_identity else None,activity_deadline=a.activity_deadline,cancel_file=a.cancel_file)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if a.check or result['status']=='success' else 1


if __name__=='__main__':sys.exit(main())
