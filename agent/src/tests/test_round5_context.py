"""Synthetic native context regressions; transport is the only scripted layer."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.common import AgentError, digest
from src.context_manager import ContextManager, encoded
from src.controller import SYSTEM
from src.diagnosis import Diagnosis
from src.providers import Provider
from src.repair_workflow import RepairWorkflow
from src.request_planner import RequestPlanner
from src.tests import test_runtime as runtime_fixture
from src.tool_registry import specs


class Round5ContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.ledger = Ledger(Path(temporary.name) / 'ledger.json')
        self.provider = Provider('https://offline.invalid/v1', 'synthetic-key', 'synthetic-model',
            provider_id='deepseek', protocol='responses', mode='native', parameters={}, tool_specs=specs())
        self.context = ContextManager({'case': {'case_id': 'synthetic'}, 'environment': {},
            'failure_summary': {'total_lines': 400, 'candidates': []}, 'log_windows': []},
            digest(b'synthetic immutable log'), {}, {'modified_paths': [], 'verification_status': 'unverified'})
        self.workflow = RepairWorkflow()
        self.budget = CaseBudget()
        self.attempt = 0

    def observe(self, name, args, receipt):
        self.attempt += 1
        batch = self.provider.parse({'status': 'completed', 'output': [{
            'type': 'function_call', 'call_id': f'synthetic-{self.attempt}',
            'name': name, 'arguments': json.dumps(args)}]})
        self.assertIsNone(batch.error)
        decision = batch.calls[0].decision
        shown, novelty = self.context.observe(name, decision, receipt)
        self.workflow.observe(decision, shown, novelty, self.attempt, self.budget.summary(), self.context)
        self.context.append(self.provider, batch, [receipt], [shown])
        self.context.workflow = self.workflow.state()
        return shown

    def source(self, path, text, offset=0, total=None, version=None):
        version = version or digest(text.encode())
        self.context.sync({**self.context.current_versions, path: version})
        return self.observe('read_file', {'path': path, 'offset': offset, 'limit': len(text)},
            {'ok': True, 'path': path, 'sha256': version, 'offset': offset, 'total': total or len(text),
             'content': text, 'complete': offset == 0 and (total is None or total == len(text))})

    def log(self, text, start):
        return self.observe('read_log_window', {'start': start, 'count': 40},
            {'ok': True, 'kind': 'log', 'line_start': start, 'text': text})

    def accepted(self, path, version):
        data = {'stage': 'compile', 'log_lines': [125], 'hypothesis': 'An observed include selects an unavailable interface.',
            'supporting_evidence': ['log line 125 rejects the selected interface'],
            'opposing_evidence': [], 'source_evidence': [{'path': path, 'sha256': version}],
            'missing_information': ['Inspect the caller binding'], 'next_step': 'Read the registered gap.',
            'hypothesis_status': 'suspected', 'next_action': 'fill_gap',
            'gaps': [{'id': 'caller-binding', 'question': 'Which interface does the current caller select?',
                'target': {'tool': 'read_file', 'path': path, 'offset': 0, 'limit': 64},
                'expected_discriminator': 'The exact invocation in current source', 'status': 'open'}]}
        record = Diagnosis({'total_lines': 400}, {}).record(data, self.context.current_versions)
        self.workflow.record(record, self.context)
        self.observe('record_diagnosis', {'diagnosis': data}, {'ok': True, **record})
        return data

    def plan(self, budget=None, **options):
        return RequestPlanner(512).plan(self.provider, SYSTEM, self.context, budget or self.budget,
            self.ledger, stage='case1', input_price=2, output_price=8, pricing_basis='offline',
            remaining_calls=options.pop('remaining_calls', 8), workflow=self.workflow, **options)

    def test_all_observed_causal_diff_and_include_context_survives_latest_warning(self):
        path = 'input/contracts/variant.abi'
        text = 'INTERFACE_A\n' * 160
        self.source(path, text)
        self.observe('list_files', {}, {'ok': True, 'files': [{'path': path, 'sha256': digest(text.encode())}]})
        causal = ('121: comparing contracts/variant.abi\n122: - old_symbol@ABI_7\n'
                  '123: + new_symbol@ABI_8\n124: In file included from include/bridge.h:4:\n'
                  '125: fatal error: interface.h: No such file or directory\n'
                  '126:   #include <interface.h>\n127: compilation terminated.\n')
        self.log(causal, 121)
        self.log('8: signature warning: no trusted key\n9: packaging continues\n', 8)
        history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 1800})
        facts = json.loads(history[0]['content'])
        logs = ''.join(item['text'] for item in facts['initial']['log_windows'])
        for line in causal.splitlines():
            self.assertIn(line, logs)
        self.context.require_visible_diagnosis({'log_lines': [122, 123, 124, 125, 126]})
        self.assertEqual(facts['log_sha256'], digest(b'synthetic immutable log'))
        with self.assertRaisesRegex(AgentError, 'log_reference_not_model_visible'):
            self.context.require_visible_diagnosis({'log_lines': [120]})

    def test_native_accepted_judgment_has_single_canonical_gaps_and_no_success_repeat(self):
        path, text = 'input/compile/driver.cc', 'const int interface = 7;\n'
        self.source(path, text)
        self.log('125: fatal error: selected interface unavailable\n', 125)
        self.accepted(path, digest(text.encode()))
        audit = deepcopy(self.context.audit)
        original_workflow = deepcopy(self.context.workflow)
        for level in (0, 2):
            history, _ = self.context.rebuild(level, {'remaining_calls': 8, 'context_history_byte_limit': 12000})
            facts = json.loads(history[0]['content'])
            self.assertEqual(facts['repair_workflow'].get('gaps_ref'), 'current_diagnosis.gaps')
            self.assertNotIn('gaps', facts['repair_workflow'])
            self.assertEqual(facts['current_diagnosis']['gaps'][0]['id'], 'caller-binding')
            accepted_outputs = [item for item in history if item.get('type') == 'function_call_output'
                                and json.loads(item['output']).get('hypothesis')]
            self.assertFalse(accepted_outputs)
            self.assertTrue(all('supporting_evidence' not in receipt for receipt in facts['latest_tool_receipts']))
        self.assertEqual(self.context.audit, audit)
        self.assertEqual(self.context.workflow, original_workflow)

    def test_finish_projection_omits_read_context_preserving_actual_recovery_and_limitations(self):
        path, text = 'input/compile/driver.cc', 'const int interface = 7;\n'
        version = digest(text.encode())
        self.source(path, text)
        self.log('125: fatal error: selected interface unavailable\n', 125)
        self.accepted(path, version)
        self.context.candidate.update(modified_paths=[path], candidate_sha256='c' * 64)
        self.context.diagnosis['status'] = 'stale_after_source_change'
        self.context.workflow.update(pending_recovery=[path], transaction={'state': 'rollback_required'},
            schema_correction={'action': 'record_diagnosis', 'field': 'diagnosis.gaps', 'error_code': 'invalid_gap'},
            first_source_execution={'targets': [{'path': path}], 'rule': 'r' * 4000})
        for index in range(3):
            self.observe('search_knowledge', {'query': f'interface {index}'}, {'ok': True,
                'knowledge_sha256': 'd' * 64, 'items': [{'id': str(index), 'text': 'optional lookup ' * 200}]})
        self.context.workflow.update(pending_recovery=[path], transaction={'state': 'rollback_required'},
            schema_correction={'action': 'record_diagnosis', 'field': 'diagnosis.gaps', 'error_code': 'invalid_gap'},
            first_source_execution={'targets': [{'path': path}], 'rule': 'r' * 4000})
        internal = deepcopy(self.context.workflow)
        history, _ = self.context.rebuild(2, {'remaining_calls': 1, 'allowed_tools': ['finish'],
            'context_history_byte_limit': 8000})
        facts = json.loads(history[0]['content'])
        self.assertLess(len(encoded(history).encode()), 4500)
        self.assertFalse(facts.get('knowledge_results'))
        self.assertFalse(facts.get('discovered_file_paths'))
        self.assertEqual(facts['sources'][path]['sha256'], version)
        self.assertEqual(facts['sources'][path]['observed_ranges'], [[0, len(text)]])
        self.assertTrue(all(not value['fragments'] and not value['model_visible_ranges']
                            for value in facts['sources'].values()))
        self.assertFalse(facts['initial']['log_windows'])
        self.assertNotIn('first_source_execution', facts['repair_workflow'])
        self.assertEqual(facts['repair_workflow']['pending_recovery'], [path])
        self.assertEqual(facts['repair_workflow']['transaction']['state'], 'rollback_required')
        self.assertEqual(facts['current_diagnosis']['source_evidence'][0]['sha256'], version)
        self.assertEqual(facts['candidate']['modified_paths'], [path])
        self.assertEqual(facts['candidate']['verification_status'], 'unverified')
        self.assertIn('stale_diagnosis', facts['final_call']['limitations'])
        self.assertIn('unresolved_diagnosis_schema', facts['final_call']['limitations'])
        self.assertEqual(facts['budget']['allowed_tools'], ['finish'])
        self.assertEqual(self.context.workflow, internal)
        self.assertFalse(self.context.visible)
        self.assertFalse(self.context.visible_log_lines)
        with self.assertRaisesRegex(AgentError, 'source_reference_not_current_model_visible'):
            self.context.require_visible_diagnosis({'source_evidence': [{'path': path, 'sha256': version}]})

    def test_adjacent_source_pages_keep_entire_relevant_current_original_under_pressure(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.setUp()
                path = 'input/interfaces/' + ('alternate.contract' if reverse else 'current.contract')
                text = 'A' * 8192 + 'END_BINDING\n'
                version = digest(text.encode())
                self.source(path, text[:8192], total=len(text), version=version)
                self.source(path, text[8192:], offset=8192, total=len(text), version=version)
                causal = f'125: {path.removeprefix("input/")}: error: contract mismatch\n'
                self.log(causal, 125)
                noise_path, noise = 'input/optional.cc', 'z' * 9000
                self.source(noise_path, noise)
                history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 11000})
                facts = json.loads(history[0]['content'])
                self.assertEqual(facts['sources'][path]['fragments'], [
                    {'offset': 0, 'end_offset': len(text), 'content': text}])
                self.assertEqual(facts['sources'][path]['model_visible_ranges'], [[0, len(text)]])
                self.assertLessEqual(len(encoded(history).encode()), 11000)
                self.context.require_visible_edit([{'kind': 'replace', 'path': path,
                    'expected_sha256': version, 'content': 'new'}])
                self.context.sync({path: 'e' * 64, noise_path: digest(noise.encode())})
                history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 11000})
                self.assertNotIn(path, json.loads(history[0]['content'])['sources'])

    def test_unobserved_hole_never_becomes_complete_current_source(self):
        path, text = 'input/interfaces/current.contract', 'LEFT_ORIGINAL\nRIGHT_ORIGINAL\n'
        version = digest(text.encode())
        self.source(path, text[:13], total=len(text), version=version)
        self.source(path, text[14:], offset=14, total=len(text), version=version)
        self.log('125: interfaces/current.contract: fatal error: incompatible contract\n', 125)
        history, _ = self.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 12000})
        facts = json.loads(history[0]['content'])
        self.assertEqual(facts['sources'][path]['model_visible_ranges'], [[0, 13], [14, len(text)]])
        with self.assertRaisesRegex(AgentError, 'context omits edit source'):
            self.context.require_visible_edit([{'kind': 'replace', 'path': path,
                'expected_sha256': version, 'content': 'replacement'}])
        with self.assertRaisesRegex(AgentError, 'source_reference_range_not_model_visible'):
            self.context.require_visible_diagnosis({'source_evidence': [{'path': path, 'sha256': version,
                'offset': 0, 'end_offset': len(text)}]})

    def test_real_minimum_normal_and_independent_finish_enforce_both_budget_sides(self):
        path = 'input/compile/driver.cc'
        text = 'const int interface = 7;\n' + '/* filler */\n' * 220
        version = digest(text.encode())
        self.source(path, text)
        self.log('125: fatal error: selected interface unavailable\n', 125)
        data = {'stage': 'compile', 'log_lines': [125], 'hypothesis': 'Current invocation selects the unavailable interface.',
            'supporting_evidence': ['log line 125 rejects the interface'], 'opposing_evidence': [],
            'source_evidence': [{'path': path, 'sha256': version, 'offset': 0, 'end_offset': len(text)}],
            'missing_information': ['Target build verification'], 'next_step': 'Apply the supported change or finish.',
            'hypothesis_status': 'supported', 'next_action': 'candidate', 'gaps': [],
            'candidate_plan': {'changes': [{'path': path, 'sha256': version, 'kind': 'replace',
                'old_text': 'const int interface = 7;', 'mechanism': 'Select the portable interface while preserving behavior.'}],
                'behavior_change': 'Use the portable interface.', 'expected_effect': 'The selected interface exists.',
                'risks': 'Preserve API behavior.', 'unresolved': ['Target build verification']}}
        record = Diagnosis({'total_lines': 400}, {}).record(data, self.context.current_versions)
        self.workflow.record(record, self.context)
        self.observe('record_diagnosis', {'diagnosis': data}, {'ok': True, **record})
        context, workflow = deepcopy(self.context), deepcopy(self.workflow)
        original = ContextManager.rebuild
        def minimum(ctx, level, budget):
            return original(ctx, 2, {**budget, 'context_history_byte_limit': 0})
        options = dict(stage='case1', input_price=2, output_price=8, pricing_basis='offline', remaining_calls=8)
        with patch.object(ContextManager, 'rebuild', minimum):
            ample = CaseBudget(token_limit=40000, clock=lambda: 0)
            normal = RequestPlanner(512).plan(self.provider, SYSTEM, deepcopy(context), ample,
                self.ledger, **options, workflow=deepcopy(workflow))
            self.assertCountEqual(normal.allowed_tools, ('record_diagnosis', 'apply_edits', 'finish'))
            finish = RequestPlanner(512)._plan(self.provider, SYSTEM, deepcopy(context), ample,
                self.ledger, **options, workflow=deepcopy(workflow), finalize_reason='token_capacity', preceding=normal)
            boundary = len(normal.body) + len(finish.body) + 2048
            for delta in (-128, 128):
                with self.subTest(delta=delta):
                    budget = CaseBudget(token_limit=boundary + delta, clock=lambda: 0)
                    plan = RequestPlanner(512).plan(self.provider, SYSTEM, deepcopy(context), budget,
                        self.ledger, **options, workflow=deepcopy(workflow))
                    self.assertIsNone(plan.code)
                    self.assertEqual(plan.body, self.provider.prepare(SYSTEM, plan.history, plan.max_output,
                        allowed_tools=plan.allowed_tools))
                    self.assertEqual(plan.metrics['reserved_tokens'], len(plan.body) + 512 + plan.max_output)
                    if delta < 0:
                        self.assertEqual(plan.allowed_tools, ('finish',))
                        self.assertFalse(plan.metrics['finish_capacity']['normal_and_finish_fit_tokens'])
                    else:
                        self.assertCountEqual(plan.allowed_tools, ('record_diagnosis', 'apply_edits', 'finish'))
                        independent = RequestPlanner(512)._plan(self.provider, SYSTEM, deepcopy(context), budget,
                            self.ledger, **options, workflow=deepcopy(workflow), finalize_reason='token_capacity', preceding=plan)
                        actual_pair = len(plan.body) + len(independent.body) + 2048
                        self.assertLessEqual(actual_pair, boundary + delta)
                        facts = json.loads(plan.history[0]['content'])
                        self.assertEqual(facts['sources'][path]['fragments'][0]['content'], text)
                    self.assertEqual((budget.calls, self.ledger.summary()['attempts']), (0, 0))


class Round5NativeControllerTests(unittest.TestCase):
    def test_actual_native_controller_retains_full_sources_and_prior_causal_window_for_39_and_97_paths(self):
        for count, reverse in ((39, False), (97, True)):
            with self.subTest(count=count):
                fixture = runtime_fixture.RuntimeTests(methodName='runTest')
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                fixture.file.unlink()
                wrapper = 'input/entry/dispatch.script' if reverse else 'input/start/runner.sh'
                core = 'input/module/implementation.unit' if reverse else 'input/lib/worker.cc'
                rules = 'input/build/package.recipe'
                texts = {wrapper: f'LOAD={core.removeprefix("input/")}\n',
                    core: 'v' * 8192 + 'TAIL_BINDING\n', rules: 'MODE=portable\n' + 'r' * 4606,
                    'input/build/patches/index': 'observed patch catalog\n'}
                paths = [*texts] + [f'input/.pc/snapshot{i}/unused.cc' for i in range(count - 4)]
                for path in reversed(paths) if reverse else paths:
                    target = fixture.root / 'work/repo' / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(texts.get(path, 'unused observed source\n').encode())
                lines = ['ordinary build step\n'] * 180
                lines[7] = 'signature warning: untrusted key\n'
                lines[79] = f'{rules.removeprefix("input/")}: error: contract mismatch\n'
                lines[80:84] = ['- removed_interface@ABI_7\n', '+ introduced_interface@ABI_8\n',
                    'In file included from include/bridge.h:4:\n', '  #include <interface.h>\n']
                (fixture.root / 'input/initial-build.log').write_text(''.join(lines), encoding='utf-8')
                def inspect(history):
                    facts = json.loads(history[0]['content'])
                    for path, text in texts.items():
                        self.assertEqual(''.join(piece['content'] for piece in facts['sources'][path]['fragments']), text)
                    logs = ''.join(item['text'] for item in facts['initial']['log_windows'])
                    for number in range(80, 85):
                        self.assertIn(f'{number}:', logs)
                    return {'action': 'finish', 'message': 'Observed evidence preserved; build remains unverified'}
                original = ContextManager.rebuild
                def bounded(context, level, budget):
                    return original(context, 2, {**budget, 'context_history_byte_limit': 23500})
                with patch.object(ContextManager, 'rebuild', bounded):
                    report, provider, ledger = fixture.run_script([
                        [{'action': 'list_files'}] + [{'action': 'read_file', 'path': path, 'limit': 16000} for path in texts],
                        {'action': 'read_log_window', 'start': 8, 'count': 2}, inspect],
                        protocol_profile='deepseek', checkpoint_rounds=30)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertEqual(ledger.summary()['attempts'], 3)
                self.assertTrue(all(item['level'] == 2 for item in report['requests']))
                self.assertEqual(report['candidate']['modified_paths'], [])
                self.assertEqual(report['target_validation'], 'not_run')
                wire = json.loads(provider.bodies[2])
                facts = json.loads(wire['input'][0]['content'])
                self.assertEqual(facts['sources'][core]['sha256'], digest(texts[core].encode()))
                self.assertEqual(report['requests'][2]['reserved_tokens'],
                    len(provider.bodies[2]) + 512 + report['requests'][2]['max_output'])


if __name__ == '__main__':
    unittest.main()
