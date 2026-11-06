"""Prepare and export native Hosted workspaces for the fixed-set Runner."""
from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
import shutil
import tarfile
from types import ModuleType

from . import case_catalog as catalog
from .source import save, source_filename
from .validation_feedback import validate_feedback
from .validation_rounds_vm import validate_agent_request


def load_archived_native(ref, allowed_roots):
    """Execute the same verified source bytes, independent of bytecode caches."""
    path = catalog.check_ref(ref, allowed_roots)
    if path.suffix != '.py' or ref['bytes'] > 1024 * 1024:
        raise ValueError('sealed_native_python_source_required')
    source = path.read_bytes()
    if len(source) != ref['bytes'] or hashlib.sha256(source).hexdigest() != ref['sha256']:
        raise ValueError('sealed_native_source_changed')
    module = ModuleType('sealed_hosted_native')
    module.__file__ = str(path)
    exec(compile(source, str(path), 'exec', dont_inherit=True), module.__dict__)
    return module


def _inside(path, roots):
    path = catalog.plain(path)
    if not any(path.resolve().is_relative_to(catalog.plain(root).resolve()) for root in roots):
        raise ValueError('hosted_round_path_outside_allowed_roots')
    return path


def _ref(path):
    return {'path': str(path), 'bytes': path.stat().st_size, 'sha256': catalog.sha(path)}


def _binding(config, request):
    validate_agent_request(request)
    if (request.get('stage') != 'agent' or request['experiment_id'] != config['experiment_id']
            or request['round'] > config['max_rounds']):
        raise ValueError('hosted_round_request_changed')
    row = next((row for row in config['cases'] if row['case_id'] == request['case_id']), None)
    if row is None or row['original_sha256'] != request['original_sha256']:
        raise ValueError('hosted_original_case_changed')
    return row['input_materials']


def _round_feedback(config, request):
    """Repeat the native boundary checks before using a browser-derived log."""
    for item in request['history']:
        candidate, feedback = item['candidate'], item['feedback']
        if (candidate.get('origin') != 'this_experiment' or candidate.get('case_id') != request['case_id']
                or candidate.get('round') != item['round'] or feedback.get('route') != 'official'):
            raise ValueError('hosted_prior_case_or_route_changed')
        expected = {key: feedback[key] for key in ('task_id', 'bundle_sha256')}
        expected.update(experiment_id=request['experiment_id'], case_id=request['case_id'],
                        round=item['round'], original_sha256=request['original_sha256'],
                        candidate_sha256=candidate['tree_sha256'], route='official')
        checked = validate_feedback(expected, feedback, config['allowed_roots'])
        if (checked['status'] != 'failed' or checked['category'] != 'source_failure'
                or checked['actionable'] is not True):
            raise ValueError('hosted_actionable_source_feedback_required')
        attempt = item.get('validation_attempt', feedback.get('attempt'))
        if (type(attempt) is not int or not 1 <= attempt <= config['max_validation_attempts']
                or feedback.get('attempt', attempt) != attempt):
            raise ValueError('hosted_feedback_attempt_required')
    return request['history'][-1]


def _restore_candidate(config, request, workspace, case, native):
    roots = config['allowed_roots']
    candidate = request['previous_candidate']
    catalog.check_ref(candidate['archive'], roots)
    delivery = candidate['delivery']
    if (delivery.get('status') != 'verified' or delivery.get('source_origin') != 'candidate'
            or delivery.get('roundtrip_tree_sha256') != candidate['tree_sha256']):
        raise ValueError('hosted_verified_roundtrip_candidate_required')
    dsc = _inside(delivery['dsc'], roots)
    if not dsc.is_file() or dsc.stat().st_nlink != 1 or catalog.sha(dsc) != delivery['dsc_sha256']:
        raise ValueError('hosted_prior_candidate_DSC_changed')
    stage = workspace / 'output' / 'prior-source-package'
    stage.mkdir()
    dsc_ref = _ref(dsc)
    staged_dsc = stage / source_filename(dsc.name)
    shutil.copyfile(dsc, staged_dsc)
    if catalog.sha(staged_dsc) != dsc_ref['sha256'] or dsc_ref['sha256'] != delivery['dsc_sha256']:
        raise ValueError('hosted_staged_DSC_changed')
    for attachment in delivery['source_files']:
        name = source_filename(attachment['name'])
        ref = {**attachment, 'path': str(dsc.parent / name)}
        source = catalog.check_ref(ref, roots)
        target = stage / name
        if source.stat().st_nlink != 1 or target.exists():
            raise ValueError('hosted_prior_attachment_not_unique_regular_file')
        shutil.copyfile(source, target)
        if target.stat().st_size != ref['bytes'] or catalog.sha(target) != ref['sha256']:
            raise ValueError('hosted_staged_attachment_changed')
    checked_dsc, attachments = native._dsc(stage, case)
    if checked_dsc != staged_dsc or attachments != delivery['source_files']:
        raise ValueError('hosted_prior_DSC_attachment_set_changed')
    repo = workspace / 'work' / 'repo'
    extracted = stage / 'candidate-tree'
    native._command(['dpkg-source', '-x', '--', str(checked_dsc), str(extracted)],
                    workspace, workspace / 'output' / 'prior-extraction.log')
    baseline = native.tree_state(extracted)
    if catalog.digest(baseline) != request['input_candidate_sha256']:
        raise ValueError('hosted_round_start_tree_changed')
    shutil.rmtree(repo / 'input')  # Only this newly prepared workspace, not the frozen source package.
    extracted.rename(repo / 'input')
    return baseline


def _remove_staged_attachment_copies(workspace, prepared):
    """dpkg-source -x may copy orig tar files beside its extracted tree."""
    parts = {part['name']: part for part in prepared['source_parts']}
    for path in (workspace / 'work' / 'repo').iterdir():
        if path.name in ('input', 'manifest.json'):
            continue
        ref = parts.get(path.name)
        path = catalog.plain(path)
        if (ref is None or not path.is_file() or path.stat().st_nlink != 1
                or path.stat().st_size != ref['bytes'] or catalog.sha(path) != ref['sha256']
                or catalog.sha(workspace / 'input' / 'source' / path.name) != ref['sha256']):
            raise ValueError('hosted_native_repo_contains_unbound_attachment')
        path.unlink()


def prepare_workspace(config, request, directory, native_module):
    """Create one Hosted workspace, with latest verified bytes sealed as input."""
    if os.name != 'posix':
        raise ValueError('native_POSIX_required_use_isolated_Linux_workspace')
    materials = _binding(config, request)
    roots = config['allowed_roots']
    native = native_module
    options = config['hosted_rounds']
    directory = _inside(directory, roots)
    workspace = directory / 'workspace'
    if workspace.exists() or workspace.is_symlink():
        raise ValueError('preserve_existing_workspace')
    archive = catalog.check_ref(materials['source_archive'], roots)
    if materials['source_archive']['sha256'] != request['original_sha256']:
        raise ValueError('hosted_original_archive_changed')
    case = catalog.read(catalog.check_ref(materials['case_metadata'], roots))
    if case['case_id'] != request['case_id']:
        raise ValueError('hosted_case_metadata_changed')
    limit = options.get('max_agent_log_bytes', native.MAX_LOG_BYTES)
    if type(limit) is not int or not 0 < limit <= native.MAX_LOG_BYTES:
        raise ValueError('hosted_log_contract_invalid')
    provenance, prior = None, None
    if request['round'] == 1:
        original_log = materials['initial_log']
        _inside(original_log['path'], roots)
        if original_log['bytes'] > limit:
            from .hosted_round_log import prepare_initial_log
            log_stage = directory / 'bounded-original-log'
            provenance = prepare_initial_log(original_log, log_stage, max_agent_bytes=limit,
                                             allow_excerpt=options.get('allow_initial_log_excerpt') is True)
            log_ref = _ref(log_stage / 'initial-build.log')
        else:
            log_ref = original_log
    else:
        prior = _round_feedback(config, request)
        feedback = prior['feedback']
        log_ref = {key: feedback['log'][key] for key in ('path', 'bytes', 'sha256')}
        attempt = prior.get('validation_attempt', feedback.get('attempt'))
        provenance = {'schema': 'buildbench-hosted-official-input-v1', 'source': 'official',
                      'scope': feedback['log']['completeness'], 'task_id': feedback['task_id'],
                      'stage_task_id': feedback.get('stage_task_id'), 'attempt': attempt,
                      'validation_round': prior['round'], 'candidate_sha256': request['input_candidate_sha256'],
                      'official_log': feedback['log'], 'Agent_input': log_ref,
                      'excerpted': feedback['log']['completeness'] != 'full_public'}
    if log_ref['bytes'] > limit:
        raise ValueError('hosted_input_exceeds_frozen_Agent_log_limit')
    catalog.check_ref(log_ref, roots)
    record = {'case_id': case['case_id'], 'package': case['package'], 'version': case['package']['version'],
              'source_input_aggregate_sha256': case['integrity']['source_input_aggregate_sha256'],
              'files': {'original_source_archive': {**materials['source_archive'], 'path': str(archive)},
                        'original_case_metadata': materials['case_metadata'], 'initial_failure_log': log_ref}}
    prepared = native.prepare_input(record, workspace, runner_root=Path(__file__).resolve().parents[2],
                                    agent_root=_inside(options['agent_root'], roots))
    if (prepared.get('status') != 'prepared' or prepared.get('case_id') != request['case_id']
            or prepared.get('source_archive_sha256') != request['original_sha256']
            or prepared['initial_log']['sha256'] != log_ref['sha256']):
        raise ValueError('hosted_native_preparation_changed')
    original_tree = prepared['source_tree_sha256']
    baseline_path = workspace / 'output' / 'native-baseline.json'
    baseline = catalog.read(baseline_path)
    _remove_staged_attachment_copies(workspace, prepared)
    if prior is not None:
        baseline['source'] = _restore_candidate(config, request, workspace, case, native)
        prepared['source_tree_sha256'] = catalog.digest(baseline['source'])
    if provenance is not None:
        # Describe available scope in the Agent's existing metadata channel. Its
        # log tools still address physical lines in the installed bounded file.
        installed = _ref(workspace / 'input' / 'initial-build.log')
        if installed['bytes'] != log_ref['bytes'] or installed['sha256'] != log_ref['sha256']:
            raise ValueError('hosted_installed_log_changed')
        provenance['Agent_input'] = installed
        access = provenance.get('Agent_access') or {'scope': provenance['scope'],
                                                    'line_numbering': 'physical_feedback_lines'}
        case['log_scope'] = {**access, 'full_original_available_in_workspace': False}
        if prior is not None:
            case['validation_round'] = {key: provenance[key] for key in (
                'validation_round', 'task_id', 'attempt', 'candidate_sha256')}
        for name, value in (('log-input.json', provenance), ('case.json', case)):
            path = workspace / 'input' / name
            save(path, value)
            path.chmod(0o444)
            baseline['immutable_inputs'][f'input/{name}'] = catalog.sha(path)
        prepared['initial_log']['excerpted'] = provenance['excerpted']
    prepared.update(request_sha256=catalog.digest(request), round=request['round'], task_id=request['task_id'],
                    original_tree_sha256=original_tree,
                    input_candidate_sha256=request['input_candidate_sha256'],
                    feedback_sha256=catalog.digest(request['feedback']) if prior is not None else None)
    baseline['preparation'] = prepared
    save(baseline_path, baseline)
    save(workspace / 'output' / 'native-preparation.json', prepared)
    # Publish last; a partial workspace does not authorize an Agent launch.
    seal = {'schema': 'buildbench-hosted-native-round-v1', 'request_sha256': catalog.digest(request),
            'native_preparation': _ref(workspace / 'output' / 'native-preparation.json'),
            'native_baseline': _ref(baseline_path)}
    save(workspace / 'output' / 'hosted-round-preparation.json', seal)
    return prepared


def verify_workspace(config, request, workspace, *, native_module=None):
    """Reconcile exact stage, manifest, and installed log before process launch."""
    roots = config['allowed_roots']
    workspace = _inside(workspace, roots)
    seal = catalog.read(workspace / 'output' / 'hosted-round-preparation.json')
    if seal.get('schema') != 'buildbench-hosted-native-round-v1' or seal['request_sha256'] != catalog.digest(request):
        raise ValueError('hosted_native_round_seal_changed')
    prepared = catalog.read(catalog.check_ref(seal['native_preparation'], roots))
    baseline = catalog.read(catalog.check_ref(seal['native_baseline'], roots))
    if (prepared != baseline['preparation'] or prepared.get('workspace') != str(workspace)
            or prepared.get('request_sha256') != catalog.digest(request)
            or catalog.sha(catalog.plain(workspace / 'work' / 'repo' / 'manifest.json')) != prepared['manifest_sha256']):
        raise ValueError('hosted_native_preparation_seal_changed')
    for name, digest in baseline['immutable_inputs'].items():
        path = catalog.plain(workspace / name)
        if not path.is_relative_to(workspace / 'input') or catalog.sha(path) != digest:
            raise ValueError('hosted_immutable_round_input_changed')
    if native_module is not None:
        source = workspace / 'work' / 'repo' / 'input'
        if catalog.digest(native_module.tree_state(source)) != prepared['source_tree_sha256']:
            raise ValueError('hosted_launch_source_tree_changed')
    return prepared, baseline


def export_workspace(config, request, workspace, target, native_module):
    """Use exact DSC roundtrip tree identity for continuation and upload."""
    materials = _binding(config, request)
    prepared, baseline = verify_workspace(config, request, workspace)
    native = native_module
    workspace = _inside(workspace, config['allowed_roots'])
    target = _inside(target, config['allowed_roots'])
    source = workspace / 'work' / 'repo' / 'input'
    edited = native.tree_state(source)
    if edited == baseline['source']:
        return None
    case = catalog.read(catalog.check_ref(materials['case_metadata'], config['allowed_roots']))
    receipt = native.export_candidate(workspace, target, case)
    if receipt.get('status') != 'exported' or receipt['case_id'] != request['case_id']:
        raise ValueError('hosted_candidate_export_failed')
    delivery = copy.deepcopy(receipt['source_package']['delivery'])
    canonical_root = Path(delivery['dsc']).parent / 'roundtrip'
    canonical = native.tree_state(canonical_root)
    tree_sha256 = catalog.digest(canonical)
    if tree_sha256 == prepared['source_tree_sha256']:
        return None
    archive = Path(receipt['archive_path'])
    if tree_sha256 != receipt['source_tree_sha256']:
        # Quilt packaging may create or update its own patch. The Runner archive
        # must match the tree the official DSC consumer actually sees.
        archive = target / 'canonical-candidate.tar'
        with tarfile.open(archive, 'x', dereference=False) as bundle:
            bundle.add(workspace / 'work' / 'repo' / 'manifest.json', arcname='manifest.json', recursive=False)
            bundle.add(canonical_root, arcname='input', recursive=False)
            for name in canonical:
                bundle.add(canonical_root / name, arcname='input/' + name, recursive=False)
        inspected = native.inspect_tar(archive, allow_identical_duplicates=False)
        for entry in inspected:
            name = entry['path']
            if name.startswith('input/'):
                expected = canonical[name[6:]]
                if any(entry[key] != expected[key] for key in expected):
                    raise ValueError('hosted_canonical_candidate_archive_changed')
    delivery['roundtrip_tree_sha256'] = tree_sha256
    # The Hosted Agent reports files and symlinks. A new or removed parent
    # directory is implicit in such a change, but independent directory edits
    # cannot be hidden from the Agent result contract.
    changed_paths = []
    changed_directories = []
    for path in receipt['changed_paths']:
        name = path.removeprefix('input/')
        before = baseline['source'].get(name)
        after = edited.get(name)
        if all(item['kind'] == 'directory' for item in (before, after) if item):
            if before and after:
                raise ValueError('hosted_candidate_directory_mode_changed')
            changed_directories.append(path)
        else:
            changed_paths.append(path)
    if any(not any(path.startswith(directory + '/') for path in changed_paths)
           for directory in changed_directories):
        raise ValueError('hosted_candidate_directory_without_file_change')
    return {'origin': 'this_experiment', 'case_id': request['case_id'], 'round': request['round'],
            'tree_sha256': tree_sha256, 'net_modified': True, 'archive': _ref(archive),
            'delivery': delivery, 'changed_paths': changed_paths,
            'native_changed_paths': receipt['changed_paths'],
            'agent_tree_sha256': receipt['source_tree_sha256']}
