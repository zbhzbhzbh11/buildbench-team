"""Local post-delivery acceptance, with separate build and quality evidence.

run_case starts at most one Agent episode; validate_case starts at most one
independent build. An external worker chooses ready Cases without a global
round barrier. Neither function uploads anything or claims official results.
"""
import argparse
import json
import pathlib
import re
import shutil
import time
from urllib.parse import parse_qs

from . import platform_rounds as platform
from .source import save, sha, inventory, clean_replay

SOURCE = 'local_development'
BRIDGE = 'tools.evident_eval.practical_bridge:from_run'
VM_BRIDGE = 'tools.evident_eval.vm_bridge:from_run'
VM_VALIDATOR = 'new-vm-independent-v1'
writer, read, once, digest = platform.writer, platform.read, platform.once, platform.digest


def state(run, config):
    path = pathlib.Path(run)/'local-rounds.json'
    book = read(path) if path.exists() else {'schema':'evident-local-rounds-v1',
        'feedback_source':SOURCE, 'package_sha256':config['package_sha256'],
        'cases':{cid:[] for cid in config['case_ids']}}
    if (book.get('schema') != 'evident-local-rounds-v1' or book.get('feedback_source') != SOURCE
            or book.get('package_sha256') != config['package_sha256']
            or set(book.get('cases', {})) != set(config['case_ids'])):
        raise ValueError('local_round_state_identity_changed')
    return book


def frozen(run):
    from . import runner
    run = pathlib.Path(run); config = read(run/'run-config.json')
    if config != read(run/'freeze.json'): raise ValueError('local_round_freeze_changed')
    cases = runner.evaluation_cases(config, run)
    commit = runner.git('rev-parse','HEAD')
    runner.require_freeze(config, runner.package_path(run), list(cases), commit, config)
    control = config.get('controlled_runtime', {})
    factory = control.get('feedback_factory')
    vm = 'vm_runner' in config
    if (config.get('validation_source') != SOURCE or config.get('external_max_rounds') != 3
            or config['max_build_attempts'] != 0 or control.get('delivery_policy') != 'after_delivery'
            or control.get('agent_total_seconds') != 1200
            or any(control.get(key) for key in ('provider_factory','exporter'))
            or factory not in (None,BRIDGE,VM_BRIDGE)
            or (vm and factory != VM_BRIDGE) or (factory == VM_BRIDGE and not vm)
            or (config.get('practical_validator') and factory != BRIDGE)):
        raise ValueError('local_round_contract_changed')
    if vm:
        from .vm_bridge import validate_config
        validate_config(config)
    if sha(config['source_archive']) != config['source_archive_sha256']:
        raise ValueError('original_source_archive_changed')
    if digest(config.get('build_profiles', {})) != config.get('build_profiles_sha256'):
        raise ValueError('local_build_profile_changed')
    return config, cases


def next_round(rows):
    if not rows: return 1
    row = rows[-1]; feedback = row.get('validation', {})
    if row['round'] >= 3 or row['status'] not in ('delivered','quality_failed'): return None
    if 'build_diagnosis' in row:
        diagnostic=row['build_diagnosis']
        if (diagnostic.get('schema')!='buildbench-build-diagnosis-v1'
                or diagnostic.get('category')!='source_failure' or diagnostic.get('trusted_feedback') is not True):
            return None
        return row['round']+1
    source_failure = feedback.get('status') == 'build_failed' and feedback.get('actionable') is True
    quality_failure = (feedback.get('status') == 'success'
                       and quality_status(row) == 'rejected')
    return row['round']+1 if source_failure or quality_failure else None


def quality_status(row):
    qualities = [row.get('quality', {}), row.get('validation', {}).get('validator_quality', {}),
                 row.get('quality_review', {})]
    statuses = {q.get('status') for q in qualities}
    if row.get('quality_review_required') and not row.get('quality_review'):
        statuses.add('review_required')
    return 'rejected' if 'rejected' in statuses else 'review_required' if 'review_required' in statuses else 'clean'


def finalize_row(workspace, row, prior):
    from .controlled_runtime import verified_delivery
    from .quality import review_candidate
    ws = pathlib.Path(workspace); result = read(ws/'output/case-result.json')
    if digest(inventory(ws/'original-source')) != row['original_hash']:
        raise ValueError('cumulative_quality_original_changed')
    row.update(result=result, agent_seconds=result.get('agent_wall_seconds'),
               cost_cny=result.get('cost_cny'), reserved_cny=result.get('reserved_cny'))
    if (result['model_status'] != 'completed' or result.get('stop_reason') != 'model_finish'
            or result.get('agent_delivery', {}).get('status') != 'verified'
            or result.get('agent_process', {}).get('watchdog_timeout')
            or result.get('agent_process', {}).get('cleanup_error')):
        row['status'] = 'delivery_failed'; return row
    row['delivery'] = verified_delivery(ws, result['agent_delivery'])
    row['replay'] = clean_replay(ws, ws/'output/cumulative-clean-replay')
    row['quality'] = review_candidate(ws/'original-source', ws/'work/repo')
    row['quality_history'] = [{'round':old['round'], 'quality':old['quality']} for old in prior]
    if prior and (prior[-1].get('quality_review', {}).get('status') == 'rejected' or
                  (prior[-1].get('quality_review_required') and prior[-1].get('quality_review', {}).get('status') != 'clean')):
        row['quality_review_required'] = True
        row['required_quality_review'] = (prior[-1].get('required_quality_review') or
            {'review':prior[-1]['quality_review'], 'evidence':prior[-1]['quality_review_evidence']})
    evidence = {'schema':'evident-local-quality-v1', 'feedback_source':SOURCE,
        'case_id':row['case_id'], 'round':row['round'], 'original_hash':row['original_hash'],
        'dsc_sha256':row['delivery']['dsc_sha256'],
        'candidate_hash':row['delivery']['roundtrip_inventory_sha256'], 'review':row['quality']}
    path = ws/'output/local-quality.json'; once(path, evidence)
    row['quality_evidence'] = {'path':str(path), 'sha256':sha(path)}
    row['status'] = 'delivered'
    if any(old.get('delivery', {}).get('roundtrip_inventory_sha256') == evidence['candidate_hash'] for old in prior):
        row.update(status='duplicate', reason='unchanged_candidate_no_new_build_or_round')
    return row


def validate_feedback(row, value, config=None):
    if (row.get('imported_agent_from') is not None and
            (config or {}).get('vm_resume',{}).get('manifest_schema')=='buildbench-catalog-resume-manifest-v1'):
        from .vm_catalog_resume import validate_feedback as validate_inherited
        return validate_inherited(row,value,config)
    from .controlled_runtime import verified_delivery
    from .quality import review_candidate
    ws = pathlib.Path(row['workspace']); archived=bool(row.get('posix_archive'))
    if archived:
        from .vm_posix_rounds import verified_delivery as archived_delivery
        delivery=archived_delivery(row,config or {})
    else:delivery = verified_delivery(ws, row['delivery'])
    if (value.get('schema') != 'evident-local-feedback-v1' or value.get('feedback_source') != SOURCE
            or value.get('official_environment') is not False or value.get('validation_scope') != 'controlled_local'
            or any(key in value for key in ('task_id','source_url','upload_id'))
            or value.get('case_id') != row['case_id'] or value.get('round') != row['round']
            or value.get('dsc_sha256') != delivery['dsc_sha256']
            or value.get('candidate_hash') != delivery['roundtrip_inventory_sha256']):
        raise ValueError('local_candidate_binding_mismatch')
    if value.get('status') not in ('success','build_failed','environment_error','timeout'):
        raise ValueError('invalid_local_build_status')
    if value.get('actionable') and (value['status'] != 'build_failed' or value.get('phase') != 'build'):
        raise ValueError('only_completed_source_failure_may_be_actionable')
    if value.get('validator') == 'archived-native-original-negative-v1':
        if not isinstance(config, dict) or 'vm_runner' not in config or not config.get('archived_core_negative'):
            raise ValueError('archived_original_negative_requires_new_frozen_binding')
        from .vm_archive import validate_feedback as validate_archived_feedback
        validate_archived_feedback(row, value, config)
        return value
    log = pathlib.Path(value.get('log_path', ''))
    if (log.is_symlink() or not log.is_file() or not log.stat().st_size
            or sha(log) != value.get('log_sha256') or value.get('log_complete') is not True):
        raise ValueError('complete_bound_local_log_required')
    platform.evidence_files([value['build_evidence']])
    proof = pathlib.Path(value['build_evidence']['path']); raw_build = read(proof)
    final = ws/'independent-final-workspace'
    bridge = value.get('validator') == 'practical-v29-final-source-bridge'
    expected_proof = final/'output/practical-bridge-feedback.json' if bridge else log.parent/'feedback.json'
    allowed_log = ws/'output' if bridge else final/'output'
    if (proof.resolve() != expected_proof.resolve() or not proof.resolve().is_relative_to(final.resolve()/'output')
            or not log.resolve().is_relative_to(allowed_log.resolve())
            or raw_build.get('candidate_hash') != value['candidate_hash'] or raw_build.get('status') != value['status']
            or raw_build.get('validator') != value.get('validator')
            or pathlib.Path(raw_build.get('log_path','')).resolve() != log.resolve()
            or raw_build.get('artifacts', []) != value.get('artifacts', [])):
        raise ValueError('local_builder_receipt_binding_mismatch')
    if bridge:
        original = value.get('raw_feedback_evidence', {})
        path = pathlib.Path(original.get('path',''))
        if (path.resolve() != pathlib.Path(raw_build.get('raw_feedback_path','')).resolve()
                or not path.resolve().is_relative_to((ws/'output').resolve())):
            raise ValueError('bridge_original_feedback_binding_mismatch')
        platform.evidence_files([original]); original_value = read(path)
        if (original_value.get('candidate_hash') != raw_build.get('agent_candidate_hash')
                or original_value.get('status') != raw_build.get('acceptance_status')
                or original_value.get('submitted_dsc_sha256') != value['dsc_sha256']
                or original_value.get('log_path') != raw_build.get('log_path')
                or original_value.get('artifacts',[]) != raw_build.get('artifacts',[])):
            raise ValueError('bridge_original_feedback_binding_mismatch')
        evidence = raw_build.get('verified_evidence_files')
        if not evidence: raise ValueError('bridge_original_evidence_required')
        for item in evidence:
            evidence_path = pathlib.Path(item['path'])
            if not evidence_path.resolve().is_relative_to(ws.resolve()):
                raise ValueError('bridge_original_evidence_outside_case')
            platform.evidence_files([item])
            if evidence_path.stat().st_size != item['bytes']:
                raise ValueError('bridge_original_evidence_changed')
    else:
        launch_ref = value.get('launch_evidence', {})
        launch = proof.parent/'launch.json'
        if pathlib.Path(launch_ref.get('path','')).resolve() != launch.resolve():
            raise ValueError('local_builder_launch_binding_mismatch')
        platform.evidence_files([launch_ref]); launch_value = read(launch)
        if launch_value.get('candidate_hash') != value['candidate_hash'] or launch_value.get('official_environment') is not False:
            raise ValueError('local_builder_launch_identity_mismatch')
    platform.evidence_files([value['quality_evidence']])
    quality = read(value['quality_evidence']['path'])
    if ((not archived and digest(inventory(ws/'original-source')) != row['original_hash'])
            or quality.get('schema') != 'evident-local-quality-v1' or quality.get('feedback_source') != SOURCE
            or quality != read(ws/'output/local-quality.json')
            or quality.get('case_id') != row['case_id'] or quality.get('round') != row['round']
            or quality.get('dsc_sha256') != delivery['dsc_sha256']
            or quality.get('candidate_hash') != delivery['roundtrip_inventory_sha256']
            or quality.get('original_hash') != row['original_hash']
            or value.get('quality') != row['quality'] or quality.get('review') != row['quality']
            or (not archived and row['quality'] != review_candidate(ws/'original-source', ws/'work/repo'))):
        raise ValueError('local_quality_binding_mismatch')
    if value['status'] == 'success':
        if not value.get('artifacts'): raise ValueError('local_success_requires_artifacts')
        directory = pathlib.Path(value['artifact_dir'])
        if not directory.resolve().is_relative_to(ws.resolve()): raise ValueError('local_artifacts_outside_case')
        for artifact in value['artifacts']:
            name = artifact['name']; path = directory/name
            if (pathlib.PurePath(name).name != name or path.is_symlink() or not path.is_file()
                    or path.stat().st_size != artifact['bytes'] or sha(path) != artifact['sha256']):
                raise ValueError('local_artifact_evidence_changed')
    if 'validator_quality' in value:
        platform.evidence_files([value['validator_quality_evidence']])
        raw = read(value['validator_quality_evidence']['path'])
        if (raw.get('quality') != value['validator_quality'] or raw.get('candidate_hash') != value['candidate_hash']
                or raw.get('submitted_dsc_sha256') != value['dsc_sha256'] or raw.get('status') != value['status']
                or raw.get('quality') != raw_build.get('quality')):
            raise ValueError('independent_validator_quality_binding_mismatch')
    if row.get('quality_review'):
        platform.evidence_files([row['quality_review_evidence']])
        if read(row['quality_review_evidence']['path']) != row['quality_review']:
            raise ValueError('independent_quality_review_changed')
        _review_files(pathlib.Path(row['workspace']).resolve(), row['quality_review'])
    if value.get('validator') == VM_VALIDATOR:
        if value.get('agent_exit_evidence') != _agent_exit_evidence(ws):
            raise ValueError('vm_agent_exit_receipt_binding_mismatch')
        from .vm_bridge import validate_feedback as validate_vm_feedback
        validate_vm_feedback(value, row, config)


def _agent_exit_evidence(workspace):
    path = pathlib.Path(workspace)/'agent-process-receipt.json'
    if path.is_symlink() or not path.is_file():
        raise ValueError('agent_exit_receipt_required')
    value = read(path)
    if value.get('exit_code') != 0 or value.get('watchdog_timeout') or value.get('cleanup_error'):
        raise ValueError('successful_agent_exit_required')
    return {'path':str(path), 'sha256':sha(path)}


def _review_files(ws, value):
    reproduction = value['reproduction']
    for item in [*value['evidence'], {'path':reproduction.get('log_path',''), 'sha256':reproduction.get('log_sha256')}]:
        path = pathlib.Path(item['path']).absolute()
        if not path.resolve().is_relative_to(ws): raise ValueError('quality_evidence_outside_case_workspace')
        if any(p.is_symlink() for p in [path, *path.parents] if p != ws and p.is_relative_to(ws)):
            raise ValueError('quality_evidence_symlink')
        if not path.is_file() or not path.stat().st_size or sha(path) != item['sha256']:
            raise ValueError('quality_evidence_changed')


def record_feedback(run, value):
    run = pathlib.Path(run)
    with writer(run):
        config, _ = frozen(run); book = state(run, config)
        if 'vm_runner' in config and value.get('validator') != VM_VALIDATOR:
            raise ValueError('vm_builder_validator_required')
        row = next(r for r in book['cases'][value['case_id']] if r['round'] == value['round'])
        validate_feedback(row, value, config)
        old = row.get('validation')
        if old is not None and old != value: raise ValueError('terminal_local_feedback_is_immutable')
        if row['status'] not in ('delivered','succeeded','quality_failed','quality_pending'):
            raise ValueError('local_feedback_requires_delivered_candidate')
        once(run/'local-feedback'/row['case_id']/('round-%d.json'%row['round']), value)
        row['validation'] = value
        if value['status'] == 'success':
            quality = quality_status(row)
            row['status'] = ('quality_failed' if quality == 'rejected' else
                             'succeeded' if value.get('validator') == VM_VALIDATOR
                             and row['quality']['net_modified'] else
                             'succeeded' if quality == 'clean' and row['quality']['valid_repair']
                             and value.get('valid_repair', True) is True else 'quality_pending')
        save(run/'local-rounds.json', book)
        return row


def record_quality(run, value):
    """Record an independent reproduction; never execute reviewer commands.

    Evidence must already exist inside the Case workspace. This verifies its
    identity and declared conclusion, not the truth of an unexecuted claim.
    """
    run = pathlib.Path(run)
    with writer(run):
        config, _ = frozen(run); book = state(run, config)
        rows = book['cases'][value['case_id']]
        row = next(r for r in rows if r['round'] == value['round'])
        if row is not rows[-1] or row.get('validation', {}).get('status') != 'success':
            raise ValueError('quality_review_requires_current_terminal_build_success')
        if 'vm_runner' in config and row['validation'].get('validator') != VM_VALIDATOR:
            raise ValueError('vm_builder_validator_required')
        validate_feedback(row, row['validation'], config)
        old=row.get('quality_review')
        if old and old.get('status')=='rejected' and old!=value:
            raise ValueError('same_candidate_rejected_quality_is_immutable')
        if (value.get('schema') != 'evident-local-quality-review-v1' or value.get('feedback_source') != SOURCE
                or value.get('dsc_sha256') != row['delivery']['dsc_sha256']
                or value.get('candidate_hash') != row['delivery']['roundtrip_inventory_sha256']
                or not isinstance(value.get('reviewer'), str) or not value['reviewer'].strip()
                or not isinstance(value.get('conclusion'), str) or not value['conclusion'].strip()
                or value.get('status') not in ('rejected','review_required','clean') or not value.get('evidence')):
            raise ValueError('independent_quality_review_binding_required')
        reproduction = value.get('reproduction', {})
        required=row.get('required_quality_review')
        if required and (value.get('resolves_review_sha256')!=required['evidence']['sha256'] or
                         reproduction.get('command')!=required['review']['reproduction']['command']):
            raise ValueError('known_quality_finding_resolution_required')
        if old and old!=value and (value.get('supersedes_review_sha256')!=row['quality_review_evidence']['sha256'] or
                                  reproduction.get('command')!=old['reproduction']['command']):
            raise ValueError('quality_review_scope_must_be_preserved')
        command = reproduction.get('command')
        command_ok = (isinstance(command, str) and bool(command.strip())) or (
            isinstance(command, list) and bool(command) and all(isinstance(x, str) and x.strip() for x in command))
        expected = {'rejected':'failed', 'clean':'passed'}.get(value['status'])
        if (not command_ok or reproduction.get('log_complete') is not True
                or reproduction.get('result') not in ('failed','passed','unknown')
                or (expected is not None and reproduction['result'] != expected)):
            raise ValueError('explicit_complete_quality_reproduction_required')
        _review_files(pathlib.Path(row['workspace']).resolve(), value)
        path = run/'local-quality-reviews'/row['case_id']/('round-%d'%row['round'])/(digest(value)+'.json')
        once(path, value)
        if old and old!=value:
            row.setdefault('quality_review_history',[]).append({'review':old,'evidence':row['quality_review_evidence']})
        row.update(quality_review=value, quality_review_evidence={'path':str(path),'sha256':sha(path)})
        quality = quality_status(row)
        row['status'] = ('quality_failed' if quality == 'rejected' else
                         'succeeded' if row['validation'].get('validator') == VM_VALIDATOR
                         and row['quality']['net_modified'] else
                         'succeeded' if quality == 'clean' and row['quality']['valid_repair']
                         and row['validation'].get('valid_repair', True) is True else 'quality_pending')
        save(run/'local-rounds.json', book)
        return row


def prepare_quality_feedback(workspace, external, prior):
    """Keep quality reproduction separate from the unchanged complete build log."""
    if not prior or not prior[-1].get('quality_review'): return
    ws = pathlib.Path(workspace); review = prior[-1]['quality_review']
    log = ws/'input/independent-quality.log'; shutil.copyfile(review['reproduction']['log_path'], log)
    lines = log.read_text(encoding='utf-8', errors='replace').splitlines()
    payload = {'schema':'evident-independent-quality-input-v1', 'feedback_source':SOURCE,
        'case_id':external['case_id'], 'round':external['number'], 'prior_round':prior[-1]['round'],
        'candidate_hash':external['round_start_hash'], 'dsc_sha256':prior[-1]['delivery']['dsc_sha256'],
        'review':review, 'log_path':'input/independent-quality.log', 'log_sha256':sha(log),
        'log_complete':True, 'log_excerpt':'\n'.join(f'{i+1}: {line}' for i,line in enumerate(lines) if i < 60 or i >= len(lines)-120),
        'log_total_lines':len(lines), 'excerpt_only':len(lines)>180}
    path = ws/'input/independent-quality-feedback.json'; save(path, payload)
    external['quality_feedback_ref'] = {'path':'input/independent-quality-feedback.json', 'sha256':sha(path)}
    case = read(ws/'input/case.json'); case['external_round'] = external; save(ws/'input/case.json', case)


def run_case(run, native, case_id):
    from . import runner
    from .controlled_runtime import run_episode
    run, native = pathlib.Path(run), pathlib.Path(native)
    with writer(run):
        config, cases = frozen(run)
        if case_id not in cases: raise ValueError('case_not_in_frozen_evaluation')
        if (run/'final-selection.json').exists(): raise ValueError('final_selection_already_frozen')
        book = state(run, config); rows = book['cases'][case_id]
        if (run/'STOP').exists(): return None
        if rows and rows[-1]['status'] == 'running':
            row = rows[-1]; ws = pathlib.Path(row['workspace'])
            if not ((ws/'output/case-result.json').is_file() and (ws/'agent-process-receipt.json').is_file()):
                raise ValueError('interrupted_episode_requires_audit_no_model_replay')
            finalize_row(ws, row, rows[:-1]); save(run/'local-rounds.json', book); return row
        number = next_round(rows)
        if number is None: return None
        if 'vm_runner' in config:
            from .vm_authority import paid_gate
            paid_gate(config)
        platform.require_price_window(config, 1200)
        ws = native/case_id/('round-%d'%number)
        row = {'case_id':case_id, 'round':number, 'workspace':str(ws), 'status':'running'}
        prior = list(rows); rows.append(row); save(run/'local-rounds.json', book)
    # The claim survives failure; no second model process is started on retry.
    agent = runner.snapshot(run, native)
    external = platform.prepare_round(config['source_archive'], cases[case_id], ws,
        prior[-1]['workspace'] if prior else None, prior, feedback_source=SOURCE,
        feedback_validator=lambda row,value:validate_feedback(row,value,config), round_selector=next_round)
    prepare_quality_feedback(ws, external, prior)
    row.update(original_hash=external['original_hash'], round_start_hash=external['round_start_hash'])
    with writer(run):
        book = state(run, config); book['cases'][case_id][-1] = row; save(run/'local-rounds.json', book)
    run_episode(ws, agent, cases[case_id], run, config)
    finalize_row(ws, row, prior)
    with writer(run):
        book = state(run, config); book['cases'][case_id][-1] = row; save(run/'local-rounds.json', book)
    return row


def copy_final_source(workspace, delivery):
    from .vm_mirror import copy_posix_inventory
    ws=pathlib.Path(workspace); final=ws/'independent-final-workspace'
    (final/'work').mkdir(parents=True)
    roundtrip=pathlib.Path(delivery['dsc']).parent/'roundtrip'
    for target in (final/'work/repo',final/'original-source'):
        shutil.copytree(roundtrip,target,symlinks=True)
        copy_posix_inventory(roundtrip,target)
    return final


def validate_case(run, case_id, round_number=None, *, recover=False):
    from .controlled_runtime import _builder, verified_delivery
    from .validator import candidate_digest
    run = pathlib.Path(run); recovering = False
    with writer(run):
        config, cases = frozen(run); book = state(run, config); rows = book['cases'][case_id]
        row = next((r for r in rows if r['round'] == round_number), None) if round_number else (rows[-1] if rows else None)
        if not row or row['status'] != 'delivered': return row
        if row.get('validation'): return row
        ws = pathlib.Path(row['workspace']); archived=bool(row.get('posix_archive'))
        if archived:
            from .vm_posix_rounds import verified_delivery as archived_delivery
            delivery=archived_delivery(row,config)
        else:delivery = verified_delivery(ws, row['delivery'])
        if not (ws/'agent-process-receipt.json').is_file(): raise ValueError('agent_exit_receipt_required')
        exit_evidence = _agent_exit_evidence(ws) if 'vm_runner' in config else None
        intent = ws/'output/local-build-intent.json'; receipt = ws/'output/local-build-feedback.json'
        expected_intent = {'feedback_source':SOURCE, 'case_id':case_id, 'round':row['round'],
            'dsc_sha256':delivery['dsc_sha256'], 'candidate_hash':delivery['roundtrip_inventory_sha256'],
            **({'agent_exit_evidence':exit_evidence} if exit_evidence else {})}
        if intent.exists():
            if 'vm_runner' in config and read(intent) != expected_intent:
                raise ValueError('vm_build_intent_changed')
            if receipt.exists(): value = read(receipt)
            elif recover and 'vm_runner' in config:
                value = None; recovering = True
            else: raise ValueError('interrupted_local_build_requires_audit_no_replay')
        else:
            value = None
            once(intent, expected_intent)
    if value is None:
        final = ws/'independent-final-workspace'
        started = time.monotonic()
        if recovering:
            from .vm_bridge import recover_from_run
            feedback = recover_from_run(final, cases[case_id], run, config)
        else:
            if archived:
                from .vm_posix_rounds import prepare_final
                final=prepare_final(row,config)
            else:
                final=copy_final_source(ws,delivery)
                shutil.copytree(ws/'input', final/'input', symlinks=True); (final/'output').mkdir()
                save(final/'input/delivered-source.json', delivery)
            acceptance_run = final/'acceptance-run'; acceptance_run.mkdir()
            feedback = _builder(final, cases[case_id], acceptance_run, config)(
                delivery['roundtrip_inventory_sha256'] if archived else candidate_digest(final/'work/repo'))
        if 'vm_runner' in config and feedback.get('validator') != VM_VALIDATOR:
            raise ValueError('vm_builder_validator_required')
        if feedback.get('candidate_hash') != delivery['roundtrip_inventory_sha256']:
            raise ValueError('local_builder_returned_stale_candidate')
        log = pathlib.Path(feedback['log_path']); phase_path = log.parent/'phase'
        phase = phase_path.read_text().strip() if phase_path.is_file() else 'unknown'
        if feedback.get('validator') == VM_VALIDATOR:
            phase = feedback.get('phase', 'unknown')
        if (feedback.get('validator') == 'practical-v29-final-source-bridge'
                and feedback.get('failure_stage') == 'build_failed'
                and feedback.get('package_build_status') == 'build_failed'):
            phase = 'build'
        artifact_dir = log.parent
        if feedback.get('validator') == VM_VALIDATOR:
            artifact_dir = pathlib.Path(feedback.get('artifact_dir', log.parent/'artifacts'))
        if feedback.get('artifacts') and feedback.get('verified_evidence_files'):
            names = {artifact['name'] for artifact in feedback['artifacts']}
            parents = {pathlib.Path(item['path']).parent for item in feedback['verified_evidence_files']
                       if pathlib.Path(item['path']).name in names}
            if len(parents) != 1: raise ValueError('ambiguous_local_artifact_evidence')
            artifact_dir = parents.pop()
        value = {**feedback, 'schema':'evident-local-feedback-v1', 'feedback_source':SOURCE,
            'case_id':case_id, 'round':row['round'], 'dsc_sha256':delivery['dsc_sha256'],
            'official_environment':False, 'validation_scope':'controlled_local', 'phase':phase,
            'actionable':feedback['status']=='build_failed' and phase=='build',
            'log_sha256':sha(log),
            'log_complete':feedback.get('log_complete') if feedback.get('validator') == VM_VALIDATOR else True,
            'artifact_dir':str(artifact_dir),
            'quality':row['quality'], 'quality_evidence':row['quality_evidence'],
            'independent_acceptance_after_agent_exit':True,
            'independent_final_acceptance_seconds':time.monotonic()-started}
        if feedback.get('validator') == VM_VALIDATOR:
            value['agent_exit_evidence'] = exit_evidence or _agent_exit_evidence(ws)
        build_proof = (final/'output/practical-bridge-feedback.json' if
                       feedback.get('validator') == 'practical-v29-final-source-bridge' else log.parent/'feedback.json')
        value['build_evidence'] = {'path':str(build_proof), 'sha256':sha(build_proof)}
        if feedback.get('validator') == 'practical-v29-final-source-bridge':
            path = pathlib.Path(feedback['raw_feedback_path'])
            value['raw_feedback_evidence'] = {'path':str(path),'sha256':sha(path)}
        else:
            path = log.parent/'launch.json'; value['launch_evidence'] = {'path':str(path),'sha256':sha(path)}
        if 'quality' in feedback:
            value.update(validator_quality=feedback['quality'],
                         validator_quality_evidence=value['build_evidence'])
        validate_feedback(row, value, config); once(receipt, value)
    return record_feedback(run, value)


def run_cases(run, native, ids):
    return [run_case(run, native, case_id) for case_id in ids]


def _final_selection(run, config, book):
    """Freeze legal source selection without claiming or starting an upload."""
    from .vm_posix_rounds import enabled as posix_enabled
    if (any(row.get('posix_archive') for rows in book['cases'].values() for row in rows)
            or any(posix_enabled(config,cid) for cid in book['cases'])):
        raise ValueError('POSIX_archive_final_selection_not_supported')
    from .controlled_runtime import verified_delivery
    from .quality import review_candidate
    path = run/'final-selection.json'
    if path.exists() and read(path).get('local_state_sha256') != digest(book):
        raise ValueError('final_selection_state_changed')
    candidates = {}
    for cid, rows in book['cases'].items():
        if any(row.get('status') == 'running' for row in rows):
            raise ValueError('final_selection_requires_no_running_episode')
        legal = []
        for row in sorted(rows, key=lambda value:value['round']):
            if (type(row.get('round')) is not int or not 1 <= row['round'] <= 3
                    or row.get('status') not in ('delivered','succeeded','quality_pending')
                    or not row.get('delivery')):
                continue
            if row.get('posix_archive'):raise ValueError('POSIX_archive_final_selection_not_supported')
            ws = pathlib.Path(row['workspace']); _agent_exit_evidence(ws)
            delivery = verified_delivery(ws, row['delivery'])
            if digest(inventory(ws/'original-source')) != row['original_hash']:
                raise ValueError('final_selection_original_changed')
            quality = review_candidate(ws/'original-source', ws/'work/repo')
            if quality != row['quality']: raise ValueError('final_selection_quality_changed')
            if not quality.get('net_modified') or quality_status(row) == 'rejected': continue
            result = row.get('result', {})
            if result.get('model_status') != 'completed' or result.get('stop_reason') != 'model_finish': continue
            if row.get('validation'):
                if 'vm_runner' in config and row['validation'].get('validator') != VM_VALIDATOR:
                    raise ValueError('vm_builder_validator_required')
                validate_feedback(row, row['validation'], config)
            legal.append((row, delivery))
        passed = [(row,delivery) for row,delivery in legal
                  if row.get('validation', {}).get('status') == 'success']
        chosen = passed[0] if passed else legal[-1] if legal else None
        if chosen:
            row, delivery = chosen
            candidates[cid] = {'round':row['round'], 'workspace':row['workspace'], 'delivery':delivery,
                'reason':'earliest_legal_local_pass' if passed else 'last_legal_candidate',
                'agent_exit_evidence':_agent_exit_evidence(pathlib.Path(row['workspace'])),
                'candidate_hash':delivery['roundtrip_inventory_sha256'], 'dsc_sha256':delivery['dsc_sha256']}
    value = {'schema':'evident-local-final-selection-v1', 'feedback_source':SOURCE,
        'official_environment':False, 'package_sha256':config['package_sha256'],
        'local_state_sha256':digest(book), 'candidates':candidates,
        'omitted_cases':sorted(set(book['cases'])-set(candidates))}
    return once(path, value)


def select_final(run):
    run = pathlib.Path(run)
    with writer(run):
        config, _ = frozen(run)
        return _final_selection(run, config, state(run, config))


def _final_upload(run, config, book):
    from .source import make_bundle
    selection = _final_selection(run, config, book)
    if not selection['candidates']:
        return {'state':'no_legal_candidates', 'feedback_source':SOURCE, 'case_ids':[]}
    selected = selection['candidates']
    selection_sha = sha(run/'final-selection.json')
    upload_id = 'final-'+digest(selection)[:16]
    path = run/'final-upload-intent.json'
    if path.exists():
        value = read(path)
        if (value.get('selection_sha256') != selection_sha or value.get('upload_id') != upload_id
                or sha(value['path']) != value['sha256']):
            raise ValueError('final_upload_intent_changed')
        return value
    target = run/(upload_id+'-candidates.zip')
    if target.exists(): raise ValueError('partial_final_bundle_requires_audit')
    bundle = make_bundle([(cid,selected[cid]['delivery']) for cid in sorted(selected)], target)
    value = {**bundle, 'schema':'evident-local-final-upload-intent-v1', 'upload_id':upload_id,
        'selection_sha256':selection_sha, 'feedback_source':SOURCE,
        'dsc_sha256':{cid:row['dsc_sha256'] for cid,row in selected.items()},
        'state':'intent_only_not_submitted', 'automatic_upload_retry':False}
    return once(path, value)


def prepare_final_upload(run):
    """Create reviewable bytes and intent only; this function has no network API."""
    run = pathlib.Path(run)
    with writer(run):
        config, _ = frozen(run)
        return _final_upload(run, config, state(run, config))


def _official_observation(value, intent):
    parsed = platform.official_url(value.get('source_url',''), 'development-validation-run.html')
    if (not re.fullmatch(r'DV-[A-Za-z0-9-]+', value.get('task_id',''))
            or parse_qs(parsed.query).get('run') != [value['task_id']]
            or value.get('upload_id') != intent['upload_id']
            or value.get('bundle_sha256') != intent['sha256']):
        raise ValueError('final_official_upload_binding_mismatch')
    platform.evidence_files(value.get('evidence'))


def record_final_reconciliation(run, value):
    """Archive a supplied website observation; an uncertain intent is never retried."""
    run = pathlib.Path(run)
    with writer(run):
        config, _ = frozen(run); intent = _final_upload(run, config, state(run, config))
        if intent.get('state') == 'no_legal_candidates': raise ValueError('no_final_upload_intent')
        _official_observation(value, intent)
        if set(value.get('case_ids',[])) != set(intent['case_ids']):
            raise ValueError('final_reconciliation_case_mismatch')
        return once(run/'final-upload-reconciliation.json', value)


def record_final_terminal(run, value):
    """Preserve raw terminal receipt separately from all local round observations."""
    run = pathlib.Path(run)
    with writer(run):
        config, _ = frozen(run); intent = _final_upload(run, config, state(run, config))
        reconciliation = read(run/'final-upload-reconciliation.json')
        _official_observation(value, intent)
        _official_observation(reconciliation, intent)
        cid = value.get('case_id')
        if (value['task_id'] != reconciliation['task_id'] or cid not in intent['case_ids']
                or value.get('dsc_sha256') != intent['dsc_sha256'][cid]
                or value.get('status') not in ('success','build_failed','environment_error','timeout')):
            raise ValueError('final_official_terminal_binding_mismatch')
        return once(run/'final-official-terminal'/(cid+'.json'), value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['run','validate','recover','quality','state','select','bundle-final',
                                         'reconcile-final','terminal-final'])
    parser.add_argument('run', type=pathlib.Path); parser.add_argument('--case'); parser.add_argument('--native', type=pathlib.Path)
    parser.add_argument('--round', type=int, choices=[1,2,3]); parser.add_argument('--receipt', type=pathlib.Path)
    args = parser.parse_args()
    if args.action == 'run': value = run_case(args.run, args.native, args.case)
    elif args.action == 'validate': value = validate_case(args.run, args.case, args.round)
    elif args.action == 'recover': value = validate_case(args.run, args.case, args.round, recover=True)
    elif args.action == 'quality': value = record_quality(args.run, read(args.receipt))
    elif args.action == 'select': value = select_final(args.run)
    elif args.action == 'bundle-final': value = prepare_final_upload(args.run)
    elif args.action == 'reconcile-final': value = record_final_reconciliation(args.run, read(args.receipt))
    elif args.action == 'terminal-final': value = record_final_terminal(args.run, read(args.receipt))
    else: value = state(args.run, read(args.run/'run-config.json'))
    print(json.dumps(value, ensure_ascii=False))


if __name__ == '__main__': main()
