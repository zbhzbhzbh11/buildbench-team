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


STAGES = {"smoke": 6, "case1": 12, "case2": 12, "hello": 30}
_DEFAULT_LIMITS = object()


def _http_cap(value, ceiling):
    return value is None or type(value) is int and 1 <= value <= ceiling


def _cap_intersection(first, second):
    return second if first is None else first if second is None else min(first, second)


def _provider_cap(limits, provider):
    values = limits['provider_limits']
    return None if values is None else values.get(provider, 30)


def _stage_cap(limits, stage):
    values = limits.get('stage_limits', STAGES)
    return None if values is None else values.get(stage, STAGES[stage])


def _cap_reached(used, limit):
    return limit is not None and used >= limit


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
    return {"prompt_tokens": counts[0], "completion_tokens": counts[1]}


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
    def __init__(self, path, max_cny=10, max_attempts=90, provider_limits=_DEFAULT_LIMITS,
                 stage_limits=_DEFAULT_LIMITS):
        cny = _decimal(max_cny)
        if not 0 < cny <= 10 or not _http_cap(max_attempts, 90):
            raise ValueError("global_budget_exceeds_hard_cap")
        limits = {} if provider_limits is _DEFAULT_LIMITS else deepcopy(provider_limits)
        if limits is not None and (type(limits) is not dict or
                any(type(key) is not str or not key or not _http_cap(limit,30) for key,limit in limits.items())):
            raise ValueError("invalid_provider_budget_limit")
        if stage_limits is not _DEFAULT_LIMITS and stage_limits is not None and (type(stage_limits) is not dict or
                any(stage not in STAGES or not _http_cap(limit,STAGES[stage]) for stage,limit in stage_limits.items())):
            raise ValueError('invalid_stage_budget_limit')
        self.store = _Store(path)
        with self.store.lock():
            state = self.store.read()
            if state is None:
                state = {"schema_version": "1", "kind": "http_ledger", "limits": {
                    "max_cny": str(cny), "max_attempts": max_attempts, "provider_limits": limits},
                    "provider_pricing": {}, "records": []}
                if stage_limits is not _DEFAULT_LIMITS:
                    state['limits']['stage_limits'] = deepcopy(stage_limits)
            else:
                self._validate(state)
                # A restart can tighten a cap; it cannot loosen an existing cap.
                state["limits"]["max_cny"] = str(min(cny, _decimal(state["limits"]["max_cny"])))
                state["limits"]["max_attempts"] = _cap_intersection(max_attempts, state["limits"]["max_attempts"])
                if limits is not None:
                    old_limits = state['limits']['provider_limits']
                    providers = set(limits) | set(old_limits or {})
                    state['limits']['provider_limits'] = {provider:_cap_intersection(
                        _provider_cap(state['limits'],provider), limits.get(provider,30)) for provider in providers}
                if stage_limits is not _DEFAULT_LIMITS and stage_limits is not None:
                    old_stages = state['limits'].get('stage_limits',STAGES)
                    stages = set(stage_limits) | set(old_stages or {})
                    state['limits']['stage_limits'] = {stage:_cap_intersection(
                        _stage_cap(state['limits'],stage),stage_limits.get(stage,STAGES[stage])) for stage in stages}
            self.store.write(state)

    @staticmethod
    def _validate(state):
        try:
            limits = state["limits"]
            if (state["schema_version"] != "1" or state["kind"] != "http_ledger" or
                not _http_cap(limits['max_attempts'],90) or not 0 < _decimal(limits['max_cny']) <= 10 or
                limits['provider_limits'] is not None and (type(limits['provider_limits']) is not dict or
                    any(type(k) is not str or not k or not _http_cap(v,30) for k,v in limits['provider_limits'].items())) or
                'stage_limits' in limits and limits['stage_limits'] is not None and (type(limits['stage_limits']) is not dict or
                    any(k not in STAGES or not _http_cap(v,STAGES[k]) for k,v in limits['stage_limits'].items())) or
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
                "budget_exhausted": _cap_reached(len(state['records']),state['limits']['max_attempts']) or total >= _decimal(state["limits"]["max_cny"]),
                "records": state["records"]}

    def reserve(self, provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis):
        if type(provider) is not str or not provider or stage not in STAGES or type(pricing_basis) is not str or not pricing_basis.strip():
            raise ValueError("invalid_reservation_identity")
        prompt, output = _reservation(input_bytes, max_output)
        price_in, price_out = _decimal(input_price), _decimal(output_price)
        estimated = (prompt * price_in + output * price_out) / 1000000
        pricing = {"input_price": str(price_in), "output_price": str(price_out), "pricing_basis": pricing_basis}
        with self.store.lock():
            state = self._validate(self.store.read() or {})
            summary = self._summary(state)
            limits = state["limits"]
            used = summary["providers"].get(provider, {"attempts": 0, **{name: 0 for name in STAGES}})
            cost = sum((_decimal(record["charged_cny"]) for record in state["records"]), Decimal(0))
            if (_cap_reached(summary['attempts'],limits['max_attempts']) or _cap_reached(used['attempts'],_provider_cap(limits,provider)) or
                _cap_reached(used[stage],_stage_cap(limits,stage)) or cost >= _decimal(limits["max_cny"]) or cost + estimated > _decimal(limits["max_cny"])):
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
        if type(provider) is not str or not provider or stage not in STAGES or type(pricing_basis) is not str or not pricing_basis.strip():
            raise ValueError('invalid_reservation_identity')
        prompt, output = _reservation(input_bytes, max_output)
        price_in, price_out = _decimal(input_price), _decimal(output_price)
        estimated = (prompt*price_in+output*price_out)/1000000
        pricing = {'input_price': str(price_in), 'output_price': str(price_out), 'pricing_basis': pricing_basis}
        with self.store.lock():
            state = self._validate(self.store.read() or {})
            summary = self._summary(state)
            limits = state['limits']
            used = summary['providers'].get(provider, {'attempts': 0, **{s: 0 for s in STAGES}})
            cost = sum((_decimal(r['charged_cny']) for r in state['records']), Decimal(0))
            code = None
            if _cap_reached(summary['attempts'],limits['max_attempts']):
                code = 'global_http_limit_exhausted'
            elif _cap_reached(used['attempts'],_provider_cap(limits,provider)):
                code = 'provider_http_limit_exhausted'
            elif _cap_reached(used[stage],_stage_cap(limits,stage)):
                code = 'stage_http_limit_exhausted'
            elif cost >= _decimal(limits['max_cny']):
                code = 'cost_budget_exhausted'
            elif cost+estimated > _decimal(limits['max_cny']):
                code = 'next_request_cost_reservation_insufficient'
            elif provider in state['provider_pricing'] and state['provider_pricing'][provider] != pricing:
                code = 'provider_pricing_changed'
            return {'fits': code is None, 'code': code, 'reserved_cny': float(estimated),
                    'remaining_cny': float(max(Decimal(0),_decimal(limits['max_cny'])-cost))}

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
                cost = (counts["prompt_tokens"] * _decimal(record["input_price"]) +
                        counts["completion_tokens"] * _decimal(record["output_price"])) / 1000000
                record["charged_cny"] = str(cost)
            self.store.write(state)
            return deepcopy(record)

    def summary(self):
        with self.store.lock():
            return self._summary(self._validate(self.store.read() or {}))


class CaseBudget:
    def __init__(self, seconds=600, token_limit=80000, max_calls=None, *, state_path=None,
                 clock=time.monotonic, wall_clock=time.time):
        if (type(seconds) not in (int, float) or not 0 < seconds <= 600 or type(token_limit) is not int or
            not 1 <= token_limit <= 80000 or (max_calls is not None and (type(max_calls) is not int or max_calls < 1))):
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
        initial = {"schema_version": "1", "kind": "case_budget", "started": now, "last_seen": now,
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
                self.store.write(state)
        else:
            self.state = initial

    @staticmethod
    def _validate(state):
        try:
            if (state["schema_version"] != "1" or state["kind"] != "case_budget" or type(state["records"]) is not list or
                type(state["token_limit"]) is not int or not 1 <= state["token_limit"] <= 80000 or
                state['max_calls'] is not None and (type(state['max_calls']) is not int or state['max_calls'] < 1) or
                not 0 < state["seconds"] <= 600 or state["deadline"] > state["started"] + 600):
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
            if used + reserved > state["token_limit"] or (state["max_calls"] is not None and len(state["records"]) >= state["max_calls"]):
                raise BudgetError("token_budget_exhausted")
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
