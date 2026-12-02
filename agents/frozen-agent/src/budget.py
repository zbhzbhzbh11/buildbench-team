"""Durable conservative reservations. Prices are CNY per million tokens.

Exclusive create locks fail closed on contention or an abandoned lock. Inspect
an abandoned lock before removing it; automatic stale-lock recovery could permit
two writers. No model or build calls occur here. Estimates are not invoices.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .common import BudgetError, atomic_write


DEFAULT_CASE_TOKEN_LIMIT = 480000
# Legacy import retained for callers; machine-sized integers are validation,
# not a repair-strategy ceiling. Actual runs use the explicitly persisted cap.
MAX_CASE_TOKEN_LIMIT = 2**63-1


STAGES = {"smoke": 6, "case1": 24, "case2": 24, "hello": 30}


def _decimal(value):
    if isinstance(value, bool):
        raise ValueError("invalid_budget_number")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("invalid_budget_number") from None
    if not result.is_finite() or result < 0:
        raise ValueError("invalid_budget_number")
    return result


def _reservation(input_bytes, max_output):
    if (type(input_bytes) is not int or input_bytes < 0 or type(max_output) is not int or not 1 <= max_output <= 16000):
        raise ValueError("invalid_request_reservation")
    # UTF-8 byte count is a conservative input bound, with fixed framing margin.
    return input_bytes + 512, max_output


def _usage(usage):
    if type(usage) is not dict:
        return None
    names = ("prompt_tokens", "completion_tokens") if "prompt_tokens" in usage else ("input_tokens", "output_tokens")
    counts = [usage.get(name) for name in names]
    if any(type(count) is not int or count < 0 for count in counts):
        return None
    result={"prompt_tokens": counts[0], "completion_tokens": counts[1]}
    cached=usage.get('cached_tokens')
    if type(cached) is int and 0<=cached<=counts[0]:result['cached_tokens']=cached
    return result


def _error(error):
    if error is None:
        return None
    code = getattr(error, "code", error if type(error) is str else "request_failed")
    # Do not persist untrusted exception text, server messages, or arbitrary data.
    safe = {"model_connection_error", "request_failed", "timeout", "cancelled", "output_incomplete",
            "invalid_response_envelope", "invalid_tool_parameters", "no_action", "budget_exhausted"}
    if code in safe:
        return code
    if isinstance(code, str) and code.startswith("model_http_") and len(code) == 14 and code[11:].isdigit():
        return code
    return "request_failed"


class _Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    @contextmanager
    def lock(self):
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError:
            raise BudgetError("budget_ledger_locked") from None
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                stream.write(str(os.getpid()))
                stream.flush()
                os.fsync(stream.fileno())
            if self.path.is_symlink():
                raise BudgetError("budget_state_link_rejected")
            yield
        finally:
            self.lock_path.unlink(missing_ok=True)

    def read(self):
        if not self.path.exists():
            return None
        try:
            def pairs(items):
                if len(items) != len({key for key, _ in items}):
                    raise ValueError()
                return dict(items)
            value = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=pairs,
                               parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            if type(value) is not dict:
                raise ValueError()
            return value
        except (OSError, ValueError, UnicodeError, RecursionError):
            raise BudgetError("budget_state_corrupt") from None

    def write(self, state):
        try:
            atomic_write(self.path, (json.dumps(state, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode("utf-8"))
        except (OSError, ValueError, TypeError):
            raise BudgetError("budget_state_write_failed") from None


class Ledger:
    def __init__(self, path, max_cny=10, max_attempts=90, provider_limits=None, *, cached_input_prices=None):
        self.cached_input_prices={k:_decimal(v) for k,v in (cached_input_prices or {}).items()}
        cny = None if max_cny is None else _decimal(max_cny)
        if (cny is not None and cny <= 0) or type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("global_budget_exceeds_hard_cap")
        limits = dict(provider_limits or {})
        if any(type(key) is not str or not key or type(limit) is not int or limit < 1 for key, limit in limits.items()):
            raise ValueError("invalid_provider_budget_limit")
        self.store = _Store(path)
        with self.store.lock():
            state = self.store.read()
            if state is None:
                state = {"schema_version": "1", "kind": "http_ledger", "limits": {
                    "max_cny": None if cny is None else str(cny), "max_attempts": max_attempts, "provider_limits": limits},
                    "provider_pricing": {}, "records": []}
            else:
                self._validate(state)
                # Finite configurations can only tighten. Explicit None opts
                # out of the monetary cap, preserving identity and all charges.
                previous = state["limits"]["max_cny"]
                if cny is None:
                    if previous is not None:
                        state.setdefault('cost_limit_changes', []).append({
                            'previous_max_cny': previous, 'new_max_cny': None,
                            'retained_records': len(state['records']),
                            'reason': 'explicit_uncapped_configuration'})
                    state["limits"]["max_cny"] = None
                else:
                    state["limits"]["max_cny"] = str(cny if previous is None else min(cny, _decimal(previous)))
                state["limits"]["max_attempts"] = min(max_attempts, state["limits"]["max_attempts"])
                for provider, limit in limits.items():
                    old = state["limits"]["provider_limits"].get(provider, state['limits']['max_attempts'])
                    state["limits"]["provider_limits"][provider] = min(limit, old)
            state.setdefault('ledger_id',uuid.uuid4().hex)
            self.store.write(state)

    @property
    def identity(self):
        with self.store.lock():return self._validate(self.store.read())['ledger_id']

    @staticmethod
    def _validate(state):
        try:
            limits = state["limits"]
            if (state["schema_version"] != "1" or state["kind"] != "http_ledger" or
                type(limits["max_attempts"]) is not int or limits["max_attempts"] < 1 or
                (limits["max_cny"] is not None and _decimal(limits["max_cny"]) <= 0) or type(limits["provider_limits"]) is not dict or
                any(type(v) is not int or v < 1 for v in limits["provider_limits"].values()) or
                type(state["provider_pricing"]) is not dict or type(state["records"]) is not list):
                raise ValueError()
            ids = set()
            for record in state["records"]:
                if (type(record) is not dict or not isinstance(record["id"], str) or record["id"] in ids or
                    type(record["provider"]) is not str or not record["provider"] or record["stage"] not in STAGES or
                    record["accounting"] not in ("reserved", "known", "unknown") or
                    type(record["settled"]) is not bool or record["provider"] not in state["provider_pricing"]):
                    raise ValueError()
                ids.add(record["id"])
                for key in ("input_price", "output_price", "reserved_cny", "charged_cny"):
                    _decimal(record[key])
                if 'cached_input_price' in record and _decimal(record['cached_input_price'])>_decimal(record['input_price']):
                    raise ValueError()
                if record["accounting"] == "known" and _usage(record["usage"]) is None:
                    raise ValueError()
                if record["accounting"] != "known" and record["usage"] is not None:
                    raise ValueError()
            return state
        except (KeyError, TypeError, ValueError, AttributeError):
            raise BudgetError("budget_state_corrupt") from None

    @staticmethod
    def _summary(state):
        providers = {}
        known, unknown = Decimal(0), Decimal(0)
        unknown_attempts = 0
        for record in state["records"]:
            provider = providers.setdefault(record["provider"], {"attempts": 0, **{stage: 0 for stage in STAGES}})
            provider["attempts"] += 1
            provider[record["stage"]] += 1
            if record["accounting"] == "known":
                known += _decimal(record["charged_cny"])
            else:
                unknown += _decimal(record["charged_cny"])
                unknown_attempts += 1
        total = known + unknown
        return {"attempts": len(state["records"]), "cost_cny": float(total), "known_cny": float(known),
                "unknown_reserved_cny": float(unknown), "unknown_attempts": unknown_attempts,
                "providers": providers, "limits": state["limits"],
                "budget_exhausted": len(state["records"]) >= state["limits"]["max_attempts"] or
                    (state["limits"]["max_cny"] is not None and total >= _decimal(state["limits"]["max_cny"])),
                "records": state["records"]}

    def reserve(self, provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis):
        if type(provider) is not str or not provider or stage not in STAGES or type(pricing_basis) is not str or not pricing_basis.strip():
            raise ValueError("invalid_reservation_identity")
        prompt, output = _reservation(input_bytes, max_output)
        price_in, price_out = _decimal(input_price), _decimal(output_price)
        estimated = (prompt * price_in + output * price_out) / 1000000
        pricing = {"input_price": str(price_in), "output_price": str(price_out), "pricing_basis": pricing_basis}
        if provider in self.cached_input_prices:
            cache=self.cached_input_prices[provider]
            if cache>price_in:raise ValueError('cached_price_exceeds_uncached')
            pricing['cached_input_price']=str(cache)
        with self.store.lock():
            state = self._validate(self.store.read() or {})
            summary = self._summary(state)
            limits = state["limits"]
            used = summary["providers"].get(provider, {"attempts": 0, **{name: 0 for name in STAGES}})
            cost = sum((_decimal(record["charged_cny"]) for record in state["records"]), Decimal(0))
            if (summary["attempts"] >= limits["max_attempts"] or used["attempts"] >= limits["provider_limits"].get(provider, limits['max_attempts']) or
                (limits["max_cny"] is not None and
                 (cost >= _decimal(limits["max_cny"]) or cost + estimated > _decimal(limits["max_cny"])))):
                raise BudgetError("http_budget_exhausted")
            existing = state["provider_pricing"].get(provider)
            if existing is not None and existing != pricing:
                raise BudgetError("provider_pricing_changed")
            state["provider_pricing"][provider] = pricing
            attempt = uuid.uuid4().hex
            state["records"].append({"id": attempt, "provider": provider, "stage": stage,
                "input_bytes": input_bytes, "reserved_input_tokens": prompt, "max_output": output,
                **pricing, "reserved_cny": str(estimated), "charged_cny": str(estimated),
                "accounting": "reserved", "settled": False, "usage": None, "error": None})
            self.store.write(state)
            return attempt

    def preview(self, provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis):
        """Read-only preflight. It never records or consumes an HTTP attempt."""
        return self._preview(provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis)

    def preview_pair(self, provider, stage, input_bytes, max_output, finish_bytes, finish_output,
                     input_price, output_price, pricing_basis):
        """Price two individually bounded requests without reserving either."""
        return self._preview(provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis,
                             finish=(finish_bytes, finish_output))

    def _preview(self, provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis, *, finish=None):
        if type(provider) is not str or not provider or stage not in STAGES or type(pricing_basis) is not str or not pricing_basis.strip():
            raise ValueError('invalid_reservation_identity')
        prompt, output = _reservation(input_bytes, max_output)
        if finish is not None:
            finish_prompt, finish_output = _reservation(*finish)
            prompt += finish_prompt
            output += finish_output
        price_in, price_out = _decimal(input_price), _decimal(output_price)
        estimated = (prompt*price_in+output*price_out)/1000000
        pricing = {'input_price': str(price_in), 'output_price': str(price_out), 'pricing_basis': pricing_basis}
        if provider in self.cached_input_prices:
            cache=self.cached_input_prices[provider]
            if cache>price_in:raise ValueError('cached_price_exceeds_uncached')
            pricing['cached_input_price']=str(cache)
        with self.store.lock():
            state = self._validate(self.store.read() or {})
            summary = self._summary(state)
            limits = state['limits']
            used = summary['providers'].get(provider, {'attempts': 0, **{s: 0 for s in STAGES}})
            cost = sum((_decimal(r['charged_cny']) for r in state['records']), Decimal(0))
            code = None
            if summary['attempts'] >= limits['max_attempts']:
                code = 'global_http_limit_exhausted'
            elif used['attempts'] >= limits['provider_limits'].get(provider, limits['max_attempts']):
                code = 'provider_http_limit_exhausted'
            elif limits['max_cny'] is not None and cost >= _decimal(limits['max_cny']):
                code = 'cost_budget_exhausted'
            elif limits['max_cny'] is not None and cost+estimated > _decimal(limits['max_cny']):
                code = 'next_request_cost_reservation_insufficient'
            elif provider in state['provider_pricing'] and state['provider_pricing'][provider] != pricing:
                code = 'provider_pricing_changed'
            return {'fits': code is None, 'code': code, 'reserved_cny': float(estimated),
                    'remaining_cny': None if limits['max_cny'] is None else float(max(Decimal(0),_decimal(limits['max_cny'])-cost))}

    def cancel_unsent(self, attempt_id):
        with self.store.lock():
            state = self._validate(self.store.read() or {})
            record = next((r for r in state['records'] if r['id'] == attempt_id), None)
            if record is None or record['settled']:
                raise BudgetError('unknown_or_settled_attempt')
            state['records'].remove(record)
            self.store.write(state)

    def settle(self, attempt_id, usage=None, error=None):
        with self.store.lock():
            state = self._validate(self.store.read() or {})
            record = next((record for record in state["records"] if record["id"] == attempt_id), None)
            if record is None or record["settled"]:
                raise BudgetError("unknown_or_settled_attempt")
            counts = _usage(usage)
            record["settled"], record["error"] = True, _error(error)
            if counts is None:
                record["accounting"] = "unknown"
            else:
                record["usage"], record["accounting"] = counts, "known"
                cached=counts.get('cached_tokens',0) if 'cached_input_price' in record else 0
                cost = ((counts["prompt_tokens"]-cached) * _decimal(record["input_price"]) +
                        cached*_decimal(record.get('cached_input_price',record['input_price'])) +
                        counts["completion_tokens"] * _decimal(record["output_price"])) / 1000000
                record["charged_cny"] = str(cost)
            self.store.write(state)
            return deepcopy(record)

    def summary(self):
        with self.store.lock():
            return self._summary(self._validate(self.store.read() or {}))


class CaseBudget:
    def __init__(self, seconds=600, token_limit=DEFAULT_CASE_TOKEN_LIMIT, max_calls=None, *, state_path=None,
                 clock=time.monotonic, wall_clock=time.time):
        if (type(seconds) not in (int, float) or not 0 < seconds < float('inf') or type(token_limit) is not int or
            not 1 <= token_limit <= MAX_CASE_TOKEN_LIMIT or (max_calls is not None and (type(max_calls) is not int or max_calls < 1))):
            raise ValueError("invalid_case_budget")
        self.store = _Store(state_path) if state_path is not None else None
        if self.store:
            # Wall time binds the durable deadline across processes. Within this
            # process, elapsed time must survive NTP/WSL wall-clock adjustments.
            wall_anchor, mono_anchor = wall_clock(), clock()
            self.clock = lambda: wall_anchor + (clock() - mono_anchor)
        else:
            self.clock = clock
        now = self.clock()
        initial = {"schema_version": "1", "kind": "case_budget", "budget_id":uuid.uuid4().hex,"started": now, "last_seen": now,
                   "deadline": now + seconds, "seconds": seconds, "token_limit": token_limit,
                   "max_calls": max_calls, "records": []}
        if self.store:
            with self.store.lock():
                state = self.store.read()
                if state is None:
                    state = initial
                else:
                    self._validate(state)
                    if now < state["last_seen"]:
                        raise BudgetError("case_clock_moved_backwards")
                    state["last_seen"] = now
                    state["token_limit"] = min(token_limit, state["token_limit"])
                    state["seconds"] = min(seconds, state["seconds"])
                    state["deadline"] = min(state["deadline"], state["started"] + seconds)
                    if max_calls is not None:
                        state["max_calls"] = min(max_calls, state["max_calls"] or max_calls)
                state.setdefault('budget_id',uuid.uuid4().hex)
                self.store.write(state)
        else:
            self.state = initial

    @property
    def identity(self):
        with self._state() as state:return state['budget_id']

    @staticmethod
    def _validate(state):
        try:
            if (state["schema_version"] != "1" or state["kind"] != "case_budget" or type(state["records"]) is not list or
                type(state["token_limit"]) is not int or not 1 <= state["token_limit"] <= MAX_CASE_TOKEN_LIMIT or
                not 0 < state["seconds"] < float('inf') or state["deadline"] > state["started"] + state['seconds']):
                raise ValueError()
            for key in ("started", "last_seen", "deadline"):
                _decimal(state[key])
            ids = set()
            for record in state["records"]:
                if (type(record["id"]) is not str or record["id"] in ids or type(record["charged_tokens"]) is not int or
                    record["charged_tokens"] < 0 or type(record["settled"]) is not bool):
                    raise ValueError()
                ids.add(record["id"])
            return state
        except (KeyError, TypeError, ValueError):
            raise BudgetError("case_budget_state_corrupt") from None

    @contextmanager
    def _state(self, write=False):
        if self.store:
            with self.store.lock():
                state = self._validate(self.store.read() or {})
                yield state
                if write:
                    self.store.write(state)
        else:
            yield self.state

    def _observe(self, state):
        now = self.clock()
        if now < state["last_seen"]:
            raise BudgetError("case_clock_moved_backwards")
        state["last_seen"] = now
        return now

    def _check(self, state):
        now = self._observe(state)
        if now >= state["deadline"]:
            raise BudgetError("time_budget_exhausted")

    def remaining(self):
        with self._state(write=True) as state:
            now = self._observe(state)
            return max(0, state["deadline"] - now)

    def check(self):
        with self._state(write=True) as state:
            self._check(state)
            if sum(record["charged_tokens"] for record in state["records"]) >= state["token_limit"]:
                raise BudgetError("token_budget_exhausted")

    def preview(self, input_bytes, max_output):
        prompt, output = _reservation(input_bytes, max_output)
        with self._state(write=True) as state:
            self._check(state)
            used = sum(r['charged_tokens'] for r in state['records'])
            code = None
            if state['max_calls'] is not None and len(state['records']) >= state['max_calls']:
                code = 'case_http_limit_exhausted'
            elif used >= state['token_limit']:
                code = 'token_budget_exhausted'
            elif used+prompt+output > state['token_limit']:
                code = 'next_request_reservation_insufficient'
            return {'fits': code is None, 'code': code, 'reserved_input_tokens': prompt,
                    'reserved_tokens': prompt+output, 'remaining_tokens': max(0,state['token_limit']-used)}

    def cancel_unsent(self, attempt_id):
        with self._state(write=True) as state:
            self._observe(state)
            record = next((r for r in state['records'] if r['id'] == attempt_id), None)
            if record is None or record['settled']:
                raise BudgetError('unknown_or_settled_attempt')
            state['records'].remove(record)

    def reserve(self, input_bytes, max_output):
        prompt, output = _reservation(input_bytes, max_output)
        reserved = prompt + output
        with self._state(write=True) as state:
            self._check(state)
            used = sum(record["charged_tokens"] for record in state["records"])
            if state['max_calls'] is not None and len(state['records']) >= state['max_calls']:
                raise BudgetError('case_http_limit_exhausted')
            if used >= state['token_limit']:
                raise BudgetError("token_budget_exhausted")
            if used + reserved > state['token_limit']:
                raise BudgetError('next_request_reservation_insufficient')
            attempt = uuid.uuid4().hex
            state["records"].append({"id": attempt, "reserved_tokens": reserved, "charged_tokens": reserved,
                                     "settled": False, "usage": None, "error": None})
        return attempt

    def settle(self, attempt_id, usage=None, error=None):
        with self._state(write=True) as state:
            # Accounting is still recorded after the deadline. Persist the
            # monotonic high-water mark so restart cannot refund elapsed time.
            self._observe(state)
            record = next((record for record in state["records"] if record["id"] == attempt_id), None)
            if record is None or record["settled"]:
                raise BudgetError("unknown_or_settled_attempt")
            counts = _usage(usage)
            record["settled"], record["error"] = True, _error(error)
            if counts is not None:
                record["usage"] = counts
                record["charged_tokens"] = counts["prompt_tokens"] + counts["completion_tokens"]
            return deepcopy(record)

    def summary(self):
        with self._state(write=True) as state:
            now = self._observe(state)
            known = sum(r['charged_tokens'] for r in state['records'] if r['usage'] is not None)
            unknown = sum(r['charged_tokens'] for r in state['records'] if r['usage'] is None)
            return {"attempts": len(state["records"]), "charged_tokens": known+unknown,
                    'known_actual_tokens': known, 'unknown_reserved_tokens': unknown,
                    'remaining_tokens': max(0,state['token_limit']-known-unknown),
                    'max_calls': state['max_calls'],
                    "token_limit": state["token_limit"], "deadline": state["deadline"],
                    "remaining_seconds": max(0, state["deadline"] - now), "records": deepcopy(state["records"])}

    @property
    def calls(self):
        return self.summary()["attempts"]

    @property
    def charged_tokens(self):
        return self.summary()["charged_tokens"]
