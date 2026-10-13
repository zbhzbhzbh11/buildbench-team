"""Independent authorized development budget; no HTTP or builds occur here.

The old smoke adapter is reused only for reservation accounting and two-ledger
transactions. Its state, identity, caps and historical records are never opened
for writing. Exclusive intent and immutable round bindings prevent reseeding.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import uuid

from src.budget import Ledger, STAGES, _Store, _decimal, _reservation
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
            if (state['kind'] != 'agent_development_loop' or type(state['rounds']) is not dict
                    or type(state['builds']) is not list or len(state['builds']) > 6):
                raise ValueError()
            # Reuse the old adapter's complete mechanical record validation.
            # Development stage and per-partition caps are checked below first;
            # normalization here does not change stored records or allowances.
            compatible = deepcopy(state)
            compatible['kind'] = 'shared_smoke_loop'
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
                expected_keys.update(entry['partition_ids'])
            if expected_keys != set(state['generations']):
                raise ValueError()
            for partition, entry in state['generations'].items():
                index = entry['case_index']
                if (type(index) is not int or not 0 <= index <= 3
                        or entry['round_id'] not in state['rounds']
                        or partition != f"{entry['round_id']}:{'smoke' if index == 0 else 'case' + str(index)}"
                        or entry['kind'] != ('smoke' if index == 0 else 'case')
                        or entry['case_id'] != (None if index == 0 else self.authority['case_ids'][index - 1])
                        or entry['max_http'] != (6 if index == 0 else 12)
                        or entry['max_attempts'] != entry['max_http']
                        or entry['max_cny'] != ('3' if index == 0 else '1')):
                    raise ValueError()
                compatible['generations'][partition]['max_attempts'] = min(6, entry['max_attempts'])
            for record in state['records']:
                entry = state['generations'][record['generation']]
                if record['stage'] != ('smoke' if entry['kind'] == 'smoke' else 'case1'):
                    raise ValueError()
            for record in compatible['records']:
                record['stage'] = 'smoke'
            SharedLoopBudget._validate(self, compatible)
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

    def _assert_documents(self, state, skip_round=None):
        _, authority_sha = _document(self.authority_path)
        intent, _ = _document(self.intent_path)
        _, history_sha = _document(self.authority['history_evidence']['path'])
        if authority_sha != self.authority_sha256 or intent != self.intent or history_sha != self.identity['history_sha256']:
            raise BudgetError('development_authority_or_intent_changed')
        for round_id, entry in state['rounds'].items():
            if round_id == skip_round:
                continue
            contract, contract_sha = _document(entry['contract_path'])
            if (contract_sha != entry['contract_sha256']
                    or any(contract.get(key) != entry.get(key) for key in ('root', 'native_root', 'agent', 'host_commit', 'result_path'))
                    or set(contract.get('partitions', {})) != set(entry['partition_ids'])):
                raise BudgetError('development_round_contract_changed')
            for key, definition in contract['partitions'].items():
                expected = {**definition, 'local_path': str(_absolute(definition['local_path'])),
                    'max_attempts': definition['max_http']}
                if state['generations'][key] != expected:
                    raise BudgetError('development_partition_binding_changed')
            if entry['status'] == 'closed':
                self._check_result(state, round_id, entry['result_status'], entry['result_sha256'])

    def _read(self, skip_round=None):
        state = self._validate(self.store.read() or {})
        self._assert_documents(state, skip_round)
        self._assert_local(state)
        return state

    def _summary(self, state):
        summary = SharedLoopBudget._summary(self, state)
        tokens = summary['known_input_tokens'] + summary['known_output_tokens']
        summary.update(known_actual_tokens=tokens, history_totals=deepcopy(HISTORY),
            unknown_reserved_tokens=sum(r['reserved_input_tokens'] + r['max_output'] for r in state['records']
                if r['accounting'] not in ('known', 'cancelled')),
            authorization_limits=deepcopy(LIMITS),
            rounds=deepcopy(state['rounds']), partitions=deepcopy(state['generations']),
            build_calls=len(state['builds']), build_attempts=deepcopy(state['builds']),
            active_or_uncertain=bool(self._active_builds(state)),
            history_plus_loop={'http': HISTORY['http'] + summary['actual_http'],
                'known_tokens': HISTORY['known_tokens'] + tokens,
                'full_builds': HISTORY['full_builds'] + len(state['builds']),
                'cost_cny': str(_decimal(HISTORY['cost_cny']) + sum(
                    (_decimal(record['charged_cny']) for record in state['records']), Decimal(0)))})
        return summary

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
        outer = SharedLoopBudget._preview(self, state, estimated)
        group = [record for record in state['records'] if record['accounting'] != 'cancelled'
            and state['generations'][record['generation']]['round_id'] == entry['round_id']
            and state['generations'][record['generation']]['kind'] == entry['kind']]
        cap, cost_cap = (6, Decimal(3)) if entry['kind'] == 'smoke' else (36, Decimal(3))
        remaining = max(Decimal(0), cost_cap - sum((_decimal(r['charged_cny']) for r in group), Decimal(0)))
        outer['remaining_cny'] = min(outer['remaining_cny'], float(remaining))
        if state['rounds'][entry['round_id']]['status'] != 'open':
            outer.update(fits=False, code='development_round_closed')
        elif self._active_builds(state):
            outer.update(fits=False, code='development_build_active_or_uncertain')
        elif len(group) >= cap:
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
                        or entry['max_http'] != (6 if index == 0 else 12)
                        or entry['max_cny'] != ('3' if index == 0 else '1')):
                    raise ValueError()
                entry['local_path'] = str(_absolute(entry['local_path']))
                entry['max_attempts'] = entry['max_http']
        except (KeyError, TypeError, ValueError):
            raise BudgetError('development_round_contract_invalid') from None
        with self.store.lock():
            state = self._read(skip_round=round_id)
            previous = state['rounds'].get(round_id)
            definition = {'contract_path': str(contract_path), 'contract_sha256': contract_sha,
                'root': contract['root'], 'native_root': contract['native_root'], 'agent': contract['agent'],
                'result_path': contract['result_path'], 'host_commit': contract['host_commit'],
                'partition_ids': list(entries), 'status': 'open', 'result_sha256': None}
            preceding = [(key, value) for key, value in state['rounds'].items() if key != round_id]
            if preceding:
                last_id, last = preceding[-1]
                if (contract['prior_round_id'] != last_id or round_id <= last_id or last['status'] != 'closed'
                        or last['agent']['version'] == contract['agent']['version']
                        or last['agent']['commit'] == contract['agent']['commit']):
                    raise BudgetError('development_new_round_not_closed_or_changed')
            elif contract['prior_round_id'] is not None:
                raise BudgetError('development_prior_round_changed')
            if previous:
                if previous == definition:
                    return deepcopy(previous)
                used = any(r['generation'] in previous['partition_ids'] and r['sent'] for r in state['records'])
                used |= any(b['round_id'] == round_id for b in state['builds'])
                if (used or previous['status'] != 'open'
                        or any(not r['settled'] for r in state['records'])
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
            group_cap = 6 if entry['kind'] == 'smoke' else 36
            calls = max(0, min(60-len(active), group_cap-len(group), entry['max_http']-local['attempts']))
            total = sum((_decimal(r['charged_cny']) for r in active), Decimal(0))
            group_cost = sum((_decimal(r['charged_cny']) for r in group), Decimal(0))
            local_cost = sum((_decimal(r['charged_cny']) for r in local['records']), Decimal(0))
            cost = max(Decimal(0), min(Decimal(30)-total, Decimal(3)-group_cost, _decimal(entry['max_cny'])-local_cost))
            summary['global_limits'] = deepcopy(summary['limits'])
            summary['limits'].update(max_attempts=len(active)+calls, max_cny=str(total+cost),
                provider_limits={'deepseek': len(active)+calls})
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
