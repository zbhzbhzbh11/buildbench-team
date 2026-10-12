"""External, shared budget for a serial DeepSeek smoke repair loop.

The formal Agent's Ledger remains unchanged and applies its own <=6 HTTP/3 CNY
per-generation cap. This adapter additionally applies the authorized 60 HTTP /
30 CNY loop cap. Historic accounting is an immutable reference, never a fresh
allowance. Reservations survive restart; no abandoned lock or partially written
two-ledger transaction is repaired automatically. Prices are conservative CNY
per million tokens, not invoices.

The actual HTTP opener MUST call ``mark_sent`` immediately before attempting the
network operation. Controller cancellation can then refund only unsent requests.
This module sends no requests and performs no target builds.
"""
from __future__ import annotations

import re
import uuid
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from src.budget import Ledger, STAGES, _Store, _decimal, _reservation, _usage
from src.common import BudgetError


def _sha(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def _cost(prompt, output):
    return (Decimal(prompt) * 2 + Decimal(output) * 8) / 1000000


class SharedLoopBudget:
    def __init__(self, path, *, loop_id, history_sha256, history_totals,
                 provider_identity, pricing_basis, create=False, max_http=60,
                 max_cny=30):
        if (type(loop_id) is not str or not loop_id.strip() or not _sha(history_sha256)
                or not _sha(provider_identity) or type(pricing_basis) is not str
                or not pricing_basis.strip() or type(max_http) is not int
                or not 1 <= max_http <= 60 or _decimal(max_cny) > 30
                or type(history_totals) is not dict
                or set(history_totals) != {'http', 'builds', 'cost_cny'}
                or any(type(history_totals[k]) is not int or history_totals[k] < 0
                       for k in ('http', 'builds'))):
            raise ValueError('invalid_loop_identity_or_cap')
        _decimal(history_totals['cost_cny'])
        self.identity = dict(loop_id=loop_id, history_sha256=history_sha256,
            history_totals=deepcopy(history_totals), provider_identity=provider_identity,
            pricing={'input_price': '2', 'output_price': '8', 'pricing_basis': pricing_basis})
        self.limits = {'max_attempts': max_http, 'max_cny': str(_decimal(max_cny)),
            'per_smoke_http': 6, 'per_smoke_cny': '3'}
        self.store = _Store(path)
        with self.store.lock():
            state = self.store.read()
            if create:
                if state is not None:
                    raise BudgetError('loop_budget_already_exists')
                self.store.write({'schema_version': '1', 'kind': 'shared_smoke_loop',
                    'identity': self.identity, 'limits': self.limits, 'generations': {}, 'records': []})
            elif state is None:
                raise BudgetError('loop_budget_missing')
            else:
                self._validate(state)
                self._assert_local(state)

    def _validate(self, state):
        try:
            if (state['schema_version'] != '1' or state['kind'] != 'shared_smoke_loop'
                    or state['identity'] != self.identity or state['limits'] != self.limits
                    or type(state['records']) is not list or type(state['generations']) is not dict):
                raise ValueError()
            paths, ids, pairs = set(), set(), set()
            for generation, entry in state['generations'].items():
                if (type(generation) is not str or not generation.strip() or type(entry) is not dict
                        or type(entry['local_path']) is not str or not Path(entry['local_path']).is_absolute()
                        or entry['local_path'] in paths or type(entry['max_attempts']) is not int
                        or not 1 <= entry['max_attempts'] <= 6 or _decimal(entry['max_cny']) > 3):
                    raise ValueError()
                paths.add(entry['local_path'])
            for r in state['records']:
                if (type(r) is not dict or type(r['id']) is not str or r['id'] in ids
                        or r['generation'] not in state['generations'] or r['provider'] != 'deepseek'
                        or r['stage'] != 'smoke' or type(r['sent']) is not bool
                        or type(r['settled']) is not bool
                        or r['accounting'] not in ('reserved', 'known', 'unknown', 'cancelled')
                        or {k: r[k] for k in self.identity['pricing']} != self.identity['pricing']):
                    raise ValueError()
                ids.add(r['id'])
                if r['local_id'] is not None:
                    if type(r['local_id']) is not str or (r['generation'], r['local_id']) in pairs:
                        raise ValueError()
                    pairs.add((r['generation'], r['local_id']))
                prompt, output = _reservation(r['input_bytes'], r['max_output'])
                if r['reserved_input_tokens'] != prompt or _decimal(r['reserved_cny']) != _cost(prompt, output):
                    raise ValueError()
                counts = _usage(r['usage'])
                expected = (_cost(counts['prompt_tokens'], counts['completion_tokens'])
                    if r['accounting'] == 'known' and counts else _decimal(r['reserved_cny']))
                if r['accounting'] == 'cancelled':
                    expected = Decimal(0)
                if (_decimal(r['charged_cny']) != expected
                        or (r['accounting'] == 'known' and counts is None)
                        or (r['accounting'] != 'known' and r['usage'] is not None)
                        or r['settled'] != (r['accounting'] != 'reserved')
                        or (r['sent'] and (not _sha(r['body_sha256']) or r['local_id'] is None))
                        or (not r['sent'] and r['body_sha256'] is not None)
                        or (r['accounting'] in ('known', 'unknown') and not r['sent'])
                        or (r['accounting'] == 'cancelled' and r['sent'])):
                    raise ValueError()
            return state
        except (KeyError, TypeError, ValueError, AttributeError):
            raise BudgetError('loop_budget_identity_or_state_invalid') from None

    @staticmethod
    def _assert_local(state):
        """A missing local ledger or any incomplete two-file write is a hard stop."""
        for generation, entry in state['generations'].items():
            store = _Store(entry['local_path'])
            with store.lock():
                local = Ledger._validate(store.read() or {})
            limits = local['limits']
            if (limits['max_attempts'] != entry['max_attempts'] or limits['max_cny'] != entry['max_cny']
                    or limits['provider_limits'] != {'deepseek': entry['max_attempts']}):
                raise BudgetError('loop_local_limits_changed')
            outer = {r['local_id']: r for r in state['records']
                if r['generation'] == generation and r['accounting'] != 'cancelled'}
            actual = {r['id']: r for r in local['records']}
            if None in outer or set(outer) != set(actual):
                raise BudgetError('loop_local_records_mismatch')
            for ident, expected in outer.items():
                if any(actual[ident][key] != expected[key] for key in actual[ident] if key != 'id'):
                    raise BudgetError('loop_local_accounting_mismatch')

    def _read(self):
        state = self._validate(self.store.read() or {})
        self._assert_local(state)
        return state

    def _summary(self, state):
        active = [r for r in state['records'] if r['accounting'] != 'cancelled']
        known = sum((_decimal(r['charged_cny']) for r in active if r['accounting'] == 'known'), Decimal(0))
        unknown = sum((_decimal(r['charged_cny']) for r in active if r['accounting'] != 'known'), Decimal(0))
        prompt = sum(r['usage']['prompt_tokens'] for r in active if r['usage'] is not None)
        output = sum(r['usage']['completion_tokens'] for r in active if r['usage'] is not None)
        sent = sum(r['sent'] for r in active)
        total = known + unknown
        history = self.identity['history_totals']
        return {'attempts': len(active), 'actual_http': sent, 'cost_cny': float(total),
            'known_cny': float(known), 'unknown_reserved_cny': float(unknown),
            'unknown_attempts': sum(r['accounting'] != 'known' for r in active),
            'unsettled_attempts': sum(not r['settled'] for r in active),
            'known_input_tokens': prompt, 'known_output_tokens': output,
            'limits': deepcopy(state['limits']), 'identity': deepcopy(self.identity),
            'history_totals': deepcopy(history), 'history_plus_loop': {
                'http': history['http'] + sent, 'builds': history['builds'],
                'cost_cny': str(_decimal(history['cost_cny']) + total)},
            'budget_exhausted': len(active) >= self.limits['max_attempts'] or total >= _decimal(self.limits['max_cny']),
            'records': deepcopy(state['records'])}

    def summary(self):
        with self.store.lock():
            return self._summary(self._read())

    def _args(self, provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis):
        prompt, output = _reservation(input_bytes, max_output)
        if (provider != 'deepseek' or stage != 'smoke' or
                {'input_price': str(_decimal(input_price)), 'output_price': str(_decimal(output_price)),
                 'pricing_basis': pricing_basis} != self.identity['pricing']):
            raise BudgetError('loop_provider_stage_or_pricing_changed')
        return prompt, output, _cost(prompt, output)

    def _preview(self, state, estimated):
        summary = self._summary(state)
        # Floats are only presentation. Send decisions keep exact Decimal cost.
        spent = sum((_decimal(r['charged_cny']) for r in state['records']), Decimal(0))
        remaining = max(Decimal(0), _decimal(self.limits['max_cny']) - spent)
        code = None
        if summary['unsettled_attempts']:
            code = 'loop_unsettled_request'
        elif summary['attempts'] >= self.limits['max_attempts']:
            code = 'global_http_limit_exhausted'
        elif estimated > remaining:
            code = 'next_request_cost_reservation_insufficient'
        elif remaining == 0:
            code = 'cost_budget_exhausted'
        return {'fits': code is None, 'code': code, 'reserved_cny': float(estimated), 'remaining_cny': float(remaining)}

    def preview(self, *args):
        _, _, estimated = self._args(*args)
        with self.store.lock():
            return self._preview(self._read(), estimated)


class SmokeLedgerAdapter:
    """Controller Ledger interface combining a local formal and shared outer cap."""
    def __init__(self, shared, local, generation):
        if not isinstance(shared, SharedLoopBudget) or not isinstance(local, Ledger):
            raise TypeError('loop_adapter_requires_formal_ledger')
        self.shared, self.local, self.generation = shared, local, generation
        local_path = str(local.store.path.resolve())
        with shared.store.lock():
            state = shared._read()
            summary = local.summary()
            limits = summary['limits']
            if (type(generation) is not str or not generation.strip() or limits['max_attempts'] > 6
                    or _decimal(limits['max_cny']) > 3
                    or limits['provider_limits'] != {'deepseek': limits['max_attempts']}):
                raise BudgetError('loop_local_cap_invalid')
            entry = {'local_path': local_path, 'max_attempts': limits['max_attempts'], 'max_cny': limits['max_cny']}
            previous = state['generations'].get(generation)
            if previous is not None:
                if previous != entry:
                    raise BudgetError('loop_generation_identity_changed')
            else:
                if summary['records'] or any(not r['settled'] for r in state['records']):
                    raise BudgetError('loop_new_generation_not_closed')
                if any(x['local_path'] == local_path for x in state['generations'].values()):
                    raise BudgetError('loop_local_path_reused')
                state['generations'][generation] = entry
                shared.store.write(state)

    def preview(self, *args):
        outer = self.shared.preview(*args)
        local = self.local.preview(*args)
        result = dict(outer)
        result['remaining_cny'] = min(outer['remaining_cny'], local['remaining_cny'])
        if outer['fits'] and not local['fits']:
            result.update(fits=False, code=local['code'])
        return result

    def reserve(self, *args):
        prompt, output, estimated = self.shared._args(*args)
        with self.shared.store.lock():
            state = self.shared._read()
            preview = self.shared._preview(state, estimated)
            if not preview['fits']:
                raise BudgetError(preview['code'])
            local = self.local.preview(*args)
            if not local['fits']:
                raise BudgetError(local['code'])
            # Durable intent precedes the local reservation. A crash at either
            # write leaves an explicit mismatch and prevents further sends.
            record = {'id': uuid.uuid4().hex, 'local_id': None, 'generation': self.generation,
                'provider': args[0], 'stage': args[1], 'input_bytes': args[2],
                'reserved_input_tokens': prompt, 'max_output': output,
                **self.shared.identity['pricing'], 'reserved_cny': str(estimated), 'charged_cny': str(estimated),
                'accounting': 'reserved', 'settled': False, 'sent': False,
                'usage': None, 'error': None, 'body_sha256': None}
            state['records'].append(record)
            self.shared.store.write(state)
            record['local_id'] = self.local.reserve(*args)
            self.shared.store.write(state)
            return record['local_id']

    def _record(self, state, ident):
        record = next((r for r in state['records'] if r['generation'] == self.generation
            and r['local_id'] == ident), None)
        if record is None or record['settled']:
            raise BudgetError('loop_unknown_or_settled_attempt')
        return record

    def mark_sent(self, attempt_id=None, *, body_sha256, input_bytes):
        if not _sha(body_sha256) or type(input_bytes) is not int or input_bytes < 0:
            raise ValueError('invalid_wire_request_identity')
        with self.shared.store.lock():
            state = self.shared._read()
            if attempt_id is None:
                pending = [r for r in state['records'] if r['generation'] == self.generation and not r['settled']]
                if len(pending) != 1:
                    raise BudgetError('loop_request_identity_ambiguous')
                attempt_id = pending[0]['local_id']
            record = self._record(state, attempt_id)
            if record['sent'] or record['input_bytes'] != input_bytes:
                raise BudgetError('loop_wire_request_mismatch')
            record.update(sent=True, body_sha256=body_sha256)
            self.shared.store.write(state)
            return attempt_id

    def cancel_unsent(self, attempt_id):
        with self.shared.store.lock():
            state = self.shared._read()
            record = self._record(state, attempt_id)
            if record['sent']:
                raise BudgetError('loop_sent_request_cannot_be_cancelled')
            self.local.cancel_unsent(attempt_id)
            record.update(accounting='cancelled', settled=True, charged_cny='0')
            self.shared.store.write(state)

    def settle(self, attempt_id, usage=None, error=None):
        with self.shared.store.lock():
            state = self.shared._read()
            record = self._record(state, attempt_id)
            if not record['sent']:
                raise BudgetError('loop_unsent_request_cannot_be_settled')
            receipt = self.local.settle(attempt_id, usage, error)
            for key in ('settled', 'error', 'usage', 'accounting', 'charged_cny'):
                record[key] = deepcopy(receipt[key])
            self.shared.store.write(state)
            return deepcopy(record)

    def summary(self):
        with self.shared.store.lock():
            state = self.shared._read()
            outer = self.shared._summary(state)
            local = self.local.summary()
            # Stage count is local; otherwise six old smokes would consume every
            # fresh generation's formal smoke allowance. Provider/global counts
            # remain shared, giving controller the actual remaining loop calls.
            provider = {'attempts': outer['attempts'], **{stage: 0 for stage in STAGES}}
            provider['smoke'] = local['providers'].get('deepseek', {}).get('smoke', 0)
            outer['providers'] = {'deepseek': provider}
            outer['limits']['provider_limits'] = {'deepseek': self.shared.limits['max_attempts']}
            outer['local_budget'] = local
            outer['generation'] = self.generation
            outer['budget_exhausted'] |= local['budget_exhausted']
            return outer
