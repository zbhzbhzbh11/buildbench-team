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

from .platform_rounds import writer
from .validation_feedback import normalize_feedback, validate_feedback

# The first three are the site run terminal states. Keep existing transport
# aliases so that already archived receipts can still release their slots.
TERMINAL_RUN_STATUSES = (
    'completed', 'cancelled', 'system_error',
    'succeeded', 'failed', 'build_failed', 'timeout', 'invalid_worktree',
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _intent_identity(payload):
    rows = [{key: row[key] for key in ('case_id', 'round', 'candidate_sha256', 'original_sha256')}
            | ({'attempt':row['attempt']} if 'attempt' in row else {})
            for row in payload['candidates']]
    return digest({key: value for key, value in payload.items() if key != 'candidates'} | {'candidates': rows})


def _read(path):
    return json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))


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
        path = self.receipt_root / (intent['intent_id'] + '.json')
        if not path.is_file():
            return {'status': 'external_browser_assistance_required'}
        receipt = _read(path)
        if receipt.get('intent_id') != intent['intent_id'] or receipt.get('intent_sha256') != intent['intent_sha256']:
            raise ValueError('browser_receipt_intent_mismatch')
        return receipt

    def fetch_log(self, receipt, destination):
        ref = receipt.get('log') or {}
        path = pathlib.Path(ref.get('path', '')).resolve()
        if not path.is_relative_to(self.receipt_root):
            raise ValueError('browser_log_outside_receipt_root')
        if not path.is_file():
            raise FileNotFoundError('browser_log_not_available')
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError('browser_log_size_limit')
        data = path.read_bytes()
        if ref.get('sha256') != hashlib.sha256(data).hexdigest() or ref.get('bytes') != len(data):
            raise ValueError('browser_log_identity_mismatch')
        destination.write_bytes(data)
        return {'completeness': ref.get('completeness', 'unknown')}


def group_payload(experiment_id,suite,simulation,candidates):
    rows=sorted(copy.deepcopy(candidates),key=lambda row:row['case_id'])
    rounds={row.get('round') for row in rows}
    bundles={row['bundle']['sha256'] for row in rows}
    if len(bundles)!=1 or len(rounds)!=1 or not rounds<={1,2,3}:
        raise ValueError('official_batch_round_or_bundle_mismatch')
    return dict(schema='buildbench-official-intent-v1',experiment_id=experiment_id,suite=suite,
        simulation=simulation,candidates=rows,round=next(iter(rounds)),bundle_sha256=next(iter(bundles)))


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
        verified = {}
        rows = copy.deepcopy(candidates)
        for row in rows:
            case = row.get('case_id')
            if case not in contract.get('supported_cases', []) or case in seen:
                raise ValueError('unsupported_or_duplicate_official_case')
            seen.add(case)
            for key in ('candidate_sha256', 'original_sha256'):
                if not re.fullmatch('[0-9a-f]{64}', row.get(key, '')):
                    raise ValueError('official_candidate_identity_required')
            if 'attempt' in row and (type(row['attempt']) is not int or not 1<=row['attempt']<=3):
                raise ValueError('official_validation_attempt_identity_required')
            ref = row.get('bundle') or {}
            path = pathlib.Path(ref.get('path', ''))
            if path.is_symlink() or not path.is_file() or path.stat().st_size > contract['max_bundle_bytes']:
                raise ValueError('official_bundle_size_or_path')
            if path not in verified:
                h=hashlib.sha256();size=0
                with path.open('rb') as source:
                    for block in iter(lambda:source.read(1024*1024),b''):
                        size+=len(block);h.update(block)
                verified[path]=(size,h.hexdigest())
            if verified[path]!=(ref.get('bytes'),ref.get('sha256')):
                raise ValueError('official_bundle_identity_changed')
        return group_payload(contract['experiment_id'],contract['suite'],self.simulation,rows)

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
                if previous['intent_id'] != identity:
                    raise ValueError('official_immutable_intent_conflict')
                return self._observe(previous)
            active = self.contract['active_tasks']
            for state_path in (self.root/'states').glob('*.json'):
                state = _read(state_path)
                task_id = state.get('task_id')
                if not isinstance(task_id, str) or not task_id.strip() or state.get('status') not in TERMINAL_RUN_STATUSES:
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

    def _case_feedback(self,intent,receipt,row,candidate,task):
        case=candidate['case_id']
        if 'attempt' in row and row['attempt']!=candidate.get('attempt'):
            raise ValueError('official_receipt_attempt_mismatch')
        request = {key: candidate[key] for key in ('case_id', 'round', 'candidate_sha256', 'original_sha256')}
        request.update(experiment_id=intent['experiment_id'], task_id=task, route='official', bundle_sha256=intent['bundle_sha256'])
        raw = copy.deepcopy(row)
        raw['raw_status'] = raw.get('raw_status', raw.get('status', receipt.get('status', 'unknown')))
        if raw.get('log') or raw.get('log_completeness') or raw.get('has_log'):
            log_root = self.root/'logs'/intent['intent_id'][:24]
            log_root.mkdir(parents=True, exist_ok=True)
            log_id=digest({'case':case,'receipt':receipt})
            log_binding=dict(intent_id=intent['intent_id'],log_id=log_id,case_id=case)
            metadata_path=log_root/(log_id[:24]+'.meta.json')
            if metadata_path.exists() and _read(metadata_path)!=log_binding:
                raise ValueError('official_log_short_path_collision')
            if not metadata_path.exists():_write(metadata_path,log_binding)
            destination = log_root/(log_id[:24]+'.log')
            try:
                metadata = self.transport.fetch_log(copy.deepcopy(row), destination) or {}
            except OSError as error:
                raw['log']=dict(completeness='missing')
                raw['log_collection_error']=type(error).__name__
            else:
                if not destination.is_file() or destination.is_symlink() or destination.stat().st_size > 16*1024*1024:
                    raise ValueError('official_downloaded_log_invalid')
                data = destination.read_bytes()
                raw['log'] = dict(path=str(destination), bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), completeness=metadata.get('completeness', 'unknown'))
        return validate_feedback(request, normalize_feedback(request, raw), [self.root/'logs'])

    def _record(self, intent, receipt, error=None):
        state_path = self.root/'states'/(intent['intent_id'][:24]+'.json')
        old = _read(state_path) if state_path.exists() else {}
        if old and old.get('intent',{}).get('intent_id') != intent['intent_id']:
            raise ValueError('official_state_short_path_collision')
        operator_group=all('attempt' in row for row in intent['candidates'])
        if (operator_group and old.get('task_id') and receipt and not receipt.get('task_id')
                and not receipt.get('cases') and receipt.get('status')=='external_browser_assistance_required'):
            error='previous_browser_receipt_temporarily_unavailable';receipt=None
        if not receipt:
            # Failed observation cannot erase a previously confirmed task or result.
            result = old or dict(status='unknown', task_id=None, feedback=[], intent=intent)
            if error:
                result['observation_error'] = error
            _write(state_path, result)
            return result
        receipt = copy.deepcopy(receipt)
        for key in ('intent_id', 'intent_sha256', 'bundle_sha256', 'experiment_id'):
            if key in receipt and receipt[key] != intent[key]:
                raise ValueError('official_receipt_binding_mismatch:' + key)
        task = receipt.get('task_id') or old.get('task_id')
        if old.get('task_id') and task != old['task_id']:
            raise ValueError('official_receipt_task_changed')
        upload=receipt.get('upload_id') or old.get('upload_id')
        if old.get('upload_id') and upload!=old['upload_id']:
            raise ValueError('official_receipt_upload_changed')
        if operator_group and task:
            if not isinstance(task,str) or not task:
                raise ValueError('official_receipt_task_identity_invalid')
            task_path=self.root/'task-bindings'/(digest(task)[:24]+'.json')
            task_binding=dict(task_id=task,intent_id=intent['intent_id'],experiment_id=intent['experiment_id'])
            if task_path.exists() and _read(task_path)!=task_binding:
                raise ValueError('official_task_already_bound_to_other_intent')
            if not task_path.exists():_write(task_path,task_binding)
        rows = receipt.get('cases', [])
        candidates = {row['case_id']: row for row in intent['candidates']}
        feedback = []
        errors=copy.deepcopy(old.get('case_observation_errors',{}))
        seen = set()
        for row in rows:
            case = row.get('case_id')
            if case not in candidates or case in seen or not task:
                raise ValueError('official_receipt_case_or_task_mismatch')
            seen.add(case)
            try:value=self._case_feedback(intent,receipt,row,candidates[case],task)
            except (ValueError,OSError) as problem:
                if not operator_group:raise
                errors[case]=str(problem)
            else:
                feedback.append(value)
                errors.pop(case,None)
        # Preserve earlier per-case feedback when a later observation contains fewer cases.
        current = {row['case_id']: row for row in old.get('feedback', [])}
        current.update({row['case_id']: row for row in feedback})
        result = dict(status=receipt.get('status', 'unknown'), task_id=task, feedback=list(current.values()), intent=intent, receipt=receipt)
        if upload is not None:result['upload_id']=upload
        if operator_group:result['case_observation_errors']=errors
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
        if receipt.get('upload_id') is not None:proof['upload_id']=receipt['upload_id']
        proof_path = archive.with_name(archive.stem + '.binding.json')
        if proof_path.exists() and _read(proof_path)!=proof:
            raise ValueError('official_binding_receipt_short_path_collision')
        if not proof_path.exists():
            _write(proof_path, proof)
        result['receipt_ref'] = dict(path=str(proof_path), bytes=proof_path.stat().st_size,
                                    sha256=hashlib.sha256(proof_path.read_bytes()).hexdigest())
        result['case_receipt_refs']={**old.get('case_receipt_refs',{}),
            **{row['case_id']:result['receipt_ref'] for row in feedback}}
        _write(state_path, result)
        return result
