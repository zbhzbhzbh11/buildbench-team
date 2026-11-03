"""Regression coverage for source discovery and finish capacity before first edit."""
import json
import unittest
from copy import deepcopy

from src.budget import CaseBudget
from src.common import AgentError, digest
from src.controller import SYSTEM
from src.repair_workflow import RepairWorkflow
from src.tests import test_reservation_recovery as reservation_fixture


class FirstRepairRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = reservation_fixture.ReservationRecoveryTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def context(self):
        context = self.fixture.context()
        path = 'input/debian/example.symbols'
        version = digest(b' symbol@Base 1.0\n')
        context.sync({path: version})
        context.observe('list_files', {}, {'ok': True, 'files': [{'path': path, 'sha256': version}]})
        return context

    def test_first_source_recovery_supplies_valid_call_without_registering_gap(self):
        context = self.context()
        workflow = RepairWorkflow()
        workflow.transition('diagnose', 'Read checkpoint reached')
        with self.assertRaises(AgentError) as refused:
            workflow.guard({'action': 'read_file', 'path': 'input/debian/example.symbols',
                            'evidence': {'gap_id': 'invented', 'reason': 'Inspect symbols'}}, context)
        self.assertEqual(str(refused.exception), 'active_gap_required')
        recovery = refused.exception.refusal['evidence_recovery']
        self.assertTrue(recovery.get('next_read_calls'), 'Refusal must contain an executable recovery call')
        self.assertEqual(workflow.gaps, [], 'Suggested questions must not register evidence')
        call = recovery['next_read_calls'][0]
        self.assertEqual(call['path'], 'input/debian/example.symbols')
        workflow.guard(call, context)  # Validated by the real existing gap and read-window checks.
        self.assertEqual(len(workflow.gaps), 1)
        self.assertEqual(context.sources, {})

    def test_finish_context_drops_large_originals_without_losing_limitations_or_audit(self):
        context = self.context()
        text = 'int value = 1;\n' * 2500
        version = digest(text.encode())
        path = 'input/main.c'
        context.sync({path: version})
        context.observe('read_file', {}, {'ok': True, 'path': path, 'sha256': version,
                         'offset': 0, 'content': text, 'total': len(text)})
        context.diagnosis.update(status='stale_after_source_change',
            candidate_plan={'changes': [{'path': path, 'old_text': text}]})
        context.candidate['modified_paths'] = [path]
        context.workflow['schema_correction'] = {'field': 'diagnosis.stage', 'error_code': 'unknown_diagnosis_stage'}
        audit = deepcopy(context.audit)
        state = context.state()
        history, detail = context.rebuild(0, {'remaining_calls': 1, 'allowed_tools': ['finish']})
        facts = json.loads(history[0]['content'])
        self.assertLess(len(json.dumps(history).encode()), 8000)
        self.assertEqual(facts['candidate']['modified_paths'], [path])
        self.assertIn('stale_diagnosis', facts['final_call']['limitations'])
        self.assertIn('unresolved_diagnosis_schema', facts['final_call']['limitations'])
        self.assertIn('target_build_unverified', facts['final_call']['limitations'])
        self.assertEqual(detail['model_visible_source_ranges'], {})
        self.assertEqual(facts['observed_evidence_summary']['source_paths'], [path])
        self.assertEqual(context.audit, audit)
        self.assertEqual(context.state(), state)
        with self.assertRaises(AgentError):
            context.require_visible_edit([{'kind': 'edit', 'path': path, 'expected_sha256': version,
                                         'old_text': 'int value = 1;', 'new_text': 'int value = 2;'}])

    def test_remaining_budget_can_read_source_when_compact_finish_fits(self):
        context = self.context()
        context.initial['failure_summary']['candidates'][0]['text'] += ' diagnostic context' * 200
        context.diagnosis['supporting_evidence'] = ['Repeated diagnostic context ' * 100]
        plan = self.fixture.plan(context, CaseBudget(token_limit=43590), SYSTEM)
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.metrics['finalize_reason'], 'Keep source reads available when normal plus compact finish fits')
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
        self.assertEqual(self.fixture.ledger.summary()['attempts'], 0)

    def test_compaction_keeps_log_named_source_ahead_of_metadata_and_unrelated_files(self):
        context = self.context()
        paths = {f'input/.pc/cache-{n}': digest(str(n).encode()) for n in range(25)}
        paths['input/debian/example.symbols'] = digest(b' symbol@Base 1.0\n')
        context.sync(paths)
        context.observe('list_files', {}, {'ok': True, 'files': [
            {'path':path, 'sha256':version} for path,version in paths.items()]})
        context.observe('read_log_window', {}, {'ok': True, 'kind': 'log', 'line_start':2,
            'text':'2: generated symbols differ from debian/example.symbols\n'})
        history, _ = context.rebuild(2, {'remaining_tokens': 50000})
        facts = json.loads(history[0]['content'])
        self.assertIn('input/debian/example.symbols', facts['discovered_file_paths'])
        workflow = RepairWorkflow()
        self.assertEqual(workflow.known_first_source_targets(context)[0]['path'], 'input/debian/example.symbols')
        self.assertEqual(context.sources, {}, 'A location hint must not count as source evidence')

    def test_large_native_source_group_is_compacted_before_capacity_finish(self):
        context = self.context()
        text = 'int observed = 1;\n' * 480
        path = 'input/main.c'
        version = digest(text.encode())
        context.sync({path: version})
        receipt = {'ok': True, 'path': path, 'sha256': version, 'offset': 0,
                   'content': text, 'total': len(text), 'complete': True}
        context.observe('read_file', {}, receipt)
        provider = self.fixture.provider
        batch = provider.parse({'choices': [{'finish_reason': 'tool_calls', 'message': {
            'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'source_read', 'type': 'function', 'function': {
                    'name': 'read_file', 'arguments': json.dumps({'path': path})}}]}}]})
        context.append(provider, batch, [receipt], [receipt])
        audit = deepcopy(context.audit)
        budget = CaseBudget(token_limit=50000)
        plan = self.fixture.plan(context, budget, SYSTEM)
        self.assertIsNone(plan.code)
        self.assertIsNone(plan.metrics['finalize_reason'])
        self.assertEqual(plan.metrics['level'], 2)
        self.assertTrue(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
        self.assertEqual(context.audit, audit)
        self.assertEqual((budget.calls, self.fixture.ledger.summary()['attempts']), (0, 0))
        self.assertEqual(plan.body, provider.prepare(SYSTEM, plan.history, plan.max_output))

    def test_observed_gap_log_and_source_survive_compaction_until_judgment(self):
        context = self.context()
        path = 'input/main.c'
        content = '/* padding */\n' * 210 + 'int discriminator = 42;\n'
        version = digest(content.encode())
        context.sync({path: version})
        context.observe('read_file', {}, {'ok': True, 'path': path, 'sha256': version,
            'offset': 0, 'content': content, 'total': len(content)})
        log = ''.join(f'{n}: diagnostic padding long line\n' for n in range(2, 80))
        log += '80: UNIQUE_CAUSAL_DISCRIMINATOR\n'
        context.observe('read_log_window', {}, {'ok': True, 'kind': 'log', 'line_start': 2, 'text': log})
        targets = {'log-gap': {'tool': 'read_log_window', 'start': 2, 'count': 79},
                   'source-gap': {'tool': 'read_file', 'path': path, 'offset': 0, 'limit': len(content)}}
        context.workflow.update(gaps=[{'id': k, 'status': 'open', 'target': v} for k, v in targets.items()],
            gap_observations={k: {'target': v, 'source_versions': {path: version} if k == 'source-gap' else {}}
                              for k, v in targets.items()})
        history, _ = context.rebuild(2, {'remaining_tokens': 50000, 'context_history_byte_limit': 3000})
        self.assertIn('80: UNIQUE_CAUSAL_DISCRIMINATOR', history[0]['content'])
        self.assertIn(80, context.visible_log_lines)
        context.require_visible_edit([{'kind': 'edit', 'path': path, 'expected_sha256': version,
            'old_text': 'int discriminator = 42;', 'new_text': 'int discriminator = 43;'}])
        self.assertNotIn(81, context.visible_log_lines, 'Unread lines must never become evidence')

    def test_future_finish_estimate_uses_finish_schema_instead_of_full_tools(self):
        context = self.context()
        plan = self.fixture.plan(context, CaseBudget(token_limit=120000), SYSTEM)
        future = plan.metrics['planned_followup_reservation']
        # One normal candidate request plus the actual finish subset, not two
        # full-schema requests which cause evidence to be clipped too early.
        candidate = future['minimal_payload_bytes'] + 512 + 4096
        finish = plan.metrics['finish_capacity']['finish_request_reserved_tokens']
        self.assertLessEqual(future['estimated_tokens'], candidate + finish + 1000)
        self.assertEqual(self.fixture.ledger.summary()['attempts'], 0)

    def test_diagnostic_diff_lines_survive_prefix_compaction(self):
        context = self.context()
        log = ''.join(f'{n}: surrounding output\n' for n in range(2, 70))
        log += '70: - old_observed_symbol@Base 1.0\n71: +#MISSING: 2.0# old_observed_symbol@Base 1.0\n'
        context.observe('read_log_window', {}, {'ok': True, 'kind': 'log', 'line_start': 2, 'text': log})
        history, _ = context.rebuild(2, {'remaining_tokens': 50000, 'context_history_byte_limit': 3000})
        self.assertIn('71: +#MISSING: 2.0# old_observed_symbol@Base 1.0', history[0]['content'])
        self.assertTrue({70, 71}.issubset(context.visible_log_lines))


if __name__ == '__main__':
    unittest.main()
