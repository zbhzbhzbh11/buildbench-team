"""Explicit adapters for archived formats; never import executable Runner code."""
import pathlib

from .identity import digest, identity_digest, is_sha
from .scoring import CHECKS


def _base(config, kind, cid, source):
    case = next((c for c in config['cases'] if c['case_id'] == cid), {})
    return {'schema_version': 'buildbench.result-event.v1', 'kind': kind,
            'experiment_id': config['experiment_id'], 'identity_sha256': identity_digest(config),
            'case_id': cid, 'source_sha256': case.get('source_sha256'),
            'observed_at': source.get('observed_at', config['statistics_cutoff']),
            'observation_time_kind': 'archived_snapshot',
            'evidence': [{'path': source['path'], 'sha256': source['sha256']}],
            '_source': {'path': source['path'], 'sha256': source['sha256']}}


def adapt_local_rounds(config, raw, source, snapshot):
    if not isinstance(raw, dict) or raw.get('schema') != 'evident-local-rounds-v1' or not isinstance(raw.get('cases'), dict):
        snapshot.issue('unknown_local_rounds_schema', source['path'])
        return []
    if raw.get('package_sha256') != config['identity']['agent_zip_sha256']:
        snapshot.issue('runner_book_agent_zip_mismatch', source['path'])
        return []
    output = []
    for cid, rows in raw['cases'].items():
        if not isinstance(rows, list):
            snapshot.issue('invalid_runner_case_rows', source['path'], case_id=cid)
            continue
        previous = None
        for row in rows:
            if not isinstance(row, dict):
                snapshot.issue('invalid_runner_round', source['path'], case_id=cid)
                continue
            delivery = row.get('delivery') or row.get('guest_delivery') or {}
            replay = row.get('replay') or {}
            validation = row.get('validation') or {}
            quality = row.get('quality') or row.get('guest_quality') or {}
            if not all(isinstance(v, dict) for v in [delivery, replay, validation, quality]):
                snapshot.issue('invalid_runner_nested_object', source['path'], case_id=cid)
                continue
            candidate = delivery.get('roundtrip_inventory_sha256') or delivery.get('candidate_hash')
            event = {**_base(config, 'round', row.get('case_id', cid), source),
                     'round': row.get('round'), 'raw_status': row.get('status'),
                     'original_tree_sha256': row.get('original_hash'),
                     'previous_candidate_sha256': previous,
                     'candidate': {'tree_sha256': candidate, 'agent_tree_sha256': delivery.get('candidate_hash'),
                                   'dsc_sha256': delivery.get('dsc_sha256'),
                                   'origin': 'current_agent' if delivery.get('source_origin') in {'agent_budget_delivery','candidate'} else 'unknown',
                                   'net_modified': replay.get('net_modified', quality.get('net_modified')),
                                   'legal_delivery': False},
                     'checks': {name: {'status': 'unknown', 'evidence': []} for name in CHECKS},
                     'build_candidate_sha256': validation.get('candidate_hash'),
                     'failure': None, 'extra_checks': {}, 'raw_runner_record': row}
            previous = candidate
            root_refs = event['evidence']
            checks = event['checks']
            # A verified source export is accepted only with all exact exported bytes.
            dsc = delivery.get('dsc')
            refs = []
            if isinstance(dsc, str) and is_sha(delivery.get('dsc_sha256')):
                refs.append({'path': dsc, 'sha256': delivery['dsc_sha256']})
                for f in delivery.get('source_files', []):
                    if isinstance(f, dict) and isinstance(f.get('name'), str) and pathlib.Path(f['name']).name == f['name']:
                        refs.append({'path': str(pathlib.Path(dsc).parent/f['name']), 'sha256': f.get('sha256')})
            legal = delivery.get('status') == 'verified' and len(refs) > 1 and snapshot.verify(refs) and is_sha(candidate)
            if legal:
                event['candidate']['legal_delivery'] = True
                checks['delivery'] = {'status': 'passed', 'evidence': root_refs+refs}
            diff_ref = {'path': replay.get('diff'), 'sha256': replay.get('diff_sha256')}
            if replay.get('verified') is True and snapshot.read(diff_ref) is not None:
                checks['clean_replay'] = {'status': 'passed', 'evidence': root_refs+[diff_ref]}
            qref = validation.get('quality_evidence') or row.get('quality_evidence')
            qdoc = snapshot.json(qref) if qref else None
            qbound = isinstance(qdoc, dict) and qdoc.get('schema') == 'evident-local-quality-v1' and qdoc.get('case_id') == cid and qdoc.get('round') == row.get('round') and qdoc.get('original_hash') == row.get('original_hash') and qdoc.get('candidate_hash') == candidate and qdoc.get('dsc_sha256') == delivery.get('dsc_sha256') and qdoc.get('review') == quality
            if qbound:
                findings = quality.get('findings', [])
                extra_only = bool(findings) and all(isinstance(f, dict) and f.get('code') == 'symbol_coverage_changed' and f.get('severity') == 'review_required' for f in findings)
                if quality.get('status') == 'clean' and not findings or extra_only:
                    checks['policy'] = {'status': 'passed', 'evidence': root_refs+[qref], 'basis': 'existing_review_no_confirmed_violation'}
                    if quality.get('net_modified') is True and not replay.get('review_flags'):
                        checks['allowed_change'] = {'status': 'passed', 'evidence': root_refs+[qref]}
                    if extra_only:
                        event['extra_checks']['historical_abi'] = 'unknown; archived symbol review, no confirmed required violation'
                elif quality.get('status') == 'failed':
                    checks['policy'] = {'status': 'failed', 'evidence': root_refs+[qref]}
                    event['failure'] = {'category': 'policy', 'reason': 'archived_policy_violation', 'evidence': root_refs+[qref]}
            # Old receipts do NOT automatically attest the new full checklist.
            # Explicit, identity-bound v1 checks may be supplied by a newer producer.
            if validation.get('schema') == 'evident-local-feedback-v1' and validation.get('case_id') == cid and validation.get('round') == row.get('round') and validation.get('dsc_sha256') == delivery.get('dsc_sha256') and validation.get('candidate_hash') == candidate:
                provided = validation.get('scoring_checks', {})
                if isinstance(provided, dict):
                    for name in CHECKS:
                        value = provided.get(name)
                        if isinstance(value, dict) and value.get('status') in {'passed','failed','unknown'} and snapshot.verify(value.get('evidence')):
                            checks[name] = value
                receipt_ref = validation.get('vm_receipt_evidence')
                request_ref = validation.get('vm_request_evidence')
                receipt = snapshot.json(receipt_ref) if receipt_ref else None
                request = snapshot.json(request_ref) if request_ref else None
                if isinstance(receipt, dict) and isinstance(request, dict):
                    bound = receipt.get('schema') == 'evident-vm-receipt-v1' and receipt.get('case_id') == cid and receipt.get('round') == row.get('round') and receipt.get('candidate_hash') == candidate and receipt.get('dsc_sha256') == delivery.get('dsc_sha256') and receipt.get('request_sha256') == request_ref.get('sha256') and request.get('candidate_hash') == candidate and request.get('dsc_sha256') == delivery.get('dsc_sha256')
                    if bound:
                        event['build_observation'] = {k: receipt.get(k) for k in ['status','validator_status','build_exit_code','check_exit_code','input_verified','immutable_case_verified','image_id','route','started_at','ended_at']}
                        event['build_evidence'] = [receipt_ref, request_ref]
                        # Required artifacts have a distinct explicit verifier result.
                        result = receipt.get('validator_result') or {}
                        binaries = [a for a in result.get('artifacts', []) if isinstance(a, dict) and a.get('kind') == 'binary']
                        binary_refs = []
                        for a in binaries:
                            if validation.get('artifact_dir') and isinstance(a.get('path'), str):
                                binary_refs.append({'path': str(pathlib.Path(validation['artifact_dir'])/pathlib.Path(a['path']).name), 'sha256': a.get('sha256')})
                        if result.get('artifact_validation_passed') is True and binaries and snapshot.verify(binary_refs):
                            checks['artifacts'] = {'status': 'passed', 'evidence': root_refs+[receipt_ref]+binary_refs}
                        # Do not infer clean/full/recipe/check coverage from exit 0 or 'passed'.
                        # Those stay unknown unless scoring_checks explicitly attests them.
            attr = row.get('failure_attribution') or validation.get('failure_attribution')
            attribution = {'runner_host_import':'infrastructure', 'infrastructure':'infrastructure',
                           'host':'infrastructure', 'environment':'environment', 'materials':'materials',
                           'source':'source_build', 'agent':'agent', 'delivery':'delivery'}
            mapped = attribution.get(attr) if isinstance(attr, str) else None
            if mapped:
                event['failure'] = {'category': mapped, 'reason': row.get('reason') or validation.get('pause_reason') or validation.get('status'), 'evidence': root_refs}
            output.append(event)
    return output


def _binding(config, source, snapshot):
    freeze_ref = source.get('freeze')
    if not freeze_ref:
        snapshot.issue('runner_freeze_reference_required', source['path'])
        return False
    freeze = snapshot.json(freeze_ref)
    identity = config['identity']
    if not isinstance(freeze, dict) or freeze.get('frozen') is not True:
        snapshot.issue('runner_freeze_unavailable', source['path'])
        return False
    expected = {'agent_source_commit': identity['agent_git_sha'], 'package_sha256': identity['agent_zip_sha256'],
                'code_commit': identity['runner_version'], 'provider': identity['model'], 'external_max_rounds': identity['round_limit']}
    matches = all(freeze.get(k) == v for k, v in expected.items()) and sorted(freeze.get('case_ids', [])) == sorted(c['case_id'] for c in config['cases'])
    matches = matches and digest(freeze.get('vm_runner') or freeze.get('build_profiles') or {}) == identity['environment'].get('contract_sha256')
    matches = matches and all(freeze.get('vm_original_trees', {}).get(c['case_id']) == c['original_tree_sha256'] for c in config['cases'])
    if not matches:
        snapshot.issue('runner_frozen_contract_mismatch', source['path'])
    return matches


def load_inputs(config, snapshot):
    events = []
    for descriptor in config['inputs']:
        raw = snapshot.json(descriptor)
        if raw is None:
            continue
        path = str(snapshot.resolve(descriptor['path']))
        source = {**descriptor, 'path': path, 'sha256': snapshot.files[path]['sha256']}
        fmt = descriptor['format']
        if fmt == 'buildbench.events.v1':
            if not isinstance(raw, dict) or raw.get('schema_version') != fmt or not isinstance(raw.get('events'), list):
                snapshot.issue('unknown_events_schema', path)
                continue
            for event in raw['events']:
                if isinstance(event, dict):
                    events.append({**event, '_source': {'path': path, 'sha256': source['sha256']}})
                else:
                    snapshot.issue('malformed_event', path)
        elif fmt == 'evident-local-rounds-v1':
            if _binding(config, source, snapshot):
                events.extend(adapt_local_rounds(config, raw, source, snapshot))
        else:
            snapshot.issue('unknown_input_format', path, format=fmt)
    return events
