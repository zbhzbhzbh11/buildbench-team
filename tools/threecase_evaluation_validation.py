"""Fixed three-case host validation. Import is inert; Agent/Validator are unchanged.

All target operations are explicit and serial. An original control is never
rebuilt here. Candidate success is intentionally separate from model success.
"""
from __future__ import annotations
import importlib.util
import json
import subprocess
import sys
import time
import uuid
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from tools import formal_case_validation as v

TOOLCHAIN = ('installed-packages.txt', 'gcc-version.txt', 'dpkg-version.txt', 'kernel-architecture.txt')
REFERENCE_HOST = Path(__file__).resolve().parents[2] / 'tmp/wsl-host-resume-threecase-20261012T071230Z/threecase_host.py'


class ValidationHardStop(ValueError):
    """Host/identity/environment failure; parent must stop the whole evaluation."""


class ClockGateError(ValidationHardStop):
    """Complete actual timing failed; ordinary candidate failure cannot hide it."""


def read(path):
    return json.loads(v.ordinary(path).read_text(encoding='utf-8'))


def save_new(path, value):
    path = v.no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n'); stream.flush()
        import os
        os.fsync(stream.fileno())


@lru_cache(maxsize=1)
def contracts():
    # Reuse the already established pure failure/100ms rules, never its CLI.
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location('fixed_original_validation_contracts', REFERENCE_HOST)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0,str(REFERENCE_HOST.parent))
    try: spec.loader.exec_module(module)
    finally: sys.path.pop(0)
    return module


def clock_check(path, *, resources=False):
    score = contracts().clock_record_score(read(path), resources=resources)
    if not score['passed']:
        raise ClockGateError('complete_100ms_clock_gate_failed:' + str(path))
    return score


def bind_resources(actual, configuration):
    expected = {'NanoCpus': int(Decimal(configuration['cpus']) * 1000000000),
                'CpusetCpus': configuration['cpuset_cpus'] or '', 'Memory': 4294967296, 'PidsLimit': 1024}
    if any(actual.get(key) != value for key, value in expected.items()):
        raise ValidationHardStop('actual_target_resources_drift')


def environment_identity(profile, image, toolchain, configuration):
    return v.tree_digest({'profile': profile, 'image': image, 'toolchain': toolchain,
                          'build_configuration': configuration})


def bind_toolchain(artifacts, expected, architecture):
    artifacts = Path(artifacts)
    actual = {name: v.file_digest(v.ordinary(artifacts / name)) for name in TOOLCHAIN}
    if actual != expected or v.ordinary(artifacts/'target-architecture.txt').read_text().strip() != architecture:
        raise ValidationHardStop('original_dependency_or_target_architecture_drift')
    return actual


def current_environment(workspace, source):
    # Production derives environment from metadata/source; no environment file
    # exists in official prepared inputs. Reuse the same frozen pure function.
    repo_agent=Path(__file__).resolve().parents[1]/'agent'
    sys.path.insert(0,str(repo_agent))
    try:
        from src.environment_profile import profile
    finally:sys.path.pop(0)
    workspace=Path(workspace);metadata=read(workspace/'input/case.json')
    if (workspace/'input/task.json').exists():metadata={**read(workspace/'input/task.json'),**metadata}
    return profile(metadata,source)


def check_original_material(control, row, configuration):
    """Re-read actual retained material, not receipt booleans or copied results."""
    try:
        configuration = v.normalize_configuration(configuration)
        output = Path(control['output']); result = control['result']
        if read(output/'validation.json') != result or v.file_digest(output/'validation.json') != control['result_sha256']:
            raise ValidationHardStop('original_validation_json_mismatch')
        if (control.get('failure_reproduced') is not True or control.get('clock_window_passed') is not True
                or control.get('prior_original_targets_passed') is not True or control.get('signature', {}).get('matched') is not True):
            raise ValidationHardStop('original_failure_contract_incomplete')
        frozen = {'build_configuration': configuration, 'build_configuration_sha256': v.tree_digest(configuration)}
        contracts().ready_result_binding(result, row, frozen)
        if row['metadata']['case_id'] != row['case_id'] or v.build_profile(row['metadata']) != row['build_profile']:
            raise ValidationHardStop('original_metadata_profile_mismatch')
        source = Path(row['prepared']['repo'])/'input'
        current = v.tree_state(source)
        if (v.tree_digest({'input/'+name: value for name, value in current.items()}) != row['candidate_sha256']
                or v.tree_digest(current) != result['source_tree_sha256']):
            raise ValidationHardStop('original_source_identity_changed')
        retained_source = Path(result['source_dir'])
        if v.tree_state(retained_source) != current:
            raise ValidationHardStop('retained_original_source_changed')
        actual_environment=current_environment(row['prepared']['workspace'],source)
        if (actual_environment!=row['environment']
                or v.digest((json.dumps(actual_environment, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode()) != row['environment_sha256']):
            raise ValidationHardStop('original_environment_identity_changed')
        expected_command=v.docker_command(retained_source,output/'artifacts',row['metadata'],result['container'],
                                          result['timeout_seconds'],configuration=configuration)
        if result.get('command')!=expected_command:raise ValidationHardStop('original_actual_build_command_rebound')
        for filename, key in (('target-build.log','build_log_sha256'), ('resources.json','resources_sha256')):
            if v.file_digest(v.ordinary(output/filename)) != control[key]:
                raise ValidationHardStop('original_retained_evidence_changed:' + filename)
        if result.get('build_log_sha256') != control['build_log_sha256'] or result.get('resource_observation_sha256') != control['resources_sha256']:
            raise ValidationHardStop('original_result_evidence_hash_mismatch')
        bind_resources(result['actual_resources'], configuration)
        actual = bind_toolchain(output/'artifacts', result['toolchain'], row['arch'])
        if environment_identity(row['build_profile'], result['image'], actual, configuration) != result['validation_environment_sha256']:
            raise ValidationHardStop('original_validation_environment_hash_mismatch')
        index = next((i for i, selected in enumerate(contracts().SELECTED,1) if selected['case_id'] == row['case_id']), None)
        if index is None or not contracts().classify_initial_failure(index, (output/'target-build.log').read_text(errors='replace'))['matched']:
            raise ValidationHardStop('actual_original_fault_signature_drift')
        clocks = {'target': clock_check(output/'docker-clock.json'), 'resources': clock_check(output/'resources.json',resources=True)}
        return {'passed': True, 'original_result_sha256': control['result_sha256'], 'toolchain': actual,
                'validation_environment_sha256': result['validation_environment_sha256'], 'clocks': clocks}
    except ValidationHardStop:
        raise
    except (ValueError, OSError, KeyError, TypeError, StopIteration) as exc:
        raise ValidationHardStop('untrusted_original_material:' + str(exc)) from exc


def dependencies_script():
    marker = 'printf build > /results/phase\n'
    if v.BUILD_SCRIPT.count(marker) != 1:
        raise ValidationHardStop('ambiguous_dependencies_only_boundary')
    prefix = v.BUILD_SCRIPT.split(marker,1)[0]
    if 'dpkg-buildpackage' in prefix:
        raise ValidationHardStop('target_build_in_dependencies_prefix')
    return prefix + 'exit 0\n'


def current_image(row, expected):
    command = ['docker','image','inspect','--platform',row['build_profile']['platform'],row['build_profile']['image']]
    proc = subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30)
    image = json.loads(proc.stdout)[0] if proc.returncode == 0 else {}
    actual = {key: image.get(key) for key in ('Id','Os','Architecture','RepoDigests')}
    if actual != expected or actual.get('Id') != row['local_image_id']:
        raise ValidationHardStop('current_cached_target_image_drift')
    return {'command':command,'image':actual}


def probe_dependencies(row, control, configuration, output, host_clock, docker_clock):
    """One dependencies-only probe, same command prefix/resources/source mount."""
    check_original_material(control,row,configuration)
    output = v.no_links(output)
    if output.exists(): raise ValidationHardStop('dependency_probe_already_attempted')
    output.mkdir(parents=True,exist_ok=False)
    save_new(output/'attempt.json',{'once':True,'case_id':row['case_id'],'target_full_builds':0,'HTTP':0})
    artifacts = output/'artifacts'; artifacts.mkdir()
    source = Path(row['prepared']['repo'])/'input'; original = v.tree_state(source)
    container = 'bb-production-deps-' + uuid.uuid4().hex
    script = dependencies_script()
    command = v.docker_command(source,artifacts,row['metadata'],container,1800,configuration=configuration)
    command[-1] = script
    save_new(output/'launch.json', {'schema_version':'dependencies-only-launch.1','container':container,'command':command,
        'case_id':row['case_id'],'candidate_sha256':row['candidate_sha256'],'profile':row['build_profile'],
        'build_configuration_sha256':v.tree_digest(configuration),'script_sha256':v.digest(script.encode()),'target_full_builds':0,'HTTP':0})
    cleanup = False; started=time.monotonic(); failure=None; receipt={'passed':False}
    try:
        image = current_image(row,control['result']['image'])
        with host_clock(output/'host-clock.json'), docker_clock(output):
            with (output/'dependencies.log').open('xb') as stream:
                launched = v.run_observed_command(command,stream,1920,container,output/'resources.json')
            inspected = subprocess.run(['docker','inspect',container],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30)
            if inspected.returncode:
                raise ValidationHardStop('dependency_container_state_unavailable')
            state = json.loads(inspected.stdout)[0]
            bind_resources(state['HostConfig'],configuration)
            if state['State']['Status'] != 'exited' or state['State']['ExitCode'] != 0 or launched.returncode != 0:
                raise ValidationHardStop('dependency_probe_environment_failure')
            selected = subprocess.run(['docker','image','inspect','--platform',row['build_profile']['platform'],state['Image']],
                                      stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30)
            selected_image = json.loads(selected.stdout)[0] if selected.returncode == 0 else {}
            if {key:selected_image.get(key) for key in ('Id','Os','Architecture','RepoDigests')} != control['result']['image']:
                raise ValidationHardStop('dependency_container_image_changed')
            toolchain = bind_toolchain(artifacts,control['result']['toolchain'],row['arch'])
            removed = subprocess.run(['docker','rm','-f',container],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
            cleanup = removed.returncode == 0
            if not cleanup: raise ValidationHardStop('dependency_probe_cleanup_unconfirmed')
        clocks = {name: clock_check(output/name,resources=name=='resources.json') for name in
                  ('host-clock.json','docker-clock.json','resources.json')}
        if v.tree_state(source) != original: raise ValidationHardStop('original_changed_during_dependency_probe')
        receipt = {'passed':True,'HTTP':0,'target_full_builds':0,'cleanup_confirmed':cleanup,'toolchain':toolchain,
                   'image':image,'command':command,'original_script_sha256':v.digest(v.BUILD_SCRIPT.encode()),
                   'probe_script_sha256':v.digest(script.encode()),'clocks':clocks,'case_id':row['case_id'],
                   'original_candidate_sha256':row['candidate_sha256'],'actual_resources':state['HostConfig'],
                   'validation_environment_sha256':control['result']['validation_environment_sha256']}
    except (ValueError,OSError,subprocess.SubprocessError,KeyError,TypeError) as exc:
        failure=exc
    finally:
        if not cleanup:
            try:
                removed=subprocess.run(['docker','rm','-f',container],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
                cleanup=removed.returncode==0
            except (OSError,subprocess.SubprocessError): pass
        receipt.update(cleanup_confirmed=cleanup,elapsed_seconds=round(time.monotonic()-started,3),
                       evidence_sha256={str(path):v.file_digest(path) for path in output.rglob('*') if path.is_file()})
        if failure: receipt.update(failure={'type':type(failure).__name__,'reason':str(failure)})
        save_new(output/'result.json',receipt)
    if failure:
        if isinstance(failure,ValidationHardStop):raise failure
        raise ValidationHardStop('dependency_probe_untrusted:'+str(failure)) from failure
    return receipt


def candidate_meter_check(meter, case_id):
    state=meter.summary(); attempts=state['attempts']
    if state.get('development') is True:
        try:
            projection=[item for item in attempts if item['round_id']==state['round_id']]
            keys=[(item['round_id'],item['case_id']) for item in attempts]
            if (state.get('schema_version')!='agent-development-build-meter.1'
                    or state['max_build_calls']!=6 or state['max_concurrency']!=1
                    or state['case_id']!=case_id or state['active_or_uncertain']
                    or state['build_calls']!=len(attempts) or len(attempts)>6
                    or state['round_attempts']!=projection or len(keys)!=len(set(keys))
                    or any(item['kind']!='candidate' or item.get('cleanup_confirmed') is not True
                           or item['status'] in ('reserved','running')
                           or json.loads(item['identity'])['case_id']!=item['case_id'] for item in attempts)
                    or any(item['case_id']==case_id for item in projection)):
                raise ValueError('development_candidate_meter_invalid')
        except (KeyError,TypeError,ValueError) as exc:
            raise ValidationHardStop('development_candidate_meter_cap_binding_or_cleanup_invalid') from exc
        return state
    if state['max_build_calls']!=6 or state['active_or_uncertain'] or len(attempts)<3:
        raise ValidationHardStop('candidate_meter_cap_or_running_slot_invalid')
    if any(item['kind']!='baseline' or item.get('cleanup_confirmed') is not True or item['status']!='build_failed' for item in attempts[:3]):
        raise ValidationHardStop('original_three_build_prefix_incomplete')
    if [json.loads(item['identity'])['case_id'] for item in attempts[:3]] != [item['case_id'] for item in contracts().SELECTED]:
        raise ValidationHardStop('original_three_build_case_order_changed')
    if any(item['kind']!='candidate' or item.get('cleanup_confirmed') is not True for item in attempts[3:]):
        raise ValidationHardStop('candidate_meter_unclosed_or_wrong_kind')
    candidates=[json.loads(item['identity'])['case_id'] for item in attempts[3:]]
    if case_id in candidates or len(candidates)!=len(set(candidates)):
        raise ValidationHardStop('candidate_case_already_counted')
    return state


def validate_candidate(original_workspace, modified_workspace, row, control, configuration, output, meter, host_clock, docker_clock):
    """Audit/replay one net candidate; candidate status never erases model errors."""
    check_original_material(control,row,configuration)
    output=v.no_links(output)
    if output.exists(): raise ValidationHardStop('candidate_validation_already_attempted')
    output.mkdir(parents=True,exist_ok=False)
    save_new(output/'attempt.json',{'once':True,'case_id':row['case_id'],'candidate_build_cap':1})
    original=Path(original_workspace)/'work/repo'; modified=Path(modified_workspace)/'work/repo'
    original_state=v.tree_state(original)
    original_source_state=v.tree_state(original/'input')
    if v.tree_digest({'input/'+name:info for name,info in original_source_state.items()})!=row['candidate_sha256']:
        raise ValidationHardStop('candidate_original_workspace_identity_changed')
    before_meter=candidate_meter_check(meter,row['case_id'])
    modified_state=v.tree_state(modified)
    changed=sorted(name for name in original_state.keys()|modified_state.keys() if original_state.get(name)!=modified_state.get(name))
    result={'schema_version':'fixed-case-candidate-verdict.1','case_id':row['case_id'],'outcome':'no_candidate',
            'candidate_verified':False,'modified_paths':changed,'target':{'status':'not_run'},'no_retry':True,
            'original_result_sha256':control['result_sha256'],'full_builds_before':before_meter['build_calls']}
    if not changed:
        save_new(output/'result.json',result);return result
    stage='patch_audit'
    try:
        replay=v.clean_replay(original,modified,output/'replay-audit'); result['replay']=replay
        if replay['modified_paths']!=changed: raise ValidationHardStop('net_diff_changed_during_replay')
        stage='source_roundtrip'
        packaged=v.source_roundtrip(modified_workspace,output/'source-audit',changed); result['source_roundtrip']=packaged
        if packaged.get('status')!='repacked': raise ValueError('source_roundtrip_not_repacked')
        stage='target'
        current_image(row,control['result']['image'])
        replay_source=Path(replay['replay'])/'input'
        # The replay contract covers the whole repository (including retained
        # orig archives). Target validation identifies only editable input/.
        target_candidate_sha256=v.tree_digest({'input/'+name:info for name,info in v.tree_state(replay_source).items()})
        result['target_candidate_sha256']=target_candidate_sha256
        with host_clock(output/'host-clock.json'), docker_clock(output/'target'):
            target=v.validate_target(replay_source,row['metadata'],output/'target',meter,
                target_candidate_sha256,row['environment_sha256'],kind='candidate',timeout=1800,
                environment=row['environment'],configuration=configuration,resource_observation=True)
        result['target']=target
        if read(output/'target/validation.json')!=target: raise ValidationHardStop('candidate_target_receipt_changed')
        if (target.get('case_id')!=row['case_id'] or target.get('candidate_sha256')!=target_candidate_sha256
                or target.get('environment_sha256')!=row['environment_sha256']
                or target.get('source_dir')!=str(replay_source)
                or target.get('source_tree_sha256')!=v.tree_digest(v.tree_state(replay_source))
                or target.get('profile')!=row['build_profile'] or target.get('build_configuration')!=configuration
                or target.get('build_configuration_sha256')!=v.tree_digest(configuration)
                or target.get('command')!=v.docker_command(replay_source,output/'target/artifacts',row['metadata'],
                    target.get('container'),1800,configuration=configuration)):
            raise ValidationHardStop('candidate_actual_target_identity_rebound')
        clocks={name:clock_check(path,resources=name=='resources') for name,path in
                (('host',output/'host-clock.json'),('docker',output/'target/docker-clock.json'),('resources',output/'target/resources.json'))}
        result['clocks']=clocks
        if target.get('cleanup_confirmed') is not True or target.get('status') in ('environment_error','cancelled'):
            raise ValidationHardStop('candidate_target_environment_or_cleanup_failure')
        if target.get('image') != control['result']['image'] or target.get('validation_environment_sha256') != control['result']['validation_environment_sha256']:
            raise ValidationHardStop('candidate_target_environment_differs_from_original')
        bind_resources(target['actual_resources'],configuration)
        bind_toolchain(output/'target/artifacts',control['result']['toolchain'],row['arch'])
        feedback=v.to_build_feedback(target,output/'target'); result['artifact_feedback']=feedback
        verified=target.get('status')=='success' and target.get('verification_status')=='verified' and feedback['status']=='succeeded'
        result.update(candidate_verified=verified,outcome='candidate_verified' if verified else 'candidate_build_failed')
    except ValidationHardStop as exc:
        result.update(outcome='hard_stop',failure={'stage':stage,'type':type(exc).__name__,'reason':str(exc)})
        save_new(output/'result.json',result);raise
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        if stage=='target':
            result.update(outcome='hard_stop',failure={'stage':stage,'type':type(exc).__name__,'reason':str(exc)})
            save_new(output/'result.json',result)
            raise ValidationHardStop('candidate_target_host_failure:'+str(exc)) from exc
        result.update(outcome='invalid_patch' if stage=='patch_audit' else 'invalid_source_package',
                      failure={'stage':stage,'type':type(exc).__name__,'reason':str(exc)})
    after_meter=meter.summary()
    consumed=after_meter['build_calls']-before_meter['build_calls']
    if consumed not in (0,1) or after_meter['active_or_uncertain']:
        raise ValidationHardStop('candidate_build_accounting_or_cleanup_untrusted')
    if v.tree_state(original)!=original_state:
        raise ValidationHardStop('original_changed_during_candidate_validation')
    result.update(target_full_builds=consumed,full_builds_after=after_meter['build_calls'])
    save_new(output/'result.json',result);return result
