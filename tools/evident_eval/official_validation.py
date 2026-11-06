"""Recoverable development-validation intents; no private API or credential access.

The file-receipt transport requires an externally authorized browser assistant. It
is not an authenticated unattended website integration. Simulation uses only an
explicitly simulation-only injected transport and never falls back to a backend.
"""
import copy
import datetime
import hashlib
import json
import pathlib
import re
import uuid

from .case_catalog import check_ref, plain
from .platform_rounds import writer
from .validation_feedback import MAX_LOG_BYTES, normalize_feedback, validate_feedback


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _intent_identity(payload):
    rows = []
    for row in payload['candidates']:
        identity = {key: row[key] for key in ('case_id', 'round', 'candidate_sha256', 'original_sha256')}
        if 'attempt' in row:
            identity['attempt'] = row['attempt']
        rows.append(identity)
    return digest({key: value for key, value in payload.items() if key != 'candidates'} | {'candidates': rows})


def group_payload(experiment_id, suite, simulation, candidates):
    """Build the stable payload identity without touching the bundle files."""
    rows = sorted(copy.deepcopy(list(candidates)), key=lambda row: row['case_id'])
    rounds = {row.get('round') for row in rows}
    bundles = {(row.get('bundle') or {}).get('sha256') for row in rows}
    if (len(rounds) != 1 or len(bundles) != 1 or any(type(row.get('round')) is not int for row in rows)
            or not rounds <= {1, 2, 3} or not re.fullmatch('[0-9a-f]{64}', next(iter(bundles)) or '')):
        raise ValueError('official_batch_round_or_bundle_mismatch')
    return dict(schema='buildbench-official-intent-v1', experiment_id=experiment_id,
                suite=suite, simulation=simulation, candidates=rows,
                round=next(iter(rounds)), bundle_sha256=next(iter(bundles)))


def _read(path):
    return json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))


def _reference(path):
    return dict(path=str(path), bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def _feedback_request(intent, candidate, task):
    request = {key: candidate[key] for key in ('case_id', 'round', 'candidate_sha256', 'original_sha256')}
    return dict(request, experiment_id=intent['experiment_id'], task_id=task, route='official',
                bundle_sha256=intent['bundle_sha256'])


def _write(path, value):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.tmp-' + uuid.uuid4().hex[:12])
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.flush()
        import os
        os.fsync(stream.fileno())
    temporary.replace(path)


class BrowserAssistedFileTransport:
    """Read local browser receipts; never login, upload or create website tasks.

    An authorized external operator must bind each receipt to intent_id and
    intent_sha256. No network operations occur in any method of this class.
    """
    simulation_only = False
    unattended = False
    channel = 'external_authorized_browser_assistance_required'

    def __init__(self, receipt_root):
        self.receipt_root = pathlib.Path(receipt_root).resolve()

    def submit(self, intent):
        return self.observe(intent)

    def observe(self, intent):
        path = plain(self.receipt_root / (intent['intent_id'] + '.json'))
        if not path.is_file():
            return {'status': 'external_browser_assistance_required'}
        receipt = _read(path)
        if receipt.get('intent_id') != intent['intent_id'] or receipt.get('intent_sha256') != intent['intent_sha256']:
            raise ValueError('browser_receipt_intent_mismatch')
        return receipt

    def fetch_log(self, receipt, destination):
        ref = receipt.get('log') or {}
        path = plain(ref.get('path', ''))
        if not path.is_relative_to(self.receipt_root):
            raise ValueError('browser_log_outside_receipt_root')
        if path.stat().st_size > MAX_LOG_BYTES:
            raise ValueError('browser_log_size_limit')
        data = path.read_bytes()
        if ref.get('sha256') != hashlib.sha256(data).hexdigest() or ref.get('bytes') != len(data):
            raise ValueError('browser_log_identity_mismatch')
        destination.write_bytes(data)
        return {'completeness': ref.get('completeness', 'unknown')}


class OfficialAdapter:
    def __init__(self, root, contract, transport, simulation=False):
        self.root = pathlib.Path(root).resolve()
        self.contract = copy.deepcopy(contract)
        self.transport = transport
        self.simulation = bool(simulation)

    def intent_path(self, identity):
        if not re.fullmatch('[0-9a-f]{64}', identity):
            raise ValueError('official_invalid_intent_id')
        return self.root/'intents'/(identity[:24]+'.json')

    def _check_transport(self):
        if bool(getattr(self.transport, 'simulation_only', False)) != self.simulation:
            raise ValueError('simulation_transport_isolation_required')

    def _payload(self, candidates):
        contract = self.contract
        if contract.get('suite') not in contract.get('supported_suites', []):
            raise ValueError('unsupported_official_suite')
        if not candidates or len(candidates) > contract.get('max_batch_size', 0):
            raise ValueError('official_batch_limit')
        if any(not isinstance(contract.get(key), int) or contract[key] < 0
               for key in ('max_bundle_bytes', 'max_batch_size', 'max_active_tasks', 'active_tasks')):
            raise ValueError('official_known_limits_required')
        seen = set()
        bundle_hashes = {}
        for row in candidates:
            case = row.get('case_id')
            if case not in contract.get('supported_cases', []) or case in seen:
                raise ValueError('unsupported_or_duplicate_official_case')
            seen.add(case)
            for key in ('candidate_sha256', 'original_sha256'):
                if not re.fullmatch('[0-9a-f]{64}', row.get(key, '')):
                    raise ValueError('official_candidate_identity_required')
            ref = row.get('bundle') or {}
            path = plain(ref.get('path', ''))
            if not path.is_file() or path.stat().st_size > contract['max_bundle_bytes']:
                raise ValueError('official_bundle_size_or_path')
            try:
                check_ref(ref, [path.parent], cache=bundle_hashes)
            except ValueError as error:
                raise ValueError('official_bundle_identity_changed') from error
            if ref['bytes'] > contract['max_bundle_bytes']:
                raise ValueError('official_bundle_size_or_path')
        return group_payload(contract['experiment_id'], contract['suite'], self.simulation, candidates)

    def _authorize(self, payload, authorization):
        self._check_transport()
        if self.simulation:
            return
        config = self.contract.get('config', self.contract)
        if config.get('execution_enabled') is not True or config.get('website_write_enabled') is not True:
            raise ValueError('official_execution_disabled')
        auth = authorization or {}
        if (auth.get('explicit') is not True or auth.get('scope') != 'official_development_validation'
                or auth.get('experiment_id') != payload['experiment_id']
                or auth.get('intent_sha256') != digest(payload)):
            raise ValueError('new_hash_bound_official_authorization_required')
        try:
            issued = datetime.datetime.fromisoformat(auth['issued_at'].replace('Z', '+00:00'))
            expires = datetime.datetime.fromisoformat(auth['expires_at'].replace('Z', '+00:00'))
            now = datetime.datetime.now(datetime.timezone.utc)
            if not issued <= now < expires or expires-issued > datetime.timedelta(days=1):
                raise ValueError('expired_official_authorization')
        except (KeyError, TypeError):
            raise ValueError('dated_official_authorization_required') from None

    def submit(self, candidates, authorization=None):
        payload = self._payload(candidates)
        self._authorize(payload, authorization)  # Before even creating the root or intent.
        identity = _intent_identity(payload)
        intent = {**payload, 'intent_id': identity, 'intent_sha256': digest(payload)}
        self.root.mkdir(parents=True, exist_ok=True)
        with writer(self.root):
            path = self.intent_path(identity)
            if path.exists():
                previous = _read(path)
                if previous != intent:
                    raise ValueError('official_immutable_intent_conflict')
                return self._observe(previous)
            active = self.contract['active_tasks']
            for state_path in (self.root/'states').glob('*.json'):
                if _read(state_path).get('status') in ('unknown', 'queued', 'running', 'login_required', 'session_expired', 'external_browser_assistance_required'):
                    active += 1
            # Intents without observations can represent a crashed submission.
            for prior in (self.root/'intents').glob('*.json'):
                if not (self.root/'states'/prior.name).exists():
                    active += 1
            if active >= self.contract['max_active_tasks']:
                raise ValueError('official_active_task_limit_wait')
            _write(path, intent)  # Durable intent precedes the only submission call.
            try:
                receipt = self.transport.submit(copy.deepcopy(intent))
            except ValueError:
                raise
            except Exception as error:
                return self._record(intent, None, type(error).__name__)
            return self._record(intent, receipt)

    def _observe(self, intent):
        payload = {key: value for key, value in intent.items() if key not in ('intent_id', 'intent_sha256')}
        if (digest(payload) != intent.get('intent_sha256') or _intent_identity(payload) != intent.get('intent_id')
                or intent.get('experiment_id') != self.contract.get('experiment_id')
                or intent.get('simulation') != self.simulation):
            raise ValueError('official_saved_intent_identity_changed')
        try:
            receipt = self.transport.observe(copy.deepcopy(intent))
        except ValueError:
            raise
        except Exception as error:
            return self._record(intent, None, type(error).__name__)
        return self._record(intent, receipt)

    def recover(self, intent_id=None):
        self._check_transport()
        self.root.mkdir(parents=True, exist_ok=True)
        with writer(self.root):
            paths = sorted((self.root/'intents').glob('*.json'))
            if intent_id is not None:
                if not re.fullmatch('[0-9a-f]{64}', intent_id):
                    raise ValueError('official_invalid_intent_id')
                paths = [self.intent_path(intent_id)]
            if not paths:
                return {'status': 'not_submitted', 'feedback': []}
            if intent_id is not None and _read(paths[0]).get('intent_id') != intent_id:
                raise ValueError('official_intent_short_path_collision')
            results = [self._observe(_read(path)) for path in paths]
            return results[0] if len(results) == 1 else {'status': 'multiple_intents', 'intents': results}

    def status(self, intent_id=None):
        return self.recover(intent_id)

    def _record(self, intent, receipt, error=None):
        state_path = self.root/'states'/(intent['intent_id'][:24]+'.json')
        result = _read(state_path) if state_path.exists() else dict(
            status='unknown', task_id=None, feedback=[], intent=intent)
        if result['intent']['intent_id'] != intent['intent_id']:
            raise ValueError('official_state_short_path_collision')
        refs = result.setdefault('case_receipt_refs', {})
        observations = result.setdefault('case_observations', {})
        # Old snapshots may lack per-case provenance. A fresh observation can
        # rebuild it; a different task-level receipt cannot establish it.
        current = {row['case_id']: row for row in result['feedback'] if row['case_id'] in refs}
        candidates = {row['case_id']: row for row in intent['candidates']}
        if receipt:
            receipt = copy.deepcopy(receipt)
            for key in ('intent_id', 'intent_sha256', 'bundle_sha256', 'experiment_id'):
                if key in receipt and receipt[key] != intent[key]:
                    raise ValueError('official_receipt_binding_mismatch:' + key)
            raw_task = receipt.get('task_id')
            if result['task_id'] and raw_task and raw_task != result['task_id']:
                raise ValueError('official_receipt_task_changed')
            task = raw_task or result['task_id']
            normalized = {}
            for row in receipt.get('cases', []):
                case = row.get('case_id')
                if case not in candidates or case in normalized or not raw_task:
                    raise ValueError('official_receipt_case_or_task_mismatch')
                request = _feedback_request(intent, candidates[case], task)
                normalized[case] = normalize_feedback(request, row)
            ref = self._archive_receipt(intent, receipt, task)
            result.update(status=receipt.get('status', 'unknown'), task_id=task, receipt=receipt, receipt_ref=ref)
            result.pop('observation_error', None)
            for case, value in normalized.items():
                if refs.get(case) == ref and case in current:
                    continue
                previous = observations.get(case) or current.get(case) or {}
                if value['status'] in ('waiting', 'unknown') and previous.get('status') in ('passed', 'failed', 'blocked'):
                    continue
                observations[case] = dict(state='pending_log', status=value['status'], receipt_ref=ref)
        if error:
            result['observation_error'] = error
        result['feedback'] = list(current.values())
        _write(state_path, result)  # Preserve raw receipt and task before any log work.
        for case, observation in observations.copy().items():
            if observation['state'] != 'pending_log':
                continue
            request = _feedback_request(intent, candidates[case], result['task_id'])
            ref = observation['receipt_ref']
            try:
                feedback = self._case_feedback(intent, request, ref)
            except OSError:
                continue  # Temporary log absence leaves this case open.
            except ValueError as exc:
                observations[case] = {**observation, 'state': 'invalid', 'reason': str(exc)}
                continue
            current[case] = feedback
            refs[case] = ref
            del observations[case]
        result['feedback'] = list(current.values())
        _write(state_path, result)
        return result

    def _case_feedback(self, intent, request, ref):
        roots = [self.root/'receipts']
        proof = _read(check_ref(ref, roots))
        receipt = _read(check_ref(proof['raw_receipt'], roots))
        if proof['intent_id'] != intent['intent_id'] or receipt.get('task_id') != request['task_id']:
            raise ValueError('official_case_receipt_identity_changed')
        row, = [row for row in receipt['cases'] if row['case_id'] == request['case_id']]
        value = normalize_feedback(request, row)
        if value['status'] in ('waiting', 'unknown'):
            value['log'] = None
            return validate_feedback(request, value, [self.root/'logs'])
        source_ref = row.get('log') or {}
        if source_ref.get('completeness') != 'missing' and (source_ref or row.get('log_completeness') or row.get('has_log')):
            value['log'] = self._fetch_log(intent, receipt, row)
        if (value['status'] == 'failed' and value['category'] == 'source_failure'
                and (not value['log'] or value['log'].get('completeness') == 'missing')):
            raise FileNotFoundError('official_source_log_pending')
        return validate_feedback(request, value, [self.root/'logs'])

    def _fetch_log(self, intent, receipt, row):
        log_root = plain(self.root/'logs'/intent['intent_id'][:24])
        log_root.mkdir(parents=True, exist_ok=True)
        case = row['case_id']
        log_id = digest({'case': case, 'receipt': receipt})
        log_binding = dict(intent_id=intent['intent_id'], log_id=log_id, case_id=case)
        metadata_path = log_root/(log_id[:24]+'.meta.json')
        if metadata_path.exists() and _read(metadata_path) != log_binding:
            raise ValueError('official_log_short_path_collision')
        if not metadata_path.exists():
            _write(metadata_path, log_binding)
        destination = plain(log_root/(log_id[:24]+'.log'))
        temporary = log_root/('.log-' + uuid.uuid4().hex[:12])
        try:
            metadata = self.transport.fetch_log(copy.deepcopy(row), temporary) or {}
            if not temporary.is_file():
                raise FileNotFoundError('official_log_pending')
            if temporary.is_symlink() or temporary.stat().st_size > MAX_LOG_BYTES:
                raise ValueError('official_downloaded_log_invalid')
            ref = _reference(temporary)
            upstream = row.get('log') or {}
            if any(key in upstream and upstream[key] != ref[key] for key in ('bytes', 'sha256')):
                raise ValueError('official_downloaded_log_identity_changed')
            declared = upstream.get('completeness', row.get('log_completeness'))
            completeness = metadata.get('completeness', 'unknown')
            if declared is not None and completeness != declared:
                raise ValueError('official_downloaded_log_scope_changed')
            if destination.exists():
                existing = _reference(destination)
                if any(existing[key] != ref[key] for key in ('bytes', 'sha256')):
                    raise ValueError('official_archived_log_identity_changed')
            else:
                temporary.replace(destination)
            return {**ref, 'path': str(destination), 'completeness': completeness}
        finally:
            temporary.unlink(missing_ok=True)

    def _archive_receipt(self, intent, receipt, task):
        archive = self.root/'receipts'/intent['intent_id'][:24]/(digest(receipt)[:24]+'.json')
        if archive.exists() and _read(archive)!=receipt:
            raise ValueError('official_receipt_short_path_collision')
        if not archive.exists():
            _write(archive, receipt)
        proof = dict(schema='buildbench-official-binding-receipt-v1',
                     experiment_id=intent['experiment_id'], intent_id=intent['intent_id'],
                     intent_sha256=intent['intent_sha256'], bundle_sha256=intent['bundle_sha256'],
                     task_id=task, candidates=copy.deepcopy(intent['candidates']),
                     raw_receipt=dict(path=str(archive), bytes=archive.stat().st_size,
                                      sha256=hashlib.sha256(archive.read_bytes()).hexdigest()),
                     status=receipt.get('status', 'unknown'))
        proof_path = archive.with_name(archive.stem + '.binding.json')
        if proof_path.exists() and _read(proof_path)!=proof:
            raise ValueError('official_binding_receipt_short_path_collision')
        if not proof_path.exists():
            _write(proof_path, proof)
        return _reference(proof_path)
