"""Offline source coverage archives, separate from Agent candidate state and upload.

No runtime loads this module. Archives preserve provenance and do not imply a
repair, validation success, or website permission. Packaging requires a separate
versioned contract explicitly permitting each entry kind.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile

from . import case_catalog as c
from .source import make_bundle, source_filename

KINDS = {'modified_candidate', 'no_change_source_validation', 'abnormal_original_control'}
ABNORMAL = {'agent_error', 'timeout', 'delivery_failed', 'input_blocked', 'policy_rejected',
            'unknown', 'suspended_pending_reconciliation'}
SCHEMA = 'buildbench-website-coverage-entry-v1'


def _ref(path):
    path = c.plain(path)
    return dict(path=str(path), bytes=path.stat().st_size, sha256=c.sha(path))


def _inside(path, roots):
    path = c.plain(Path(path).absolute())
    c.need(any(path.resolve().is_relative_to(c.plain(root).resolve()) for root in roots),
           'coverage_output_outside_allowed_roots')
    return path


def _load(ref, roots):
    return c.read(c.check_ref(ref, roots))


def _publish(stage, target):
    c.need(not target.exists(), 'preserve_existing_coverage_target')
    stage.rename(target)


def _json(path, value):
    with path.open('x', encoding='utf-8', newline='\n') as output:
        json.dump(value, output, sort_keys=True, ensure_ascii=False, indent=2)
        output.write('\n'); output.flush(); os.fsync(output.fileno())


def _binding(binding, roots, *, allow_missing_result=False):
    freeze = _load(binding['freeze'], roots)
    config = freeze['config']
    request = _load(binding['request'], roots)
    result = _load(binding['result'], roots) if binding.get('result') else None
    c.need(result is not None or allow_missing_result, 'coverage_bound_result_required')
    if result is not None and 'result' in result:
        c.need(result.get('binding') == c.digest(request), 'coverage_outer_receipt_binding_changed')
        result = result['result']
    c.relative(binding['case_id'])
    c.need(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,159}', binding['case_id']), 'coverage_case_id_invalid')
    c.need(request.get('case_id') == binding['case_id']
           and request.get('experiment_id') == config.get('experiment_id')
           and request.get('freeze_sha256') == binding['freeze']['sha256']
           and request.get('stage') == 'agent' and type(request.get('round')) is int
           and request['round'] == 1 and isinstance(request.get('task_id'), str) and request['task_id'],
           'coverage_frozen_request_identity_changed')
    specs = [row for row in config['cases'] if row['case_id'] == binding['case_id']]
    c.need(len(specs) == 1, 'coverage_case_not_in_frozen_experiment')
    spec = specs[0]
    c.need(request.get('original_sha256') == spec['original_sha256']
           == spec['input_materials']['source_archive']['sha256']
           and request.get('input_candidate_sha256') == spec['original_sha256'], 'coverage_original_identity_changed')
    if result is not None:
        c.need(result.get('binding') == c.digest(request) and result.get('task_id') == request['task_id'],
               'coverage_result_request_binding_changed')
    meta = _load(spec['input_materials']['case_metadata'], roots)
    c.need(meta.get('case_id') == binding['case_id'], 'coverage_metadata_case_changed')
    c.check_ref(spec['input_materials']['source_archive'], roots)
    return request, result, spec, meta


def _settled(result):
    states = result.get('model_request_states')
    c.need(isinstance(states, list) and all((x.get('status') if isinstance(x, dict) else x) == 'settled'
                                         for x in states), 'coverage_unsettled_model_requests')
    c.need(result.get('state') == 'completed' and result.get('actual_Agent_executed') is True
           and result.get('exit_code') == 0,
           'coverage_completed_actual_execution_required')


def _tree_inventory(tree):
    c.need(isinstance(tree, dict) and bool(tree), 'coverage_terminal_tree_required')
    for name, row in tree.items():
        c.relative(name)
        c.need(isinstance(row, dict) and row.get('kind') in ('file', 'directory', 'symlink')
               and type(row.get('mode')) is int and 0 <= row['mode'] <= 0o7777,
               'coverage_tree_entry_invalid')
        for parent in PurePosixPath(name).parents:
            if str(parent) != '.' and str(parent) in tree:
                c.need(tree[str(parent)]['kind'] == 'directory', 'coverage_tree_ancestor_not_directory')
        if row['kind'] == 'file':
            c.need(type(row.get('bytes')) is int and row['bytes'] >= 0
                   and re.fullmatch('[a-f0-9]{64}', str(row.get('sha256', ''))), 'coverage_tree_file_identity_required')
        if row['kind'] == 'symlink':
            link = row.get('link')
            c.need(isinstance(link, str) and link and '\\' not in link and '\x00' not in link
                   and not PurePosixPath(link).is_absolute() and not re.match(r'^[A-Za-z]:', link),
                   'coverage_tree_link_unsafe')
    # Resolve symlink chains in the inventory graph without following the host filesystem.
    for name, row in tree.items():
        if row['kind'] != 'symlink': continue
        current = list(PurePosixPath(name).parent.parts)
        todo = row['link'].split('/'); seen = {name}
        while todo:
            segment = todo.pop(0)
            if segment in ('', '.'): continue
            if segment == '..':
                c.need(bool(current), 'coverage_tree_link_escape'); current.pop(); continue
            current.append(segment)
            found = tree.get('/'.join(current))
            if found and found['kind'] == 'symlink':
                key = '/'.join(current)
                if key in seen: break  # Internal ELOOP graphs cannot escape.
                seen.add(key); current.pop(); todo = found['link'].split('/') + todo


def _nochange(binding, request, result, spec, roots):
    _settled(result)
    c.need(result.get('delivery_status') == 'unchanged' and result.get('exit_code') == 0
           and result.get('candidate') is None, 'coverage_normal_nochange_required')
    needed = ('baseline', 'preparation', 'process_exit', 'terminal_tree', 'agent_result', 'run_report')
    missing = [key for key in needed if not binding.get(key)]
    if missing:
        return dict(status='pending_evidence', missing=missing)
    values = {key: _load(binding[key], roots) for key in needed}
    baseline, preparation, ended, snapshot, agent, report = (values[key] for key in needed)
    identity = c.digest(request)
    c.need(ended.get('task_id') == request['task_id'] and ended.get('request_sha256') == identity
           and ended.get('exit_code') == 0 and ended.get('timed_out') is False,
           'coverage_normal_process_exit_required')
    c.need(agent.get('status') == 'completed' and agent.get('modified_paths') == [],
           'coverage_nochange_agent_result_invalid')
    c.need(report.get('case', {}).get('case_id') == request['case_id'], 'coverage_run_report_case_changed')
    term = report.get('termination', {})
    c.need(report.get('generation_state') == 'no_change_unverified'
           and term.get('kind') == 'model_finished' and term.get('code') == 'finish'
           and term.get('candidate_has_net_modifications') is False, 'coverage_normal_model_finish_required')
    c.need(preparation == baseline.get('preparation')
           and preparation.get('case_id') == request['case_id']
           and preparation.get('task_id') == request['task_id']
           and preparation.get('request_sha256') == identity
           and preparation.get('source_archive_sha256') == spec['original_sha256'],
           'coverage_baseline_preparation_binding_changed')
    c.need(snapshot.get('schema') == 'buildbench-terminal-source-tree-v1'
           and snapshot.get('case_id') == request['case_id'] and snapshot.get('task_id') == request['task_id']
           and snapshot.get('request_sha256') == identity and snapshot.get('observed_after_process_exit') is True
           and all(snapshot.get(key + '_sha256') == binding[key]['sha256']
                   for key in ('baseline', 'preparation', 'process_exit')), 'coverage_terminal_snapshot_binding_changed')
    _tree_inventory(snapshot.get('source_tree'))
    c.need(snapshot['source_tree'] == baseline.get('source')
           and snapshot.get('tree_sha256') == c.digest(snapshot['source_tree'])
           == preparation.get('source_tree_sha256'), 'coverage_terminal_tree_differs_from_input_baseline')
    return dict(status='complete', input_tree_sha256=preparation['source_tree_sha256'],
                output_tree_sha256=snapshot['tree_sha256'])


def _name(name):
    source_filename(name)
    if os.name == 'nt' and ':' in name:
        raise ValueError('Linux_required_for_legal_POSIX_source_filename')
    return name


def _source_members(archive):
    members = archive.getmembers(); seen = set()
    for item in members:
        name = item.name.removeprefix('input/')
        _name(name)
        c.need(item.name == 'input/' + name and item.isfile() and not item.islnk()
               and name not in seen, 'coverage_flat_regular_original_parts_required')
        seen.add(name)
    c.need(bool(seen), 'coverage_original_parts_missing')
    return members


def _original_parts(source_ref, destination, roots):
    source = c.check_ref(source_ref, roots)
    with tarfile.open(source, 'r:') as archive:
        # Validate the entire flat container before writing any attachment.
        for item in _source_members(archive):
            name = item.name.removeprefix('input/')
            with archive.extractfile(item) as incoming, (destination / name).open('xb') as output:
                shutil.copyfileobj(incoming, output, 1024 * 1024)
    c.check_ref(source_ref, roots)


def _original_format(source_ref, roots):
    source = c.check_ref(source_ref, roots)
    with tarfile.open(source, 'r:') as archive:
        dscs = [item for item in _source_members(archive) if item.name.endswith('.dsc')]
        c.need(len(dscs) == 1 and dscs[0].size <= 4 * 1024 * 1024, 'coverage_original_DSC_required')
        with archive.extractfile(dscs[0]) as stream:
            value = _fields(stream.read()).get('Format')
    c.need(isinstance(value, str) and bool(value), 'coverage_original_source_format_missing')
    c.check_ref(source_ref, roots)
    return value


def _fields(data):
    text = data.decode('utf-8-sig')
    text = text.split('-----BEGIN PGP SIGNATURE-----', 1)[0]
    if text.startswith('-----BEGIN PGP SIGNED MESSAGE-----'):
        c.need('\n\n' in text.replace('\r\n', '\n'), 'coverage_signed_DSC_headers_invalid')
        text = text.replace('\r\n', '\n').split('\n\n', 1)[1]
    fields = {}; key = None
    for line in text.splitlines():
        if line.startswith('- '): line = line[2:]
        if line.startswith((' ', '\t')) and key:
            fields[key] += '\n' + line
        elif ':' in line:
            key, value = line.split(':', 1)
            c.need(key not in fields, 'coverage_duplicate_DSC_field')
            fields[key] = value.strip()
        else: key = None
    return fields


def _audit_parts(folder, meta, final_folder, origin):
    dscs = list(folder.glob('*.dsc'))
    c.need(len(dscs) == 1, 'coverage_exactly_one_DSC_required')
    dsc = dscs[0]
    c.need(dsc.stat().st_size <= 4 * 1024 * 1024, 'coverage_DSC_too_large')
    fields = _fields(dsc.read_bytes())
    c.need(fields.get('Source') == meta['package']['name'] and fields.get('Version') == meta['package']['version'],
           'coverage_DSC_package_identity_changed')
    parts = []; seen = {dsc.name}
    for line in fields.get('Checksums-Sha256', '').splitlines():
        if not line.strip(): continue
        words = line.split(); c.need(len(words) == 3, 'coverage_DSC_checksums_invalid')
        digest, size, name = words; _name(name)
        c.need(name not in seen and size.isdigit() and re.fullmatch('[a-f0-9]{64}', digest),
               'coverage_DSC_attachment_invalid')
        seen.add(name); path = folder / name
        c.need(path.is_file() and not path.is_symlink() and path.stat().st_size == int(size)
               and c.sha(path) == digest, 'coverage_DSC_attachment_identity_changed')
        parts.append(dict(name=name, bytes=int(size), sha256=digest))
    c.need(bool(parts), 'coverage_DSC_attachments_missing')
    additional = []
    for path in sorted(folder.iterdir()):
        _name(path.name)
        c.need(path.is_file() and not path.is_symlink(), 'coverage_source_regular_file_required')
        if path.name not in seen:
            additional.append(dict(name=path.name, bytes=path.stat().st_size, sha256=c.sha(path)))
    return dict(status='verified', source_origin=origin, dsc=str(final_folder / dsc.name),
                dsc_sha256=c.sha(dsc), dsc_bytes=dsc.stat().st_size, source_files=parts,
                additional_source_files=additional,
                identity=dict(Source=fields['Source'], Version=fields['Version']),
                source_format=fields.get('Format'))


def _validate_entry(ref, roots):
    entry = _load(ref, roots)
    kind = entry.get('kind'); binding = entry.get('provenance')
    c.need(entry.get('schema') == SCHEMA and kind in KINDS and isinstance(binding, dict),
           'coverage_entry_schema_invalid')
    c.need(entry.get('archive_identity') == c.digest(dict(kind=kind, binding=binding)),
           'coverage_archive_identity_changed')
    request, result, spec, meta, evidence, candidate = _admit(kind, binding, roots)
    expected = dict(case_id=request['case_id'], experiment_id=request['experiment_id'],
                    task_id=request['task_id'], round=request['round'], request_sha256=c.digest(request),
                    original_sha256=spec['original_sha256'], evidence_status=evidence['status'],
                    source_identity=evidence, net_modified=kind == 'modified_candidate',
                    agent_delivery=kind == 'modified_candidate', repair_success=False,
                    original_input=spec['input_materials'])
    c.need(all(entry.get(key) == value for key, value in expected.items()), 'coverage_entry_provenance_changed')
    fact = ({key:result.get(key) for key in ('state','delivery_status','exit_code','actual_Agent_executed','model_request_states')}
            if result is not None else dict(receipt_present=False, observed_status=binding['observed_status'],
                execution_evidence=binding.get('execution_evidence', [])))
    c.need(entry.get('execution_fact') == fact, 'coverage_execution_fact_changed')
    if evidence['status'] != 'complete':
        c.need('delivery' not in entry, 'coverage_pending_evidence_cannot_have_delivery')
        return entry
    audit = entry['delivery']; dsc = c.plain(audit['dsc'])
    c.check_ref(dict(path=str(dsc), bytes=audit['dsc_bytes'], sha256=audit['dsc_sha256']), roots)
    for row in audit['source_files'] + audit.get('additional_source_files', []):
        _name(row['name'])
        c.check_ref(dict(path=str(dsc.parent / row['name']), bytes=row['bytes'], sha256=row['sha256']), roots)
    origin = {'modified_candidate':'candidate', 'no_change_source_validation':'this_round_unchanged_input',
              'abnormal_original_control':'original_input_control'}[kind]
    verified = _audit_parts(dsc.parent, meta, dsc.parent, origin)
    for key in ('dsc','dsc_sha256','dsc_bytes','source_files','additional_source_files','identity','status','source_origin'):
        c.need(audit.get(key) == verified[key], 'coverage_archived_DSC_audit_changed')
    if candidate is not None:
        source = candidate['delivery']
        c.need(verified['dsc_sha256'] == source['dsc_sha256']
               and verified['source_files'] == source['source_files'] and not verified['additional_source_files'],
               'coverage_candidate_delivery_substituted')
        c.need(verified['source_format'] == _original_format(spec['input_materials']['source_archive'], roots),
               'coverage_source_format_changed')
    else:
        source = c.check_ref(spec['input_materials']['source_archive'], roots)
        expected_parts = {dsc.name: (audit['dsc_bytes'], audit['dsc_sha256'])}
        expected_parts.update({row['name']:(row['bytes'], row['sha256'])
                               for row in audit['source_files'] + audit.get('additional_source_files', [])})
        actual = {}
        with tarfile.open(source, 'r:') as archive:
            for item in _source_members(archive):
                with archive.extractfile(item) as incoming:
                    actual[item.name[6:]] = (item.size, hashlib.file_digest(incoming, 'sha256').hexdigest())
        c.need(actual == expected_parts, 'coverage_original_source_substituted')
    return entry


def _admit(kind, binding, allowed_roots):
    c.need(kind in KINDS, 'coverage_kind_invalid')
    request, result, spec, meta = _binding(binding, allowed_roots, allow_missing_result=kind == 'abnormal_original_control')
    evidence = dict(status='complete')
    candidate = None
    if kind == 'no_change_source_validation':
        evidence = _nochange(binding, request, result, spec, allowed_roots)
    elif kind == 'abnormal_original_control':
        if result is not None:
            c.need(result.get('delivery_status') in ABNORMAL or result.get('state') == 'unknown',
                   'coverage_abnormal_execution_fact_required')
        else:
            c.need(binding.get('observed_status') in ABNORMAL, 'coverage_abnormal_observation_required')
            execution = binding.get('execution_evidence', [])
            c.need(isinstance(execution, list), 'coverage_execution_evidence_list_required')
            identity_bound = False
            for execution_ref in execution:
                value = _load(execution_ref, allowed_roots)
                identity_bound = identity_bound or (value.get('task_id') == request['task_id']
                    and value.get('request_sha256') == c.digest(request))
                for key, expected in (('case_id', request['case_id']), ('task_id', request['task_id']),
                                      ('request_sha256', c.digest(request))):
                    if key in value:
                        c.need(value[key] == expected, 'coverage_execution_evidence_identity_changed')
            if not identity_bound:
                evidence = dict(status='pending_evidence', missing=['request_bound_execution_evidence'])
    else:
        _settled(result); candidate = result.get('candidate') or {}
        c.need(result.get('delivery_status') == 'candidate_saved'
               and candidate.get('origin') == 'this_experiment' and candidate.get('net_modified') is True
               and candidate.get('case_id') == request['case_id'] and candidate.get('round') == request['round']
               and re.fullmatch('[a-f0-9]{64}', str(candidate.get('tree_sha256', ''))),
               'coverage_modified_candidate_identity_required')
        c.check_ref(candidate['archive'], allowed_roots)
        c.need(candidate['delivery'].get('status') == 'verified'
               and candidate['delivery'].get('source_origin') == 'candidate', 'coverage_modified_delivery_required')
    return request, result, spec, meta, evidence, candidate


def archive_entry(kind, binding, target, *, allowed_roots):
    """Seal an offline record; missing terminal proof stays pending_evidence.

    All bindings are explicit hash references. No live workspace is read and no
    source package is rebuilt. Original attachments retain their exact bytes.
    """
    request, result, spec, meta, evidence, candidate = _admit(kind, binding, allowed_roots)
    target = _inside(target, allowed_roots)
    archive_identity = c.digest(dict(kind=kind, binding=binding))
    if target.exists():
        ref = _ref(target / 'entry.json'); entry = _validate_entry(ref, allowed_roots)
        c.need(entry['archive_identity'] == archive_identity, 'coverage_existing_archive_binding_changed')
        return ref
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.coverage-archive-', dir=target.parent))
    try:
        entry = dict(schema=SCHEMA, kind=kind, archive_identity=archive_identity,
                     case_id=request['case_id'], experiment_id=request['experiment_id'],
                     task_id=request['task_id'], round=request['round'], request_sha256=c.digest(request),
                     original_sha256=spec['original_sha256'], provenance=copy.deepcopy(binding),
                     original_input=copy.deepcopy(spec['input_materials']), evidence_status=evidence['status'],
                     source_identity=evidence, net_modified=kind == 'modified_candidate', repair_success=False,
                     agent_delivery=kind == 'modified_candidate', website_status='not_submitted',
                     execution_fact=({key:result.get(key) for key in ('state','delivery_status','exit_code','actual_Agent_executed','model_request_states')}
                         if result is not None else dict(receipt_present=False, observed_status=binding['observed_status'],
                             execution_evidence=copy.deepcopy(binding.get('execution_evidence', [])))))
        if evidence['status'] == 'complete':
            folder = stage / 'source'; folder.mkdir()
            if candidate is None:
                _original_parts(spec['input_materials']['source_archive'], folder, allowed_roots)
            else:
                audit = candidate['delivery']; dsc = c.plain(audit['dsc'])
                expected = [dict(path=str(dsc), bytes=dsc.stat().st_size, sha256=audit['dsc_sha256'])]
                expected += [dict(path=str(dsc.parent / _name(x['name'])), bytes=x['bytes'], sha256=x['sha256']) for x in audit['source_files']]
                for item in expected:
                    path = c.check_ref(item, allowed_roots)
                    shutil.copyfile(path, folder / path.name)
                    c.check_ref(item, allowed_roots)
            origin = {'modified_candidate':'candidate', 'no_change_source_validation':'this_round_unchanged_input',
                      'abnormal_original_control':'original_input_control'}[kind]
            entry['delivery'] = _audit_parts(folder, meta, target / 'source', origin)
            if candidate is not None:
                original_format = _original_format(spec['input_materials']['source_archive'], allowed_roots)
                c.need(entry['delivery']['source_format'] == original_format, 'coverage_source_format_changed')
                entry['delivery']['original_source_format'] = original_format
        _json(stage / 'entry.json', entry)
        _publish(stage, target)
    finally:
        if stage.exists(): shutil.rmtree(stage)
    return _ref(target / 'entry.json')


def contract_decision(entry_ref, contract_ref=None, *, allowed_roots, production=False):
    entry = _validate_entry(entry_ref, allowed_roots)
    if entry['evidence_status'] != 'complete':
        return dict(status='pending_evidence', kind=entry['kind'])
    if contract_ref is None:
        return dict(status='pending_contract', kind=entry['kind'])
    contract = _load(contract_ref, allowed_roots)
    explicit = (contract.get('schema') == 'buildbench-website-coverage-contract-v1'
                and isinstance(contract.get('version'), str) and bool(contract['version'])
                and contract.get('authority') in ('official_platform_contract','offline_test_fixture')
                and contract.get('entry_kinds', {}).get(entry['kind']) == 'allowed')
    if not explicit:
        return dict(status='pending_contract', kind=entry['kind'])
    if production and contract['authority'] != 'official_platform_contract':
        return dict(status='pending_contract', reason='production_contract_required', kind=entry['kind'])
    return dict(status='allowed', kind=entry['kind'], suite_id=contract.get('suite_id'),
                fixture_only=contract['authority'] == 'offline_test_fixture', contract=copy.deepcopy(contract_ref))


def _verify_bundle(path, rows, suite_id):
    expected_manifest = dict(schema_version='0.1', suite_id=suite_id, cases=[])
    expected_files = {}
    for row in rows:
        worktree = 'cases/' + row['case_id'] + '/worktree'
        expected_manifest['cases'].append(dict(case_id=row['case_id'], worktree=worktree))
        audit = row['delivery']; dsc = Path(audit['dsc'])
        parts = [dict(name=dsc.name, bytes=audit['dsc_bytes'], sha256=audit['dsc_sha256'])] + audit['source_files']
        for item in parts:
            expected_files[worktree + '/input/' + item['name']] = item
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            c.need(len(infos) == len(expected_files) + 1
                   and {item.filename for item in infos} == set(expected_files) | {'manifest.json'},
                   'coverage_existing_bundle_member_set_changed')
            c.need(archive.getinfo('manifest.json').file_size <= 4 * 1024 * 1024,
                   'coverage_existing_bundle_manifest_too_large')
            c.need(json.loads(archive.read('manifest.json')) == expected_manifest,
                   'coverage_existing_bundle_manifest_changed')
            for name, item in expected_files.items():
                info = archive.getinfo(name)
                c.need(info.file_size == item['bytes'] and not info.is_dir()
                       and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG),
                       'coverage_existing_bundle_source_type_or_size_changed')
                with archive.open(info) as stream:
                    digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                c.need(digest == item['sha256'], 'coverage_existing_bundle_source_hash_changed')
    except (zipfile.BadZipFile, OSError, RuntimeError, json.JSONDecodeError) as error:
        raise ValueError('coverage_existing_bundle_invalid:' + str(error)) from error


def make_coverage_bundle(entries, target, *, suite_id, contract_ref=None, allowed_roots, production=False):
    """Atomically publish a directory containing public bundle.zip + sidecar.json.

    The public manifest contains only the official schema. Provenance, entry kind
    and execution facts remain in the separate sidecar. No website write occurs.
    """
    c.need(entries, 'coverage_entries_required')
    rows = []; ids = set(); decisions = []
    for ref in entries:
        entry = _validate_entry(ref, allowed_roots)
        c.need(entry['case_id'] not in ids, 'coverage_duplicate_case')
        ids.add(entry['case_id'])
        decision = contract_decision(ref, contract_ref, allowed_roots=allowed_roots, production=production)
        c.need(decision['status'] == 'allowed', decision.get('reason', 'coverage_' + decision['status']))
        c.need(decision['suite_id'] == suite_id, 'coverage_contract_suite_mismatch')
        decisions.append(decision); rows.append(entry)
    target = _inside(target, allowed_roots)
    identity = c.digest(dict(entries=entries, suite_id=suite_id, contract=contract_ref, production=production))
    if target.exists():
        sidecar_ref = _ref(target / 'sidecar.json'); sidecar = _load(sidecar_ref, allowed_roots)
        expected = dict(schema='buildbench-website-coverage-sidecar-v1', identity=identity,
                        entries=rows, archive_refs=entries, contract=contract_ref, decisions=decisions,
                        production=production, repair_success=False, website_status='not_submitted')
        c.need(all(sidecar.get(key) == value for key, value in expected.items()),
               'coverage_existing_bundle_binding_or_labels_changed')
        c.need(sidecar['bundle'].get('path') == str(target / 'bundle.zip'), 'coverage_existing_bundle_path_changed')
        bundle = c.check_ref(sidecar['bundle'], allowed_roots)
        _verify_bundle(bundle, rows, suite_id)
        return dict(bundle=_ref(bundle), sidecar=sidecar_ref)
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.coverage-pack-', dir=target.parent))
    try:
        result = make_bundle([(row['case_id'], row['delivery']) for row in rows], stage / 'bundle.zip',
                             suite_id=suite_id, portable_source_files=True)
        _verify_bundle(stage / 'bundle.zip', rows, suite_id)
        result['path'] = str(target / 'bundle.zip')
        sidecar = dict(schema='buildbench-website-coverage-sidecar-v1', identity=identity,
                       bundle=result, entries=rows, archive_refs=copy.deepcopy(entries), contract=contract_ref,
                       decisions=decisions, production=production, repair_success=False, website_status='not_submitted')
        _json(stage / 'sidecar.json', sidecar)
        _publish(stage, target)
    finally:
        if stage.exists(): shutil.rmtree(stage)
    return dict(bundle=_ref(target / 'bundle.zip'), sidecar=_ref(target / 'sidecar.json'))
