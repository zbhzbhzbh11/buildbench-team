"""Independent authorized development budget; no HTTP or builds occur here.

The old smoke adapter is reused only for reservation accounting and two-ledger
transactions. Its state, identity, caps and historical records are never opened
for writing. Exclusive intent and immutable round bindings prevent reseeding.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import uuid

from src.budget import Ledger, STAGES, _Store, _decimal, _reservation, _usage
from src.common import AgentError, BudgetError, digest, strict_json
from src.policy_guard import no_links
try:
    from .loop_budget import SharedLoopBudget, SmokeLedgerAdapter, _sha, _cost
except ImportError:
    from loop_budget import SharedLoopBudget, SmokeLedgerAdapter, _sha, _cost


HISTORY = {'http': 118, 'known_tokens': 1019375, 'cost_cny': '2.272312', 'full_builds': 12}
LIMITS = {'max_http': 60, 'max_cny': '30', 'max_candidate_builds': 6}
ROUND_LIMITS = {'smoke_http': 6, 'smoke_cny': '3', 'case_http': 36, 'case_cny': '3',
    'per_case_http': 12, 'per_case_cny': '1', 'token_limit': 80000, 'seconds': 600, 'max_output': 4096}


def _absolute(value):
    if not isinstance(value, (str, Path)) or not Path(value).is_absolute():
        raise BudgetError('development_path_not_absolute')
    try:
        return no_links(Path(value))
    except (AgentError, OSError, ValueError):
        raise BudgetError('development_path_unsafe') from None


def _document(path):
    try:
        path = _absolute(path)
        raw = path.read_bytes()
        value = strict_json(raw.decode('utf-8'))
        if type(value) is not dict:
            raise ValueError()
        return value, digest(raw)
    except (OSError, ValueError, AgentError):
        raise BudgetError('development_document_missing_or_corrupt') from None


class DevelopmentLoopBudget(SharedLoopBudget):
    def __init__(self, path, *, authority_path, create=False):
        self.authority_path = _absolute(authority_path)
        authority, authority_sha = _document(self.authority_path)
        try:
            if (authority['schema_version'] != 'agent-development-loop-authority.1'
                    or not isinstance(authority['loop_id'], str) or not authority['loop_id'].strip()
                    or authority['history'] != HISTORY or authority['limits'] != LIMITS
                    or authority['round_limits'] != ROUND_LIMITS
                    or authority['success_gate'] != {'completed_cases': 3, 'minimum_verified_fixes': 2,
                        'no_systemic_blocker': True}
                    or type(authority['case_ids']) is not list or len(authority['case_ids']) != 3
                    or len(set(authority['case_ids'])) != 3
                    or any(type(x) is not str or not x.strip() for x in authority['case_ids'])
                    or not _sha(authority['provider']['identity_sha256'])
                    or not isinstance(authority['provider']['pricing_basis'], str)
                    or not authority['provider']['pricing_basis'].strip()):
                raise ValueError()
            evidence, evidence_sha = _document(authority['history_evidence']['path'])
            if evidence_sha != authority['history_evidence']['sha256']:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise BudgetError('development_authority_invalid') from None
        self.authority = authority
        self.authority_sha256 = authority_sha
        self.loop_root = _absolute(authority['loop_root'])
        self.native_loop_root = _absolute(authority['native_loop_root'])
        resolved = _absolute(path)
        if resolved != self.loop_root / 'total-budget.json':
            raise BudgetError('development_budget_path_changed')
        self.intent_path = self.loop_root / 'total-budget.intent.json'
        self.store = _Store(resolved)
        self.limits = {'max_attempts': 60, 'max_cny': '30', 'per_smoke_http': 6,
            'per_smoke_cny': '3', 'max_candidate_builds': 6}
        with self.store.lock():
            state = self.store.read()
            if create:
                if state is not None:
                    raise BudgetError('development_budget_already_exists')
                intent = {'schema_version': 'agent-development-budget-intent.1',
                    'nonce': uuid.uuid4().hex, 'budget_path': str(resolved),
                    'authority_path': str(self.authority_path), 'authority_sha256': authority_sha}
                try:
                    descriptor = os.open(self.intent_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                        json.dump(intent, output, ensure_ascii=True)
                        output.flush()
                        os.fsync(output.fileno())
                except OSError:
                    raise BudgetError('development_budget_intent_exists_or_failed') from None
            else:
                if state is None:
                    raise BudgetError('development_budget_missing')
                intent, _ = _document(self.intent_path)
            if (intent.get('schema_version') != 'agent-development-budget-intent.1'
                    or not re.fullmatch('[0-9a-f]{32}', intent.get('nonce', ''))
                    or intent.get('budget_path') != str(resolved)
                    or intent.get('authority_path') != str(self.authority_path)
                    or intent.get('authority_sha256') != authority_sha):
                raise BudgetError('development_budget_intent_changed')
            self.intent = intent
            self.identity = {'loop_id': authority['loop_id'], 'authority_path': str(self.authority_path),
                'authority_sha256': authority_sha, 'budget_path': str(resolved), 'nonce': intent['nonce'],
                'history_sha256': authority['history_evidence']['sha256'],
                'history_totals': {'http': HISTORY['http'], 'builds': HISTORY['full_builds'], 'cost_cny': HISTORY['cost_cny']},
                'provider_identity': authority['provider']['identity_sha256'],
                'pricing': {'input_price': '2', 'output_price': '8',
                    'pricing_basis': authority['provider']['pricing_basis']}}
            if create:
                self.store.write({'schema_version': '1', 'kind': 'agent_development_loop',
                    'identity': self.identity, 'limits': self.limits, 'generations': {}, 'rounds': {},
                    'records': [], 'builds': []})
            else:
                self._read()

    @staticmethod
    def _active_builds(state):
        return [entry for entry in state['builds'] if entry['status'] in ('reserved', 'running')
            or entry.get('cleanup_confirmed') is not True]

    def _validate(self, state):
        try:
            if (state['schema_version'] != '1' or state['identity'] != self.identity
                    or state['kind'] != 'agent_development_loop' or type(state['rounds']) is not dict
                    or type(state['records']) is not list or type(state['generations']) is not dict
                    or type(state['builds']) is not list or len(state['builds']) > 6):
                raise ValueError()
            amendments = state.get('http_amendments', [])
            if type(amendments) is not list or len(amendments) > 1:
                raise ValueError()
            limits = {'max_attempts':60, 'max_cny':'30', 'per_smoke_http':6,
                      'per_smoke_cny':'3', 'max_candidate_builds':6}
            active = amendments[-1] if amendments else None
            if amendments:
                amendment = self._amendment(active)
                count = amendment['preactivation_records_count']
                if (len(state['records'])<count or digest(json.dumps(state['records'][:count],
                        sort_keys=True,separators=(',',':')).encode()) != amendment['preactivation_records_sha256']):
                    raise BudgetError('development_sealed_records_changed')
                limits.update(max_attempts=None, per_smoke_http=None)
            if state['limits'] != limits:
                raise ValueError()
            self.limits = limits
            expected_keys = set()
            for round_id, entry in state['rounds'].items():
                if (not re.fullmatch(r'round-\d{4}', round_id)
                        or entry['status'] not in ('open', 'closed')
                        or not _sha(entry['contract_sha256'])
                        or type(entry['agent']['version']) is not str
                        or not re.fullmatch('[0-9a-f]{40}', entry['agent']['commit'])
                        or set(entry['partition_ids']) != {f'{round_id}:{x}' for x in ('smoke', 'case1', 'case2', 'case3')}
                        or entry['status'] == 'closed' and not _sha(entry['result_sha256'])):
                    raise ValueError()
                if entry.get('http_amendment') is not None and entry['http_amendment'] != active:
                    raise ValueError()
                expected_keys.update(entry['partition_ids'])
            if expected_keys != set(state['generations']):
                raise ValueError()
            paths = set()
            for partition, entry in state['generations'].items():
                index = entry['case_index']
                if (type(index) is not int or not 0 <= index <= 3
                        or entry['round_id'] not in state['rounds']
                        or partition != f"{entry['round_id']}:{'smoke' if index == 0 else 'case' + str(index)}"
                        or entry['kind'] != ('smoke' if index == 0 else 'case')
                        or entry['case_id'] != (None if index == 0 else self.authority['case_ids'][index - 1])
                        or entry['max_http'] != (None if state['rounds'][entry['round_id']].get('http_amendment')
                                                  else 6 if index == 0 else 12)
                        or entry['max_attempts'] != entry['max_http']
                        or entry['max_cny'] != ('3' if index == 0 else '1')
                        or str(_absolute(entry['local_path'])) != entry['local_path']
                        or entry['local_path'] in paths):
                    raise ValueError()
                paths.add(entry['local_path'])
            ids, pairs = set(), set()
            for record in state['records']:
                entry = state['generations'][record['generation']]
                if (type(record['id']) is not str or record['id'] in ids or record['provider'] != 'deepseek'
                        or record['stage'] != ('smoke' if entry['kind'] == 'smoke' else 'case1')
                        or type(record['sent']) is not bool or type(record['settled']) is not bool
                        or record['accounting'] not in ('reserved','known','unknown','cancelled')
                        or {key:record[key] for key in self.identity['pricing']} != self.identity['pricing']):
                    raise ValueError()
                ids.add(record['id'])
                if record['local_id'] is not None:
                    pair = (record['generation'], record['local_id'])
                    if type(record['local_id']) is not str or pair in pairs:
                        raise ValueError()
                    pairs.add(pair)
                prompt, output = _reservation(record['input_bytes'], record['max_output'])
                if output>4096: raise ValueError()
                counts = _usage(record['usage'])
                expected = (_cost(counts['prompt_tokens'], counts['completion_tokens'])
                    if record['accounting'] == 'known' and counts else _decimal(record['reserved_cny']))
                if record['accounting'] == 'cancelled': expected = Decimal(0)
                if (record['reserved_input_tokens'] != prompt
                        or _decimal(record['reserved_cny']) != _cost(prompt,output)
                        or _decimal(record['charged_cny']) != expected
                        or record['accounting'] == 'known' and counts is None
                        or record['accounting'] != 'known' and record['usage'] is not None
                        or record['settled'] != (record['accounting'] != 'reserved')
                        or record['sent'] and (not _sha(record['body_sha256']) or record['local_id'] is None)
                        or not record['sent'] and record['body_sha256'] is not None
                        or record['accounting'] in ('known','unknown') and not record['sent']
                        or record['accounting'] == 'cancelled' and record['sent']):
                    raise ValueError()
            ids, pairs = set(), set()
            for build in state['builds']:
                pair = (build['round_id'], build['case_id'])
                if (not re.fullmatch('[0-9a-f]{32}', build['id']) or build['id'] in ids or pair in pairs
                        or build['round_id'] not in state['rounds'] or build['case_id'] not in self.authority['case_ids']
                        or build['kind'] != 'candidate' or type(build['status']) is not str
                        or not build['status'] or not _sha(build['candidate_sha256'])
                        or not _sha(build['environment_sha256'])
                        or type(build.get('cleanup_confirmed')) is not bool):
                    raise ValueError()
                ids.add(build['id']); pairs.add(pair)
            if len(self._active_builds(state)) > 1:
                raise ValueError()
            return state
        except (KeyError, TypeError, ValueError, AttributeError):
            raise BudgetError('development_budget_state_invalid') from None

    def _amendment(self, reference):
        try:
            try: from .development_round_contract import load_http_amendment
            except ImportError: from development_round_contract import load_http_amendment
            if type(reference) is not dict or set(reference) != {'path','sha256'}:
                raise ValueError()
            data, sha = _document(reference['path'])
            if (sha != reference['sha256'] or load_http_amendment(reference['path'],
                    authority_path=self.authority_path) != data
                    or data['total_budget_nonce'] != self.identity['nonce']):
                raise ValueError()
            return data
        except (OSError, ValueError, ImportError):
            raise BudgetError('development_http_amendment_invalid') from None

    def activate_http_amendment(self, path):
        """Append one human-authorized policy without rewriting past partitions."""
        path = _absolute(path)
        _, sha = _document(path)
        reference = {'path':str(path), 'sha256':sha}
        amendment = self._amendment(reference)
        with self.store.lock():
            state = self._read()
            previous = state.get('http_amendments', [])
            if previous:
                if previous != [reference]: raise BudgetError('development_http_amendment_rebound')
                return self._summary(state)
            if (any(entry['status'] != 'closed' for entry in state['rounds'].values())
                    or any(not record['settled'] for record in state['records']) or self._active_builds(state)):
                raise BudgetError('development_active_operation')
            summary = self._summary(state)
            totals = dict(actual_http=summary['actual_http'], known_actual_tokens=summary['known_actual_tokens'],
                cost_cny=str(sum((_decimal(r['charged_cny']) for r in state['records']),Decimal(0))),
                build_calls=len(state['builds']))
            if (digest(self.store.path.read_bytes()) != amendment['preactivation_total_sha256']
                    or len(state['records']) != amendment['preactivation_records_count']
                    or totals != amendment['preactivation_totals']
                    or digest(json.dumps(state['records'],sort_keys=True,separators=(',',':')).encode())
                        != amendment['preactivation_records_sha256']):
                raise BudgetError('development_http_amendment_snapshot_changed')
            state['http_amendments'] = [reference]
            state['limits'].update(max_attempts=None, per_smoke_http=None)
            self._validate(state)
            self.store.write(state)
            return self._summary(state)

    @staticmethod
    def _assert_local(state):
        for partition, entry in state['generations'].items():
            store = _Store(entry['local_path'])
            with store.lock(): local = Ledger._validate(store.read() or {})
            limits = local['limits']
            expected = {'max_attempts':entry['max_http'], 'max_cny':entry['max_cny'],
                'provider_limits':{'deepseek':entry['max_http']}}
            if entry['max_http'] is None:
                expected.update(provider_limits=None, stage_limits=None)
            if limits != expected:
                raise BudgetError('loop_local_limits_changed')
            outer = {r['local_id']:r for r in state['records']
                if r['generation'] == partition and r['accounting'] != 'cancelled'}
            actual = {r['id']:r for r in local['records']}
            if None in outer or set(outer) != set(actual): raise BudgetError('loop_local_records_mismatch')
            for ident, expected in outer.items():
                if any(actual[ident][key] != expected[key] for key in actual[ident] if key != 'id'):
                    raise BudgetError('loop_local_accounting_mismatch')

    def _assert_documents(self, state, skip_round=None):
        _, authority_sha = _document(self.authority_path)
        intent, _ = _document(self.intent_path)
        _, history_sha = _document(self.authority['history_evidence']['path'])
        if authority_sha != self.authority_sha256 or intent != self.intent or history_sha != self.identity['history_sha256']:
            raise BudgetError('development_authority_or_intent_changed')
        for round_id, entry in state['rounds'].items():
            if entry.get('environment_resume') is not None:
                contract, _ = _document(entry['contract_path'])
                if contract.get('environment_resume') != entry['environment_resume']:
                    raise BudgetError('development_environment_resume_binding_changed')
                self._assert_environment_resume(state, contract)
            if round_id == skip_round:
                continue
            contract, contract_sha = _document(entry['contract_path'])
            if (contract_sha != entry['contract_sha256']
                    or any(contract.get(key) != entry.get(key) for key in ('root', 'native_root', 'agent', 'host_commit', 'result_path'))
                    or set(contract.get('partitions', {})) != set(entry['partition_ids'])):
                raise BudgetError('development_round_contract_changed')
            if contract.get('http_amendment') != entry.get('http_amendment'):
                raise BudgetError('development_http_amendment_binding_changed')
            if contract.get('environment_resume') != entry.get('environment_resume'):
                raise BudgetError('development_environment_resume_binding_changed')
            for key, definition in contract['partitions'].items():
                expected = {**definition, 'local_path': str(_absolute(definition['local_path'])),
                    'max_attempts': definition['max_http']}
                if state['generations'][key] != expected:
                    raise BudgetError('development_partition_binding_changed')
            if entry['status'] == 'closed':
                self._check_result(state, round_id, entry['result_status'], entry['result_sha256'])

    def _assert_environment_resume(self, state, contract, *, registering=False):
        """Allow an unchanged Agent only after a proved preproduction stop.

        Evidence remains immutable on every read. Available money and global
        inactivity are admission checks; later legitimate requests consume them.
        """
        try:
            try:
                from .development_environment_resume import validate_environment_resume
            except ImportError:
                from development_environment_resume import validate_environment_resume
            proof = validate_environment_resume(contract)
            round_id = contract['round_id']
            prior_id = contract['prior_round_id']
            preceding = [key for key in state['rounds'] if key < round_id]
            prior = state['rounds'][prior_id]
            refs = proof['references']
            binding, binding_sha = _document(refs['recovery_binding']['path'])
            snapshot = binding['budget_before']
            if (type(snapshot) is not dict
                    or any(type(snapshot.get(key)) is not dict for key in ('identity', 'rounds', 'partitions'))
                    or any(type(snapshot.get(key)) is not list for key in ('records', 'build_attempts'))
                    or set(snapshot['rounds']) != set(preceding)
                    or set(snapshot['partitions']) != {key for ident in preceding
                        for key in state['rounds'][ident]['partition_ids']}):
                raise ValueError()
            old_records, old_builds = snapshot['records'], snapshot['build_attempts']
            if (not preceding or preceding[-1] != prior_id
                    or proof['round_id'] != round_id or proof['prior_round_id'] != prior_id
                    or proof['budget_nonce'] != self.identity['nonce']
                    or prior['status'] != 'closed' or prior['result_status'] != 'blocked'
                    or contract['agent'] != prior['agent']
                    or refs['prior_contract'] != {'path': prior['contract_path'], 'sha256': prior['contract_sha256']}
                    or refs['prior_result'] != {'path': prior['result_path'], 'sha256': prior['result_sha256']}
                    or binding_sha != refs['recovery_binding']['sha256']
                    or snapshot['identity'] != self.identity
                    or type(old_records) is not list or type(old_builds) is not list
                    or state['records'][:len(old_records)] != old_records
                    or state['builds'][:len(old_builds)] != old_builds
                    or any(state['rounds'].get(key) != value for key, value in snapshot['rounds'].items())
                    or any(state['generations'].get(key) != value for key, value in snapshot['partitions'].items())
                    or any(record['generation'] in prior['partition_ids']
                           and state['generations'][record['generation']]['kind'] == 'case'
                           for record in state['records'])
                    or any(build['round_id'] == prior_id for build in state['builds'])):
                raise ValueError()
            self._check_result(state, prior_id, 'blocked', prior['result_sha256'])
        except (ImportError, OSError, KeyError, TypeError, ValueError):
            raise BudgetError('development_environment_resume_invalid') from None
        if registering:
            if state['records'] != old_records or state['builds'] != old_builds:
                raise BudgetError('development_environment_resume_snapshot_changed')
            if (any(not record['settled'] for record in state['records'])
                    or self._active_builds(state)
                    or any(entry['status'] != 'closed' for key, entry in state['rounds'].items()
                           if key != contract['round_id'])):
                raise BudgetError('development_active_operation')
            spent = sum((_decimal(record['charged_cny']) for record in state['records']), Decimal(0))
            if Decimal(30) - spent < Decimal(6) or 6 - len(state['builds']) < 3:
                raise BudgetError('development_environment_resume_capacity_insufficient')

    def _read(self, skip_round=None):
        state = self._validate(self.store.read() or {})
        self._assert_documents(state, skip_round)
        self._assert_local(state)
        return state

    def _summary(self, state):
        active = [r for r in state['records'] if r['accounting'] != 'cancelled']
        known = sum((_decimal(r['charged_cny']) for r in active if r['accounting'] == 'known'), Decimal(0))
        unknown = sum((_decimal(r['charged_cny']) for r in active if r['accounting'] != 'known'), Decimal(0))
        summary = dict(attempts=len(active), actual_http=sum(r['sent'] for r in active),
            cost_cny=float(known+unknown), known_cny=float(known), unknown_reserved_cny=float(unknown),
            unknown_attempts=sum(r['accounting'] != 'known' for r in active),
            unsettled_attempts=sum(not r['settled'] for r in active),
            known_input_tokens=sum(r['usage']['prompt_tokens'] for r in active if r['usage'] is not None),
            known_output_tokens=sum(r['usage']['completion_tokens'] for r in active if r['usage'] is not None),
            limits=deepcopy(state['limits']), identity=deepcopy(self.identity), records=deepcopy(state['records']),
            budget_exhausted=(state['limits']['max_attempts'] is not None
                and len(active)>=state['limits']['max_attempts']) or known+unknown>=Decimal(30))
        tokens = summary['known_input_tokens'] + summary['known_output_tokens']
        summary.update(known_actual_tokens=tokens, history_totals=deepcopy(HISTORY),
            unknown_reserved_tokens=sum(r['reserved_input_tokens'] + r['max_output'] for r in state['records']
                if r['accounting'] not in ('known', 'cancelled')),
            authorization_limits={**LIMITS, 'max_http':state['limits']['max_attempts']},
            http_amendments=deepcopy(state.get('http_amendments', [])),
            rounds=deepcopy(state['rounds']), partitions=deepcopy(state['generations']),
            build_calls=len(state['builds']), build_attempts=deepcopy(state['builds']),
            active_or_uncertain=bool(self._active_builds(state)),
            history_plus_loop={'http': HISTORY['http'] + summary['actual_http'],
                'known_tokens': HISTORY['known_tokens'] + tokens,
                'full_builds': HISTORY['full_builds'] + len(state['builds']),
                'cost_cny': str(_decimal(HISTORY['cost_cny']) + sum(
                    (_decimal(record['charged_cny']) for record in state['records']), Decimal(0)))})
        return summary

    def _preview(self, state, estimated):
        summary = self._summary(state)
        remaining = max(Decimal(0), Decimal(30)-sum((_decimal(r['charged_cny'])
            for r in state['records']),Decimal(0)))
        cap = state['limits']['max_attempts']
        code = ('loop_unsettled_request' if summary['unsettled_attempts'] else
            'global_http_limit_exhausted' if cap is not None and summary['attempts']>=cap else
            'next_request_cost_reservation_insufficient' if estimated>remaining else
            'cost_budget_exhausted' if remaining==0 else None)
        return dict(fits=code is None,code=code,reserved_cny=float(estimated),remaining_cny=float(remaining))

    def _args(self, provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis):
        prompt, output = _reservation(input_bytes, max_output)
        if (provider != 'deepseek' or stage not in ('smoke', 'case1')
                or _decimal(input_price) != Decimal(2) or _decimal(output_price) != Decimal(8)
                or pricing_basis != self.identity['pricing']['pricing_basis']):
            raise BudgetError('development_provider_stage_or_pricing_changed')
        return prompt, output, _cost(prompt, output)

    def _preview_partition(self, state, partition, estimated):
        entry = state['generations'].get(partition)
        if entry is None:
            raise BudgetError('development_partition_unknown')
        outer = self._preview(state, estimated)
        group = [record for record in state['records'] if record['accounting'] != 'cancelled'
            and state['generations'][record['generation']]['round_id'] == entry['round_id']
            and state['generations'][record['generation']]['kind'] == entry['kind']]
        cap = None if state['rounds'][entry['round_id']].get('http_amendment') else (6 if entry['kind']=='smoke' else 36)
        cost_cap = Decimal(3)
        remaining = max(Decimal(0), cost_cap - sum((_decimal(r['charged_cny']) for r in group), Decimal(0)))
        outer['remaining_cny'] = min(outer['remaining_cny'], float(remaining))
        if state['rounds'][entry['round_id']]['status'] != 'open':
            outer.update(fits=False, code='development_round_closed')
        elif self._active_builds(state):
            outer.update(fits=False, code='development_build_active_or_uncertain')
        elif cap is not None and len(group) >= cap:
            outer.update(fits=False, code='development_round_http_exhausted')
        elif estimated > remaining:
            outer.update(fits=False, code='next_request_cost_reservation_insufficient')
        return outer

    def get_partition(self, partition_id):
        with self.store.lock():
            state = self._read()
            if partition_id not in state['generations']:
                raise BudgetError('development_partition_unknown')
            return deepcopy(state['generations'][partition_id])

    def register_round(self, round_id, contract_path):
        contract_path = _absolute(contract_path)
        contract, contract_sha = _document(contract_path)
        try:
            try:
                from .development_round_contract import load_contract
            except ImportError:
                from development_round_contract import load_contract
            if load_contract(contract_path) != contract:
                raise ValueError()
        except (ImportError, OSError, ValueError):
            raise BudgetError('development_round_contract_invalid') from None
        try:
            if (not isinstance(round_id, str) or not re.fullmatch(r'round-\d{4}', round_id)
                    or contract['schema_version'] != 'agent-development-round.1'
                    or contract['round_id'] != round_id
                    or _absolute(contract['root']) != self.loop_root / 'rounds' / round_id
                    or _absolute(contract['native_root']) != self.native_loop_root / round_id
                    or _absolute(contract['result_path']) != self.loop_root / 'rounds' / round_id / 'round-result.json'
                    or _absolute(contract['loop_authority_path']) != self.authority_path
                    or contract['loop_authority_sha256'] != self.authority_sha256
                    or type(contract['agent']['version']) is not str or not contract['agent']['version']
                    or not re.fullmatch('[0-9a-f]{40}', contract['agent']['commit'])
                    or set(contract['partitions']) != {f'{round_id}:{x}' for x in ('smoke', 'case1', 'case2', 'case3')}):
                raise ValueError()
            entries = deepcopy(contract['partitions'])
            native = _absolute(contract['native_root'])
            for partition, entry in entries.items():
                index = entry['case_index']
                suffix = 'smoke/output/runtime-state' if index == 0 else f'cases/{index}/workspace/output/runtime-state'
                if (type(index) is not int or not 0 <= index <= 3 or entry['round_id'] != round_id
                        or partition != f"{round_id}:{'smoke' if index == 0 else 'case' + str(index)}"
                        or entry['kind'] != ('smoke' if index == 0 else 'case')
                        or entry['case_id'] != (None if index == 0 else self.authority['case_ids'][index - 1])
                        or _absolute(entry['local_path']) != native / suffix / 'budget-ledger.json'
                        or entry['max_http'] != (None if contract.get('http_amendment') else 6 if index == 0 else 12)
                        or entry['max_cny'] != ('3' if index == 0 else '1')):
                    raise ValueError()
                entry['local_path'] = str(_absolute(entry['local_path']))
                entry['max_attempts'] = entry['max_http']
        except (KeyError, TypeError, ValueError):
            raise BudgetError('development_round_contract_invalid') from None
        with self.store.lock():
            state = self._read(skip_round=round_id)
            previous = state['rounds'].get(round_id)
            active_policy = (state.get('http_amendments') or [None])[-1]
            if not previous and contract.get('http_amendment') != active_policy:
                raise BudgetError('development_http_amendment_not_active')
            definition = {'contract_path': str(contract_path), 'contract_sha256': contract_sha,
                'root': contract['root'], 'native_root': contract['native_root'], 'agent': contract['agent'],
                'result_path': contract['result_path'], 'host_commit': contract['host_commit'],
                'partition_ids': list(entries), 'status': 'open', 'result_sha256': None}
            if contract.get('http_amendment'):
                definition['http_amendment'] = deepcopy(contract['http_amendment'])
            if contract.get('environment_resume') is not None:
                definition['environment_resume'] = deepcopy(contract['environment_resume'])
            preceding = [(key, value) for key, value in state['rounds'].items() if key != round_id]
            if preceding:
                last_id, last = preceding[-1]
                if (contract['prior_round_id'] != last_id or round_id <= last_id or last['status'] != 'closed'):
                    raise BudgetError('development_new_round_not_closed_or_changed')
                if contract.get('environment_resume') is not None:
                    self._assert_environment_resume(state, contract, registering=previous is None)
                elif (last['agent']['version'] == contract['agent']['version']
                        or last['agent']['commit'] == contract['agent']['commit']):
                    raise BudgetError('development_new_round_not_closed_or_changed')
            elif contract['prior_round_id'] is not None:
                raise BudgetError('development_prior_round_changed')
            elif contract.get('environment_resume') is not None:
                raise BudgetError('development_environment_resume_invalid')
            if previous:
                if previous == definition:
                    return deepcopy(previous)
                used = any(r['generation'] in previous['partition_ids'] and r['sent'] for r in state['records'])
                used |= any(b['round_id'] == round_id for b in state['builds'])
                if (used or previous['status'] != 'open'
                        or any(not r['settled'] for r in state['records'])
                        or previous.get('environment_resume') != definition.get('environment_resume')
                        or any(state['generations'][key] != entry for key, entry in entries.items())
                        or any(previous[key] != definition[key] for key in ('root', 'native_root', 'contract_path', 'result_path'))):
                    raise BudgetError('development_round_rebind_refused')
            if any(not r['settled'] for r in state['records']) or self._active_builds(state):
                raise BudgetError('development_active_operation')
            for key, entry in entries.items():
                if any(other != key and item['local_path'] == entry['local_path']
                        for other, item in state['generations'].items()):
                    raise BudgetError('development_local_path_reused')
                if key not in state['generations']:
                    local = Ledger._validate(_Store(entry['local_path']).read() or {})
                    if local['records']:
                        raise BudgetError('development_local_not_empty')
            state['rounds'][round_id] = definition
            state['generations'].update(entries)
            self._validate(state)
            self._assert_local(state)
            self.store.write(state)
            return deepcopy(definition)

    def close_round(self, round_id, status, result_sha256):
        if status not in ('blocked', 'no_go_24', 'go_24') or not _sha(result_sha256):
            raise ValueError('development_round_result_invalid')
        with self.store.lock():
            state = self._read()
            entry = state['rounds'].get(round_id)
            if entry is None or entry['status'] != 'open':
                raise BudgetError('development_round_not_open')
            if any(not r['settled'] for r in state['records']) or self._active_builds(state):
                raise BudgetError('development_active_operation')
            self._check_result(state, round_id, status, result_sha256)
            entry.update(status='closed', result_status=status, result_sha256=result_sha256)
            self.store.write(state)

    def _check_result(self, state, round_id, status, expected_sha):
        entry = state['rounds'][round_id]
        result, actual_sha = _document(entry['result_path'])
        try:
            if (actual_sha != expected_sha or result['schema_version'] != 'agent-development-round-result.1'
                    or result['round_id'] != round_id or result['version'] != entry['agent']['version']
                    or result['agent_commit'] != entry['agent']['commit'] or result['host_commit'] != entry['host_commit']
                    or result['status'] != status or type(result['completed_cases']) is not int
                    or type(result['cases']) is not list or len(result['cases']) != 3):
                raise ValueError()
            for index, row in enumerate(result['cases'], 1):
                if (type(row['case_index']) is not int or row['case_index'] != index
                        or row['case_id'] != self.authority['case_ids'][index-1]
                        or type(row['closed']) is not bool or type(row['verified_fix']) is not bool):
                    raise ValueError()
            complete = result['completed_cases'] == 3 and all(row['closed'] for row in result['cases'])
            no_case_http = not any(record['sent'] and record['accounting'] != 'cancelled'
                and state['generations'][record['generation']]['round_id'] == round_id
                and state['generations'][record['generation']]['kind'] == 'case' for record in state['records'])
            stopped = (status == 'blocked' and no_case_http and result['completed_cases'] == 0
                and all(not row['closed'] and not row['verified_fix'] and row.get('status') == 'not_run_due_to_stop'
                        for row in result['cases']))
            if not complete and not stopped:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise BudgetError('development_round_result_invalid') from None


class _PlanningStore:
    """An in-memory copy for the unchanged formal Ledger.preview formula."""
    def __init__(self, state):
        self._state = deepcopy(state)

    def lock(self):
        return nullcontext()

    def read(self):
        return deepcopy(self._state)


class _DevelopmentPlanningView:
    """A temporary estimate; it has no reservation or settlement interface."""
    def __init__(self, shared, state, partition_id, local_state):
        self._shared = shared
        self._state = deepcopy(state)
        self._partition_id = partition_id
        self._local = object.__new__(Ledger)
        self._local.store = _PlanningStore(local_state)
        self._active = True

    def preview(self, *args):
        if not self._active:
            raise BudgetError('development_planning_view_expired')
        _, _, estimated = self._shared._args(*args)
        entry = self._state['generations'][self._partition_id]
        if args[1] != ('smoke' if entry['kind'] == 'smoke' else 'case1'):
            raise BudgetError('development_partition_stage_changed')
        outer = self._shared._preview_partition(self._state, self._partition_id, estimated)
        local = self._local.preview(*args[:4], 2, 8, args[6])
        outer['remaining_cny'] = min(outer['remaining_cny'], local['remaining_cny'])
        if outer['fits'] and not local['fits']:
            outer.update(fits=False, code=local['code'])
        return outer


class DevelopmentLedgerAdapter(SmokeLedgerAdapter):
    def __init__(self, shared, local, partition_id):
        if not isinstance(shared, DevelopmentLoopBudget) or not isinstance(local, Ledger):
            raise TypeError('development_adapter_requires_formal_ledger')
        self.shared, self.local, self.partition_id = shared, local, partition_id
        self.generation = partition_id
        entry = shared.get_partition(partition_id)
        if str(_absolute(local.store.path)) != entry['local_path']:
            raise BudgetError('development_partition_path_changed')
        # get_partition already reconciles all local bytes; binding is read only.

    @contextmanager
    def planning_view(self):
        """Read once for one unsent plan; real accounting always reads afresh.

        Release both locks before yielding. Concurrent consumption may make the
        estimate stale; reserve/mark_sent/settle retain their authoritative checks.
        """
        with self.shared.store.lock():
            state = self.shared._read()
            with self.local.store.lock():
                local = self.local._validate(self.local.store.read() or {})
                view = _DevelopmentPlanningView(self.shared, state, self.partition_id, local)
        try:
            yield view
        finally:
            view._active = False

    def preview(self, *args):
        _, _, estimated = self.shared._args(*args)
        args = (*args[:4], 2, 8, args[6])
        with self.shared.store.lock():
            state = self.shared._read()
            entry = state['generations'][self.partition_id]
            if args[1] != ('smoke' if entry['kind'] == 'smoke' else 'case1'):
                raise BudgetError('development_partition_stage_changed')
            outer = self.shared._preview_partition(state, self.partition_id, estimated)
            local = self.local.preview(*args)
            outer['remaining_cny'] = min(outer['remaining_cny'], local['remaining_cny'])
            if outer['fits'] and not local['fits']:
                outer.update(fits=False, code=local['code'])
            return outer

    def reserve(self, *args):
        prompt, output, estimated = self.shared._args(*args)
        args = (*args[:4], 2, 8, args[6])
        if output > 4096:
            raise BudgetError('development_output_cap_exceeded')
        with self.shared.store.lock():
            state = self.shared._read()
            entry = state['generations'][self.partition_id]
            if args[1] != ('smoke' if entry['kind'] == 'smoke' else 'case1'):
                raise BudgetError('development_partition_stage_changed')
            preview = self.shared._preview_partition(state, self.partition_id, estimated)
            if not preview['fits']:
                raise BudgetError(preview['code'])
            local = self.local.preview(*args)
            if not local['fits']:
                raise BudgetError(local['code'])
            record = {'id': uuid.uuid4().hex, 'local_id': None, 'generation': self.partition_id,
                'provider': args[0], 'stage': args[1], 'input_bytes': args[2],
                'reserved_input_tokens': prompt, 'max_output': output, **self.shared.identity['pricing'],
                'reserved_cny': str(estimated), 'charged_cny': str(estimated), 'accounting': 'reserved',
                'settled': False, 'sent': False, 'usage': None, 'error': None, 'body_sha256': None}
            state['records'].append(record)
            self.shared.store.write(state)
            record['local_id'] = self.local.reserve(*args)
            self.shared.store.write(state)
            return record['local_id']

    def _record(self, state, ident):
        if state['rounds'][state['generations'][self.partition_id]['round_id']]['status'] != 'open':
            raise BudgetError('development_round_closed')
        return super()._record(state, ident)

    def summary(self):
        with self.shared.store.lock():
            state = self.shared._read()
            summary = self.shared._summary(state)
            local = self.local.summary()
            entry = state['generations'][self.partition_id]
            active = [r for r in state['records'] if r['accounting'] != 'cancelled']
            group = [r for r in active if state['generations'][r['generation']]['round_id'] == entry['round_id']
                and state['generations'][r['generation']]['kind'] == entry['kind']]
            group_cap = None if state['rounds'][entry['round_id']].get('http_amendment') else (6 if entry['kind']=='smoke' else 36)
            remaining = [cap-used for cap,used in ((state['limits']['max_attempts'],len(active)),
                (group_cap,len(group)),(entry['max_http'],local['attempts'])) if cap is not None]
            calls = max(0,min(remaining)) if remaining else None
            total = sum((_decimal(r['charged_cny']) for r in active), Decimal(0))
            group_cost = sum((_decimal(r['charged_cny']) for r in group), Decimal(0))
            local_cost = sum((_decimal(r['charged_cny']) for r in local['records']), Decimal(0))
            cost = max(Decimal(0), min(Decimal(30)-total, Decimal(3)-group_cost, _decimal(entry['max_cny'])-local_cost))
            summary['global_limits'] = deepcopy(summary['limits'])
            summary['limits'].update(max_attempts=len(active)+calls if calls is not None else None,
                max_cny=str(total+cost), provider_limits={'deepseek':len(active)+calls} if calls is not None else None)
            if entry['max_http'] is None:
                summary['limits']['stage_limits'] = None
            provider = {'attempts': len(active), **{stage: 0 for stage in STAGES}}
            provider.update({key: value for key, value in local['providers'].get('deepseek', {}).items() if key != 'attempts'})
            summary.update(providers={'deepseek': provider}, local_budget=local,
                partition_id=self.partition_id, round_id=entry['round_id'], remaining_calls=calls,
                remaining_cny=float(cost))
            summary['budget_exhausted'] |= calls == 0 or cost == 0
            return summary


class DevelopmentBuildMeter:
    def __init__(self, shared, round_id, case_id):
        if not isinstance(shared, DevelopmentLoopBudget) or case_id not in shared.authority['case_ids']:
            raise ValueError('development_build_binding_invalid')
        self.shared, self.round_id, self.case_id = shared, round_id, case_id
        if round_id not in shared.summary()['rounds']:
            raise BudgetError('development_round_unknown')

    def reserve(self, kind, identity):
        try:
            data = strict_json(identity)
            if (kind != 'candidate' or type(data) is not dict or data['case_id'] != self.case_id
                    or not _sha(data['candidate_sha256']) or not _sha(data['environment_sha256'])):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise ValueError('development_build_identity_invalid') from None
        with self.shared.store.lock():
            state = self.shared._read()
            if state['rounds'][self.round_id]['status'] != 'open':
                raise BudgetError('development_round_closed')
            if len(state['builds']) >= 6 or any(b['round_id'] == self.round_id and b['case_id'] == self.case_id for b in state['builds']):
                raise BudgetError('development_candidate_build_cap_exhausted')
            if self.shared._active_builds(state) or any(not r['settled'] for r in state['records']):
                raise BudgetError('development_active_operation')
            ident = uuid.uuid4().hex
            state['builds'].append({'id': ident, 'round_id': self.round_id, 'case_id': self.case_id,
                'kind': kind, 'identity': identity, 'candidate_sha256': data['candidate_sha256'],
                'environment_sha256': data['environment_sha256'], 'status': 'reserved', 'cleanup_confirmed': False})
            self.shared.store.write(state)
            return ident

    def _entry(self, state, attempt_id, expected):
        entry = next((b for b in state['builds'] if b['id'] == attempt_id
            and b['round_id'] == self.round_id and b['case_id'] == self.case_id), None)
        if entry is None or entry['status'] != expected:
            raise BudgetError('development_build_state_invalid')
        return entry

    def start(self, attempt_id):
        with self.shared.store.lock():
            state = self.shared._read()
            entry = self._entry(state, attempt_id, 'reserved')
            if any(not r['settled'] for r in state['records']):
                raise BudgetError('development_active_operation')
            entry['status'] = 'running'
            self.shared.store.write(state)

    def finish(self, attempt_id, status, *, release=True):
        if type(status) is not str or not status or status in ('reserved', 'running') or type(release) is not bool:
            raise ValueError('development_build_finish_invalid')
        with self.shared.store.lock():
            state = self.shared._read()
            entry = self._entry(state, attempt_id, 'running')
            entry.update(status=status, cleanup_confirmed=release)
            self.shared.store.write(state)

    def summary(self):
        with self.shared.store.lock():
            state = self.shared._read()
            return {'schema_version': 'agent-development-build-meter.1', 'development': True,
                'loop_id': self.shared.authority['loop_id'], 'round_id': self.round_id, 'case_id': self.case_id,
                'build_calls': len(state['builds']), 'max_build_calls': 6, 'max_concurrency': 1,
                'attempts': deepcopy(state['builds']),
                'round_attempts': [deepcopy(b) for b in state['builds'] if b['round_id'] == self.round_id],
                'active_or_uncertain': bool(self.shared._active_builds(state))}
