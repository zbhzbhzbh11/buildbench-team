"""One-time host generation inheritance; never initialize or refund a budget.

The failed ancestor and its external 111-file index stay read-only. The exact
registry and 3/6 build meter are copied for the new host; canonical workspaces,
model ledgers, paths, nonce and source ledger identity remain where they are.
A durable intent and canonical owner precede copying. Interrupted handoffs
remain blocked, including a handoff to a differently named generation.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import uuid
from pathlib import Path, PurePosixPath

from tools import threecase_evaluation_runtime as runtime

_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
ANCESTOR_ROOT = _WORKSPACE_ROOT / 'tmp/formal-threecase-eval-20261013-6bbfc5d0'
REPORT_INDEX = _WORKSPACE_ROOT / '测试结果/formal-threecase-evaluation-20261013-6bbfc5d0/evidence-index.json'
INDEX_SHA = '97969cc5d80eb73a52d511435c888673580e505cd435cfd0f6c731d4641bb639'
INDEX_FILE_COUNT = 111
AGENT_COMMIT = '572af2c9e216b8c53479d2d823f92e991368ceca'
PACKAGE_SHA = '301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f'
CASE_IDS = (
    'launchpad-focal-arm64-amd64-cysignals-efa90da21cf9',
    'launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0',
    'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f',
)
_CANONICAL_KEYS = ('index', 'case_id', 'workspace', 'source_ledger_path',
                   'source_ledger_sha256', 'ledger_path', 'case_budget_path')


class GenerationBindingError(ValueError):
    pass


def _path(value):
    return Path(runtime._no_links(value))


def _ordinary(path):
    path = _path(path)
    info = path.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & 0x400):
        raise GenerationBindingError('evidence_not_ordinary_file')
    return path


def _sha(path):
    return hashlib.sha256(_ordinary(path).read_bytes()).hexdigest()


def _read(path):
    try:
        return runtime._json(_ordinary(path))
    except runtime.RuntimeBindingError as exc:
        raise GenerationBindingError(str(exc)) from exc


def _index_root(value):
    # The immutable index was written by WSL, while offline tests also run on
    # Windows. Translate that recorded namespace only for the path comparison.
    if os.name == 'nt' and str(value).startswith('/mnt/d/'):
        return Path('D:/' + str(value)[7:]).absolute()
    return _path(value)


def _verify_ancestor(ancestor):
    if ancestor != _path(ANCESTOR_ROOT):
        raise GenerationBindingError('unauthorized_ancestor_root')
    if _sha(REPORT_INDEX) != INDEX_SHA:
        raise GenerationBindingError('ancestor_evidence_index_changed')
    index = _read(REPORT_INDEX)
    if (_index_root(index.get('root', '')) != ancestor
            or type(index.get('files')) is not dict
            or len(index['files']) != INDEX_FILE_COUNT):
        raise GenerationBindingError('ancestor_index_identity_invalid')
    references = {str(_ordinary(REPORT_INDEX)): INDEX_SHA}
    for name, expected in index['files'].items():
        relative = PurePosixPath(name)
        if (not name or '\\' in name or relative.is_absolute()
                or '..' in relative.parts or relative.as_posix() != name):
            raise GenerationBindingError('ancestor_index_path_invalid')
        path = _ordinary(ancestor / relative)
        if (type(expected) is not dict or type(expected.get('bytes')) is not int
                or path.stat().st_size != expected['bytes']
                or _sha(path) != expected.get('sha256')):
            raise GenerationBindingError('ancestor_evidence_changed:' + name)
        references[str(path)] = expected['sha256']
    actual = {p.relative_to(ancestor).as_posix() for p in ancestor.rglob('*') if p.is_file()}
    if actual != set(index['files']):
        raise GenerationBindingError('ancestor_evidence_inventory_changed')
    required = ('hard-stop.json', 'evidence/model-registry.json',
                'evidence/build-meter.json', 'evidence/prepared.json')
    if any(name not in index['files'] for name in required):
        raise GenerationBindingError('ancestor_required_evidence_not_indexed')
    stop = _read(ancestor / 'hard-stop.json')
    if (stop.get('schema_version') != 'formal-threecase-evaluation-hard-stop.1'
            or stop.get('stage') != 'freeze' or not stop.get('reason')
            or stop.get('production_host_defect') is not True
            or stop.get('real_model_started') is not False
            or type(stop.get('new_http')) is not int or stop['new_http'] != 0
            or type(stop.get('new_target_full_builds')) is not int or stop['new_target_full_builds'] != 0
            or stop.get('smoke') != 'not_run' or stop.get('expansion_decision') != 'blocked'):
        raise GenerationBindingError('ancestor_hard_stop_not_unused_host_failure')
    return references


def _validate_state(ancestor, fixed_case_ids, history):
    prepared = _read(ancestor / 'evidence/prepared.json')
    fixed = prepared.get('fixed', {})
    if (fixed.get('agent_commit') != AGENT_COMMIT or fixed.get('agent_version') != '0.4.12'
            or fixed.get('package_sha256') != PACKAGE_SHA):
        raise GenerationBindingError('ancestor_fixed_agent_identity_changed')
    if tuple(fixed_case_ids) != CASE_IDS:
        raise GenerationBindingError('fixed_case_order_changed')
    if tuple(row.get('case_id') for row in prepared.get('cases', [])) != CASE_IDS:
        raise GenerationBindingError('ancestor_case_order_changed')
    source_registry = ancestor / 'evidence/model-registry.json'
    try:
        state = runtime._registry(source_registry)
    except runtime.RuntimeBindingError as exc:
        raise GenerationBindingError(str(exc)) from exc
    if state.get('history') != history or prepared.get('history') != history:
        raise GenerationBindingError('inherited_history_changed')
    if not isinstance(state.get('nonce'), str) or not state['nonce']:
        raise GenerationBindingError('ancestor_registry_nonce_missing')
    if state.get('agent_sha256') is not None or state.get('runtime_environment_sha256') is not None:
        raise GenerationBindingError('ancestor_production_or_preflight_already_started')
    if tuple(item.get('case_id') for item in state['cases']) != CASE_IDS:
        raise GenerationBindingError('registry_case_order_changed')
    native = _path(state['cases'][0]['workspace']).parents[2]
    workspaces = {}
    for i, item in enumerate(state['cases'], 1):
        workspace = _path(item['workspace'])
        output = workspace / 'output/runtime-state'
        if (workspace != native / 'cases' / str(i) / 'workspace' or not workspace.is_dir()
                or _path(item['ledger_path']) != output / 'budget-ledger.json'
                or _path(item['case_budget_path']) != output / 'case-budget.json'):
            raise GenerationBindingError('canonical_workspace_moved_or_paths_invalid')
        if (item.get('status') != 'not_started' or item.get('attempt') is not None
                or item.get('agent_sha256') is not None or item.get('evidence') is not None
                or item.get('checkpoint_case_budget_sha256') is not None):
            raise GenerationBindingError('canonical_production_already_started')
        if (output / 'production-attempt.json').exists():
            raise GenerationBindingError('canonical_production_attempt_exists')
        if Path(item['case_budget_path']).exists():
            raise GenerationBindingError('canonical_case_budget_already_started')
        for suffix in ('budget-ledger.json.lock', 'case-budget.json.lock'):
            if (output / suffix).exists():
                raise GenerationBindingError('canonical_budget_locked_or_uncertain')
        try:
            runtime._seed_valid(item['ledger_path'])
        except runtime.RuntimeBindingError as exc:
            raise GenerationBindingError(str(exc)) from exc
        if _sha(item['ledger_path']) != item['source_ledger_sha256']:
            raise GenerationBindingError('canonical_ledger_not_original_zero_bytes')
        workspaces[str(i)] = str(workspace)
    if any((native / 'runtime' / str(i)).exists() for i in (1, 2, 3)):
        raise GenerationBindingError('canonical_production_runtime_attempt_exists')
    meter_path = ancestor / 'evidence/build-meter.json'
    for suffix in ('.running', '.lock'):
        if meter_path.with_name(meter_path.name + suffix).exists():
            raise GenerationBindingError('ancestor_build_meter_running_or_uncertain')
    meter = _read(meter_path)
    attempts = meter.get('attempts')
    if (meter.get('schema_version') != 'formal-build-meter.1'
            or type(meter.get('max_build_calls')) is not int or meter['max_build_calls'] != 6
            or type(attempts) is not list or len(attempts) != 3
            or attempts != prepared.get('original_build_prefix')):
        raise GenerationBindingError('ancestor_build_meter_not_original_three_of_six')
    ids = set()
    for i, attempt in enumerate(attempts):
        try:
            identity = json.loads(attempt['identity'])
        except (KeyError, TypeError, ValueError):
            raise GenerationBindingError('ancestor_original_build_identity_invalid') from None
        if (attempt.get('kind') != 'baseline' or attempt.get('cleanup_confirmed') is not True
                or attempt.get('status') != 'build_failed'
                or not attempt.get('id') or attempt['id'] in ids
                or identity.get('case_id') != CASE_IDS[i]):
            raise GenerationBindingError('ancestor_original_build_order_or_closure_invalid')
        ids.add(attempt['id'])
    return state, workspaces, native


def _copy_exact(source, target):
    payload = _ordinary(source).read_bytes()
    with _path(target).open('xb') as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    if _path(target).read_bytes() != payload:
        raise GenerationBindingError('inherited_copy_incomplete')


def bind_generation(destination_evidence, ancestor_root, *, generation_root,
                    fixed_case_ids, history):
    """Claim existing unused canonical budgets once, with no state recreation.

    This function is intentionally not idempotent. A restart must inspect the
    saved intent/owner and stop; neither the same generation nor another one
    may call it a second time to recover allowances after a partial copy.
    """
    ancestor = _path(ancestor_root)
    generation = _path(generation_root)
    destination = _path(destination_evidence)
    if destination != generation / 'evidence' or generation == ancestor or generation.is_relative_to(ancestor):
        raise GenerationBindingError('generation_destination_invalid')
    intent_path = destination / 'inheritance-intent.json'
    registry_path = destination / 'model-registry.json'
    meter_path = destination / 'build-meter.json'
    final_path = destination / 'inheritance.json'
    if any(p.exists() for p in (intent_path, registry_path, meter_path, final_path)):
        raise GenerationBindingError('generation_inheritance_intent_or_copy_already_exists')
    old_meter = ancestor / 'evidence/build-meter.json'
    if any(old_meter.with_name(old_meter.name + suffix).exists() for suffix in ('.running', '.lock')):
        raise GenerationBindingError('ancestor_build_meter_running_or_uncertain')
    references = _verify_ancestor(ancestor)
    state, workspaces, native = _validate_state(ancestor, fixed_case_ids, history)
    owner_path = native / 'evaluation-owner.json'
    if owner_path.exists():
        raise GenerationBindingError('canonical_evaluation_owner_already_exists')
    source_registry = ancestor / 'evidence/model-registry.json'
    source_meter = ancestor / 'evidence/build-meter.json'
    record = {'schema_version': 'fixed-threecase-generation-inheritance.1',
        'generation_root': str(generation), 'ancestor_root': str(ancestor),
        'canonical_native_root': str(native), 'registry_path': str(registry_path),
        'meter_path': str(meter_path), 'workspaces': workspaces,
        'inherited_nonce': state['nonce'], 'history': history,
        'source_registry_sha256': _sha(source_registry), 'source_meter_sha256': _sha(source_meter),
        'ancestor_report_index_path': str(_ordinary(REPORT_INDEX)),
        'ancestor_report_index_sha256': INDEX_SHA, 'owner_nonce': uuid.uuid4().hex,
        'owner_path': str(owner_path),
        'original_build_prefix': _read(source_meter)['attempts'],
        'canonical_cases': [{k: item[k] for k in _CANONICAL_KEYS} for item in state['cases']]}
    runtime.save_new(intent_path, record)
    # Exclusive claim is on the retained canonical home, not a new directory.
    # Another generation therefore cannot circumvent a preserved failure.
    runtime.save_new(owner_path, record)
    references[str(owner_path)] = _sha(owner_path)
    # Detect a concurrent change after ownership without resetting either store.
    after, after_workspaces, after_native = _validate_state(ancestor, fixed_case_ids, history)
    if (after != state or after_workspaces != workspaces or after_native != native
            or _sha(source_registry) != record['source_registry_sha256']
            or _sha(source_meter) != record['source_meter_sha256']):
        raise GenerationBindingError('ancestor_state_changed_during_handoff')
    _copy_exact(source_registry, registry_path)
    _copy_exact(source_meter, meter_path)
    if _verify_ancestor(ancestor) != {k: v for k, v in references.items() if k != str(owner_path)}:
        raise GenerationBindingError('ancestor_evidence_changed_during_handoff')
    result = {**record, 'owner_sha256': references[str(owner_path)],
              'ancestor_reference_sha256': references}
    runtime.save_new(final_path, result)
    return {**result, 'inheritance_sha256': _sha(final_path)}


def verify_binding(value, *, generation_root, registry_path, meter_path):
    """Read-only owner/path/nonce verification, allowing valid budget progress.

    Mutable checkpoints and usage are verified by the unchanged runtime, not
    compared with the inherited zero-byte digest. Ancestor evidence verification
    belongs to the parent frozen references; this function never writes it.
    """
    if not isinstance(value, dict):
        raise GenerationBindingError('generation_binding_invalid')
    native = _path(value['canonical_native_root'])
    owner_path = _path(value['owner_path'])
    if owner_path != native / 'evaluation-owner.json' or _sha(owner_path) != value.get('owner_sha256'):
        raise GenerationBindingError('canonical_owner_identity_changed')
    owner = _read(owner_path)
    if (owner.get('schema_version') != 'fixed-threecase-generation-inheritance.1'
            or any(value.get(key) != item for key, item in owner.items())):
        raise GenerationBindingError('owner_and_generation_binding_differ')
    generation = _path(generation_root)
    registry_path = _path(registry_path)
    meter_path = _path(meter_path)
    if (generation != _path(owner['generation_root'])
            or registry_path != generation / 'evidence/model-registry.json'
            or meter_path != generation / 'evidence/build-meter.json'
            or registry_path != _path(owner['registry_path'])
            or meter_path != _path(owner['meter_path'])):
        raise GenerationBindingError('generation_registry_or_meter_path_binding_changed')
    expected = owner.get('canonical_cases')
    if (not isinstance(expected, list) or len(expected) != 3
            or tuple(item.get('case_id') for item in expected) != CASE_IDS):
        raise GenerationBindingError('owner_canonical_case_binding_invalid')
    try:
        state = runtime._registry(registry_path)
    except runtime.RuntimeBindingError as exc:
        raise GenerationBindingError(str(exc)) from exc
    if state.get('nonce') != owner.get('inherited_nonce') or state.get('history') != owner.get('history'):
        raise GenerationBindingError('inherited_registry_nonce_or_history_changed')
    actual = [{key: item[key] for key in _CANONICAL_KEYS} for item in state['cases']]
    if actual != expected:
        raise GenerationBindingError('canonical_registry_source_or_path_binding_changed')
    workspaces = {str(i): str(native / 'cases' / str(i) / 'workspace') for i in (1, 2, 3)}
    if (owner.get('workspaces') != workspaces
            or any(item['workspace'] != workspaces[str(i)] for i, item in enumerate(actual, 1))):
        raise GenerationBindingError('canonical_workspace_binding_changed')
    for item in actual:
        if any(Path(item[key]).with_name(Path(item[key]).name + '.lock').exists()
               for key in ('ledger_path', 'case_budget_path')):
            raise GenerationBindingError('canonical_budget_locked_or_uncertain')
    if any(meter_path.with_name(meter_path.name + suffix).exists() for suffix in ('.running', '.lock')):
        raise GenerationBindingError('generation_build_meter_running_or_uncertain')
    meter = _read(meter_path)
    prefix = owner.get('original_build_prefix')
    if (meter.get('schema_version') != 'formal-build-meter.1'
            or type(meter.get('max_build_calls')) is not int or meter['max_build_calls'] != 6
            or not isinstance(meter.get('attempts'), list) or not 3 <= len(meter['attempts']) <= 6
            or not isinstance(prefix, list) or len(prefix) != 3 or meter['attempts'][:3] != prefix):
        raise GenerationBindingError('generation_build_meter_original_prefix_or_cap_changed')
    candidate_ids = set()
    for item in meter['attempts'][3:]:
        try:
            identity = json.loads(item['identity'])
            case_id = identity['case_id']
        except (KeyError, TypeError, ValueError):
            raise GenerationBindingError('candidate_build_identity_invalid') from None
        if (item.get('kind') != 'candidate' or case_id not in CASE_IDS or case_id in candidate_ids
                or item.get('status') in ('reserved', 'running') or item.get('cleanup_confirmed') is not True):
            raise GenerationBindingError('candidate_build_count_or_cleanup_uncertain')
        candidate_ids.add(case_id)
    return owner
