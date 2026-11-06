"""Offline direct-delivery rescue tests using real wire serialization and ledgers."""

import json
import os
import unittest
from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch

from src.budget import BudgetError, CaseBudget, Ledger
from src.case_loader import Workspace
from src.common import AgentError, digest
from src.evidence_context import EvidenceContext
from src.hypothesis_ledger import HypothesisLedger
from src.inquiry_state import InquiryState
from src.providers import Provider, TransportError
from src.runtime_config import RuntimeConfig
from src.source_tools import SourceTools
from src.tests import test_direct_controller as fixture


class JointDeliveryProjectionTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def reads(self, count):
        actions = []
        for index in range(count):
            name = f'bulk{index}.txt'
            self.file.with_name(name).write_text(
                f'Synthetic evidence {index}\n' + chr(65 + index) * 8000 + '\n',
                encoding='utf-8',
            )
            actions.append({'action': 'read_file', 'path': 'input/' + name})
        actions.append({'action': 'read_file', 'path': 'input/value.c'})
        return actions

    def run_direct(self, actions, *, enabled, tokens, context_bytes, calls=12,
                   clock=lambda: 0, seconds=1200, direct=True, output_cap=1024, **options):
        budget = CaseBudget(seconds=seconds, max_calls=calls, token_limit=tokens, clock=clock)
        with patch('src.direct_controller.time.monotonic', side_effect=clock):
            return self.run_script(
                actions, case_budget_override=budget, direct_delivery=direct, max_output=output_cap,
                context_bytes=context_bytes, joint_delivery_projection=enabled, **options,
            )

    @staticmethod
    def tools(body):
        return [tool['name'] for tool in json.loads(body)['tools']]

    def checkpoint(self):
        return json.loads((self.root / 'output/runtime/checkpoint.json').read_bytes())

    def assert_finish_rollback(self, previous):
        current = self.checkpoint()
        self.assertIs(current['state'].pop('closing_delivery'), True)
        self.assertEqual(current['state'], previous['state'])
        self.assertEqual(current['history_sha256'], previous['history_sha256'])

    def assert_exact_dispatch(self, report, provider, ledger):
        records = json.loads((self.root / 'output/ledger.json').read_bytes())['records']
        sent = [request for request in report['requests'] if request['sent']]
        self.assertEqual(len(sent), len(provider.bodies))
        self.assertEqual(len(records), len(provider.bodies))
        self.assertEqual(report['case_budget']['attempts'], len(provider.bodies))
        self.assertEqual(ledger.summary()['attempts'], len(provider.bodies))
        for request, wire, record in zip(sent, provider.bodies, records):
            self.assertEqual(request['body_sha256'], digest(wire))
            self.assertEqual(request['body_bytes'], len(wire))
            self.assertEqual(request['reserved_tokens'], len(wire) + 512 + request['max_output'])
            self.assertEqual(record['input_bytes'], len(wire))
            self.assertEqual(record['max_output'], request['max_output'])
            history = json.loads(wire)['input']
            self.assertCountEqual(
                [x['call_id'] for x in history if x.get('type') == 'function_call'],
                [x['call_id'] for x in history if x.get('type') == 'function_call_output'],
            )

    def test_joint_pressure_rescues_normal_request_without_legacy_projection(self):
        report, provider, ledger = self.run_direct(
            [self.reads(3), {'action': 'finish'}],
            enabled=True, tokens=61000, context_bytes=40000,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(len(provider.bodies), 2)
        self.assertIn('apply_edits', self.tools(provider.bodies[1]))
        self.assertFalse(report['requests'][1]['finish_capacity']['close'])
        self.assertIn('versioned_projection', provider.bodies[1].decode())

    def test_tighter_projection_can_rescue_after_existing_ordinary_projection(self):
        projected = []
        original = EvidenceContext.project

        def record(context, limit, recent, *args, **kwargs):
            projected.append((limit, recent))
            return original(context, limit, recent, *args, **kwargs)

        with patch.object(EvidenceContext, 'project', record):
            report, provider, ledger = self.run_direct(
                [self.reads(1), {'action': 'finish'}],
                enabled=True, tokens=47000, context_bytes=18000,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(projected.count((18000, 2)), 2)
        self.assertTrue(any(limit < 18000 for limit, _ in projected))
        self.assertIn('apply_edits', self.tools(provider.bodies[1]))

    def test_all_rescue_tiers_miss_and_original_finish_wire_is_used(self):
        actions = [self.reads(3), {'action': 'finish'}]
        _, original, _ = self.run_direct(actions, enabled=False, tokens=40000, context_bytes=60000)
        self.assertEqual(self.tools(original.bodies[1]), ['finish'])
        previous = self.checkpoint()
        self.setUp()
        report, provider, ledger = self.run_direct(
            [self.reads(3), {'action': 'finish'}],
            enabled=True, tokens=40000, context_bytes=60000,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(provider.bodies, original.bodies)
        self.assertTrue(report['requests'][1]['finish_capacity']['close'])
        trials = report['requests'][1]['joint_delivery_projection']['trials']
        self.assertEqual([(row['history_limit'], row['recent_groups']) for row in trials],
                         [(60000, 2), (36000, 1), (18000, 0)])
        self.assertFalse(report['requests'][1]['joint_delivery_projection']['adopted'])
        self.assert_finish_rollback(previous)

    def test_joint_fee_pressure_alone_can_rescue_without_extra_cost_records(self):
        _, original, _ = self.run_direct(
            [self.reads(3), {'action': 'finish'}], enabled=False,
            tokens=120000, context_bytes=40000, input_price=17,
        )
        self.assertEqual(self.tools(original.bodies[1]), ['finish'])
        self.setUp()
        report, provider, ledger = self.run_direct(
            [self.reads(3), {'action': 'finish'}], enabled=True,
            tokens=120000, context_bytes=40000, input_price=17,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertIn('apply_edits', self.tools(provider.bodies[1]))
        rescue = report['requests'][1]['joint_delivery_projection']
        self.assertGreater(rescue['original_capacity']['joint_remaining_tokens'], 0)
        self.assertEqual(rescue['original_capacity']['joint_cost_code'],
                         'next_request_cost_reservation_insufficient')
        self.assertIsNone(rescue['trials'][-1]['joint_cost_code'])

    def test_full_normal_output_and_finish_output_are_separate_priced_reservations(self):
        report, provider, ledger = self.run_direct(
            [{'action': 'finish'}], enabled=True, tokens=120000, context_bytes=120000,
            output_cap=16000,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(report['termination']['code'], 'finish')
        self.assertEqual(len(provider.bodies), 1)
        self.assertIn('apply_edits', self.tools(provider.bodies[0]))
        request = report['requests'][0]
        self.assertEqual(request['max_output'], 16000)
        self.assertFalse(request['finish_capacity']['close'])

    def test_pair_fee_is_exact_at_the_cap_and_creates_no_attempt(self):
        path = self.root / 'output/pair-ledger.json'
        normal_bytes, finish_bytes = 49999, 15999
        exact_fee = Decimal('0.304284')
        args = ('deepseek', 'case1', normal_bytes, 16000, finish_bytes, 1024,
                2, 10, 'synthetic conservative ceiling')
        for cap, expected in ((exact_fee, None),
                              (exact_fee - Decimal('0.000001'), 'next_request_cost_reservation_insufficient')):
            with self.subTest(cap=cap):
                ledger = Ledger(path, max_cny=cap)
                original = path.read_bytes()
                pair = ledger.preview_pair(*args)
                self.assertEqual(pair['code'], expected)
                self.assertIs(pair['fits'], expected is None)
                self.assertEqual(Decimal(str(pair['reserved_cny'])), exact_fee)
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(ledger.summary()['attempts'], 0)
        ledger = Ledger(path, max_cny=exact_fee)
        with self.assertRaisesRegex(ValueError, 'invalid_request_reservation'):
            ledger.preview_pair('deepseek', 'case1', normal_bytes, 16001, finish_bytes, 1024,
                                2, 10, 'synthetic conservative ceiling')

    def test_original_joint_fit_preserves_the_wire_and_skips_all_tiers(self):
        actions = [self.reads(3), {'action': 'finish'}]
        original_report, original, _ = self.run_direct(
            actions, enabled=False, tokens=120000, context_bytes=60000,
        )
        self.assertNotIn('joint_delivery_projection', original_report)
        self.assertNotIn('joint_delivery_projection', self.checkpoint())
        self.setUp()
        with patch.object(EvidenceContext, 'project',
                          side_effect=AssertionError('No projection is needed')):
            report, provider, ledger = self.run_direct(
                [self.reads(3), {'action': 'finish'}],
                enabled=True, tokens=120000, context_bytes=60000,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(provider.bodies, original.bodies)
        self.assertFalse(report['requests'][1]['finish_capacity']['close'])

    def test_final_call_and_locked_finish_have_no_rescue_projections(self):
        cases = (
            (2, [self.reads(3), {'action': 'finish'}], {}, 2),
            (12, [self.reads(1)[-1]] * 3 + [{'action': 'finish'}],
             {'repeated_action_limit': 1}, 4),
        )
        for calls, actions, options, count in cases:
            with self.subTest(calls=calls):
                with patch.object(EvidenceContext, 'project',
                                  side_effect=AssertionError('Finish is already locked')):
                    report, provider, ledger = self.run_direct(
                        actions, enabled=True, tokens=120000, context_bytes=120000,
                        calls=calls, **options,
                    )
                self.assert_exact_dispatch(report, provider, ledger)
                self.assertEqual(len(provider.bodies), count)
                self.assertEqual(self.tools(provider.bodies[-1]), ['finish'])
                self.setUp()

    def test_deadline_floor_never_projects_or_creates_another_reservation(self):
        time = [0]
        read = self.reads(1)[-1]

        def last_read(_history):
            time[0] = 1196
            return read

        with patch.object(EvidenceContext, 'project',
                          side_effect=AssertionError('Deadline forbids projection')):
            report, provider, ledger = self.run_direct(
                [last_read], enabled=True, tokens=120000, context_bytes=120000, clock=lambda: time[0],
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(len(provider.bodies), 1)
        self.assertEqual(report['termination']['code'], 'finalization_time_reserved')

    def test_tight_measured_time_uses_original_finish_with_no_rescue_trials(self):
        time = [0]
        reads = self.reads(3)

        def slow_read(_history):
            time[0] = 23
            return reads

        with patch.object(EvidenceContext, 'project',
                          side_effect=AssertionError('Measured time is too short for rescue')):
            report, provider, ledger = self.run_direct(
                [slow_read, {'action': 'finish'}], enabled=True, tokens=61000, context_bytes=40000,
                clock=lambda: time[0], seconds=30,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(self.tools(provider.bodies[1]), ['finish'])
        trace = report['requests'][1]['joint_delivery_projection']
        self.assertEqual(trace['reason'], 'insufficient_time')
        self.assertEqual(trace['trials'], [])

    def test_non_direct_controller_does_not_attempt_joint_rescue(self):
        with patch.object(EvidenceContext, 'project',
                          side_effect=AssertionError('Only direct delivery can use joint rescue')):
            report, provider, ledger = self.run_direct(
                [{'action': 'finish'}], enabled=True, tokens=120000, context_bytes=120000, direct=False,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertIn('apply_edits', self.tools(provider.bodies[0]))
        self.assertNotIn('joint_delivery_projection', report['requests'][0])

    def test_joint_rescue_cannot_bypass_global_attempt_or_minimum_finish_budget(self):
        original_init = Ledger.__init__

        def one_attempt(ledger, *args, **kwargs):
            return original_init(ledger, *args, max_attempts=1, **kwargs)

        with patch.object(Ledger, '__init__', one_attempt):
            report, provider, ledger = self.run_direct(
                [self.reads(1)[-1]], enabled=True, tokens=120000, context_bytes=120000,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(len(provider.bodies), 1)
        self.assertEqual(report['termination']['code'], 'global_http_limit_exhausted')
        self.assertFalse(report['requests'][-1].get('joint_delivery_projection', {}).get('trials'))
        self.setUp()
        report, provider, ledger = self.run_direct(
            [], enabled=True, tokens=10, context_bytes=120000,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(provider.bodies, [])
        self.assertEqual(report['termination']['code'], 'next_request_reservation_insufficient')

    def test_rechecks_joint_fit_after_visibility_changes_the_serialized_wire(self):
        _, old, _ = self.run_direct(
            [self.reads(3), {'action': 'finish'}], enabled=False, tokens=61000, context_bytes=40000,
        )
        self.assertEqual(self.tools(old.bodies[1]), ['finish'])
        previous = self.checkpoint()
        self.setUp()
        packet = HypothesisLedger.packet
        prepare = Provider.prepare
        padded_scopes = set()
        padded_wire = []

        def larger_packet(hypotheses):
            result = packet(hypotheses)
            if any(row['kind'] == 'source' and not row['visible']
                   for row in hypotheses.inquiry.evidence.values()):
                result['synthetic_visibility_payload'] = '界' * 30000
            return result

        def observe_body(provider, *args, **kwargs):
            body = prepare(provider, *args, **kwargs)
            if b'synthetic_visibility_payload' in body:
                padded_wire.append(len(body))
                padded_scopes.add(tuple(self.tools(body)) == ('finish',))
            return body

        with patch.object(HypothesisLedger, 'packet', larger_packet), \
                patch.object(Provider, 'prepare', observe_body):
            report, provider, ledger = self.run_direct(
                [self.reads(3), {'action': 'finish'}],
                enabled=True, tokens=61000, context_bytes=40000,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(padded_scopes, {False, True})
        self.assertTrue(all(size > 61000 for size in padded_wire))
        self.assertEqual(provider.bodies, old.bodies)
        self.assert_finish_rollback(previous)

    def test_joint_preflight_rechecks_capacity_before_committing_the_trial(self):
        _, old, _ = self.run_direct(
            [self.reads(3), {'action': 'finish'}], enabled=False, tokens=61000, context_bytes=40000,
        )
        previous = self.checkpoint()
        self.setUp()
        preview = Ledger.preview_pair
        seen = set()

        def changed_capacity(ledger, provider, stage, normal_bytes, normal_output,
                             finish_bytes, finish_output, *pricing):
            signature = (normal_bytes, normal_output, finish_bytes, finish_output)
            result = preview(ledger, provider, stage, *signature, *pricing)
            if result['code'] or ledger.summary()['attempts'] != 1:
                return result
            if signature in seen:
                return {**result, 'fits': False, 'code': 'next_request_cost_reservation_insufficient'}
            seen.add(signature)
            return result

        with patch.object(Ledger, 'preview_pair', changed_capacity):
            report, provider, ledger = self.run_direct(
                [self.reads(3), {'action': 'finish'}],
                enabled=True, tokens=61000, context_bytes=40000,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(provider.bodies, old.bodies)
        trace = report['requests'][1]['joint_delivery_projection']
        self.assertEqual(trace['reason'], 'final_capacity_changed')
        self.assertFalse(trace['adopted'])
        self.assertFalse(trace['sent'])
        self.assert_finish_rollback(previous)

    def test_global_reservation_race_never_sends_or_publishes_staged_visibility(self):
        reserve = Ledger.reserve

        def exhausted_by_other_request(ledger, *args, **kwargs):
            if ledger.summary()['attempts'] == 1:
                raise BudgetError('global_http_limit_exhausted')
            return reserve(ledger, *args, **kwargs)

        with patch.object(Ledger, 'reserve', exhausted_by_other_request):
            report, provider, ledger = self.run_direct(
                [self.reads(3)], enabled=True, tokens=61000, context_bytes=40000,
            )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(len(provider.bodies), 1)
        self.assertFalse(report['requests'][1]['sent'])
        self.assertFalse(report['requests'][1]['joint_delivery_projection']['sent'])
        self.assertEqual(report['termination']['code'], 'global_http_limit_exhausted')
        state = self.checkpoint()['state']
        self.assertEqual(state['context']['rebuilds'], 0)
        source_rows = [row for row in state['inquiry']['evidence'].values() if row['kind'] == 'source']
        self.assertTrue(source_rows)
        self.assertTrue(all(row['visible'] for row in source_rows))

    def test_adopted_visibility_can_authorize_one_normal_atomic_transaction(self):
        self.file.write_bytes(b'int value = 1;\nint other = 7;\n')
        version = digest(self.file.read_bytes())
        changes = self.edit(version=version)
        changes['edits'].append({
            **changes['edits'][0], 'old_text': 'other = 7', 'new_text': 'other = 8',
        })
        report, provider, ledger = self.run_direct(
            [self.reads(3), changes, {'action': 'finish'}], enabled=True,
            tokens=61000, context_bytes=40000, calls=3, decision_evidence_selection=True,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertIn('apply_edits', self.tools(provider.bodies[1]))
        self.assertEqual(self.tools(provider.bodies[2]), ['finish'])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\nint other = 8;\n')
        self.assertEqual(report['candidate']['modified_paths'], ['input/value.c'])
        successful = [row for row in report['tool_results'] if row['tool'] == 'apply_edits' and row['ok']]
        self.assertEqual(len(successful), 1)
        self.assertTrue(successful[0]['transaction_id'])
        selection = report['requests'][1]['decision_selection']['projection_trials']
        self.assertTrue(selection)
        self.assertTrue(all(row['fallback_reason'] == 'no_hypotheses' for row in selection))
        self.assertTrue(all(not row['references'] for row in selection))

    def test_adopted_projection_revokes_edit_authority_for_omitted_raw_source(self):
        reads = self.reads(3)
        hidden = self.file.with_name('bulk0.txt')
        raw = b'int previously_seen = 1;\n' + hidden.read_bytes()
        hidden.write_bytes(raw)
        edit = self.edit(version=digest(raw))
        edit['edits'][0].update(path='input/bulk0.txt', old_text='previously_seen = 1',
                               new_text='previously_seen = 2')
        report, provider, ledger = self.run_direct(
            [reads, edit, {'action': 'finish'}], enabled=True,
            tokens=61000, context_bytes=40000, calls=3,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertIn('apply_edits', self.tools(provider.bodies[1]))
        self.assertNotIn(b'previously_seen', provider.bodies[1])
        first = next(row for row in report['tool_results'] if row.get('path') == 'input/bulk0.txt')
        self.assertIn('previously_seen', first['content'])
        refused = next(row for row in report['tool_results'] if row['tool'] == 'apply_edits')
        self.assertFalse(refused['ok'])
        self.assertEqual(hidden.read_bytes(), raw)
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_redacted_native_output_cannot_authorize_undisplayed_raw_text(self):
        from src.direct_controller import stage_delivery_projection

        path = 'input/value.c'
        raw_text = 'fixture-token' + '\\' * (400 - len('fixture-token'))
        self.file.write_text(raw_text, encoding='utf-8')
        self.file.with_name('filler.txt').write_text('filler ' * 600, encoding='utf-8')
        tools = SourceTools(Workspace.load(self.root, development=False), self.root / 'output/source-state')
        tools.recover()
        receipt = {'ok': True, **tools.read_file(path)}
        filler = tools.read_file('input/filler.txt')
        context = EvidenceContext({})
        context.observe('read_file', receipt)
        context.observe('read_file', filler)
        context.append_group([
            {'type': 'function_call', 'call_id': 'redacted', 'name': 'read_file',
             'arguments': json.dumps({'path': path})},
            {'type': 'function_call_output', 'call_id': 'redacted',
             'output': json.dumps({**receipt, 'content': '[REDACTED]'})},
        ], [receipt])
        inquiry = InquiryState(log_sha256='a' * 64)
        evidence_id = inquiry.observe('read_file', {'path': path}, receipt)['evidence_ids'][0]

        _, recorded_visibility, _ = deepcopy(context).project(3200, 2)
        self.assertTrue(any(row['path'] == path and row['content'] == raw_text
                            for row in recorded_visibility))
        staged = stage_delivery_projection(
            context, tools, inquiry, HypothesisLedger(inquiry), set(), {}, 3200, 2,
        )
        wire_output = next(row for row in staged['history'] if row.get('type') == 'function_call_output')
        self.assertEqual(json.loads(wire_output['output'])['content'], '[REDACTED]')
        source_evidence = json.loads(staged['history'][0]['content'])['source_evidence']
        self.assertTrue(source_evidence)
        self.assertNotIn(path, {row['path'] for row in source_evidence})
        self.assertEqual(context.sources[(path, receipt['sha256'])], [(0, raw_text)])
        self.assertTrue(inquiry.evidence[evidence_id]['visible'])
        self.assertNotIn(path, staged['observed'])
        self.assertFalse(staged['evidence'][evidence_id]['visible'])

    def test_decision_selector_does_not_fabricate_focus_for_a_hypothesis(self):
        (self.root / 'input/initial-build.log').write_text(
            'src/value.c:1: error: invalid constant\n'
            '#MISSING: 1.0# missing_first@Base\n'
            '#MISSING: 1.0# missing_second@Base\n', encoding='utf-8',
        )

        def record(history):
            receipts = [json.loads(item['output']) for item in history
                        if item.get('type') == 'function_call_output']
            return {
                'action': 'record_hypothesis', 'claim': 'Constant may affect target build',
                'status': 'investigating', 'explanation': 'Uncertain, exploratory evidence',
                'support_ids': receipts[-1]['evidence_ids'],
            }

        report, provider, ledger = self.run_direct(
            [self.reads(3), record, {'action': 'finish'}], enabled=True,
            tokens=68000, context_bytes=40000, decision_evidence_selection=True,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertIsNone(report['inquiry']['focus'])
        self.assertIn('apply_edits', self.tools(provider.bodies[2]))
        request = report['requests'][2]
        self.assertTrue(request['joint_delivery_projection']['adopted'])
        selection = request['decision_selection']['projection_trials'][-1]
        self.assertEqual(selection['hypotheses_total'], 1)
        self.assertTrue(selection['references'])
        self.assertEqual(selection['fallback_reason'], 'no_active_association')
        self.assertEqual(selection['active_hypothesis_ids'], [])
        self.assertEqual(selection['priority_raw_bytes'], 0)
        self.assertEqual(selection['index_bytes'], 0)

    def test_unknown_provider_usage_holds_only_real_reservations(self):
        report, provider, ledger = self.run_direct(
            [self.reads(3), TransportError('model_http_401', 'authentication', False)],
            enabled=True, tokens=61000, context_bytes=40000,
        )
        self.assert_exact_dispatch(report, provider, ledger)
        self.assertEqual(len(provider.bodies), 2)
        self.assertIn('apply_edits', self.tools(provider.bodies[1]))
        self.assertEqual(report['termination']['code'], 'model_http_401')
        self.assertEqual(report['case_budget']['unknown_reserved_tokens'],
                         report['requests'][1]['reserved_tokens'])

    def test_resume_cannot_cross_the_joint_projection_switch(self):
        for old, new in ((False, True), (True, False)):
            with self.subTest(old=old, new=new):
                options = {'tokens': 120000, 'context_bytes': 60000}
                self.run_direct([{'action': 'finish'}], enabled=old, **options)
                with self.assertRaisesRegex(AgentError, 'checkpoint'):
                    self.run_direct([], enabled=new, resume=True, **options)
                self.setUp()

    def test_runtime_config_defaults_off_and_accepts_only_zero_and_one(self):
        token = self.root / 'token'
        token.write_text('synthetic-platform-token', encoding='utf-8')
        environment = {'BB_MODEL_BASE_URL': 'http://127.0.0.1:12345/v1',
                       'BB_MODEL_NAME': 'platform-alias', 'BB_MODEL_TOKEN_FILE': str(token)}
        for value, expected in ((None, False), ('0', False), ('1', True)):
            with self.subTest(value=value), patch.dict(os.environ, environment, clear=True):
                if value is not None:
                    os.environ['BB_AGENT_JOINT_DELIVERY_PROJECTION'] = value
                self.assertIs(RuntimeConfig.from_env().joint_delivery_projection, expected)
        for value in ('', 'true', '2', ' 1'):
            with self.subTest(value=value), patch.dict(os.environ, environment, clear=True):
                os.environ['BB_AGENT_JOINT_DELIVERY_PROJECTION'] = value
                with self.assertRaisesRegex(AgentError, 'joint_delivery_projection'):
                    RuntimeConfig.from_env()

    def test_formal_entrypoint_forwards_the_opt_in_only_when_enabled(self):
        from src.main import _run_main

        token = self.root / 'token'
        token.write_text('synthetic-platform-token', encoding='utf-8')
        environment = {'BB_WORKSPACE': str(self.root), 'BB_MODEL_BASE_URL': 'http://127.0.0.1:12345/v1',
                       'BB_MODEL_NAME': 'platform-alias', 'BB_MODEL_TOKEN_FILE': str(token)}
        for value in ('0', '1'):
            with self.subTest(value=value), patch.dict(os.environ, environment, clear=True):
                os.environ['BB_AGENT_JOINT_DELIVERY_PROJECTION'] = value
                with patch('src.main.run', return_value={'termination': {'kind': 'model_finished'}}) as run, \
                        patch.object(Provider, 'complete_prepared', side_effect=AssertionError('Offline test')), \
                        patch('subprocess.Popen', side_effect=AssertionError('No build execution')):
                    self.assertEqual(_run_main(RuntimeConfig.from_env()), 0)
                self.assertIs(run.call_args.kwargs['direct_delivery'], True)
                if value == '1':
                    self.assertIs(run.call_args.kwargs['joint_delivery_projection'], True)
                else:
                    self.assertNotIn('joint_delivery_projection', run.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
