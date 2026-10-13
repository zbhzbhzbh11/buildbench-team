"""Exact observed source survives real native batches and byte-bounded rebuilds."""
from copy import deepcopy
import json
import unittest

from src.common import AgentError, digest
from src.context_manager import ContextManager, encoded
from src.tests import test_runtime as runtime_fixture
from src.tests import test_development_context_visibility as context_fixture


def originals(length=7335):
    core = 'input/src/process/deep/engine.unit'
    wrapper = 'input/entry/run.tool'
    tail = 'TAIL_GATE_ORIGINAL\n!!'
    texts = {
        wrapper: ('NEXT=src/process/deep/engine.unit\n' + 'w' * 205)[:205],
        'input/build/compile.plan': 'r' * 4606,
        core: 'c' * (length - len(tail)) + tail,
        'input/build/patches/catalog': 's' * 180,
    }
    return core, wrapper, texts


class Round4ContextCapacityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = context_fixture.DevelopmentContextVisibilityTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def batch(self, texts, order=None):
        f = self.fixture
        versions = {path: digest(text.encode()) for path, text in texts.items()}
        f.context.sync({**f.context.current_versions, **versions})
        calls = [{'type': 'function_call', 'call_id': f'c{len(f.context.groups)}-{i}',
                  'name': 'read_file', 'arguments': json.dumps({'path': path, 'limit': 16000})}
                 for i, path in enumerate(order or texts)]
        batch = f.provider.parse({'status': 'completed', 'output': calls})
        self.assertIsNone(batch.error)
        receipts, shown = [], []
        for call in batch.calls:
            path = call.decision['path']
            receipt = {'ok': True, 'path': path, 'sha256': versions[path], 'offset': 0,
                       'total': len(texts[path]), 'content': texts[path], 'complete': True}
            display, novelty = f.context.observe('read_file', call.decision, receipt)
            f.workflow.observe(call.decision, display, novelty, 2, f.budget.summary(), f.context)
            receipts.append(receipt); shown.append(display)
        f.context.append(f.provider, batch, receipts, shown)
        return f.context

    def test_byte_room_keeps_full_referenced_7335_and_8192_originals_across_batch_orders(self):
        for count, length, reverse in ((39, 7335, False), (97, 8192, True)):
            with self.subTest(count=count, length=length, reverse=reverse):
                core, wrapper, texts = originals(length)
                f = self.fixture
                f.context = ContextManager(deepcopy(f.context.initial), f.context.log_sha256, {}, {'modified_paths': []})
                if reverse:
                    mapping = {path: path.replace('src/process/deep/engine.unit','alternate/layout/compute.program')
                        .replace('entry/run.tool','launch/start.entry') for path in texts}
                    texts = {mapping[path]: text.replace('src/process/deep/engine.unit','alternate/layout/compute.program')
                        if path == wrapper else text for path,text in texts.items()}
                    core, wrapper = mapping[core], mapping[wrapper]
                paths = [*texts] + [f'input/.pc/old{i}/noise' for i in range(count - 4)]
                f.discover(list(reversed(paths)) if reverse else paths)
                f.context.initial['failure_summary']['candidates'] = [
                    {'line': 1, 'text': wrapper.removeprefix('input/') + ': error: unsupported invocation'}]
                self.batch(texts, list(reversed(texts)) if reverse else list(texts))
                history, _ = f.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 23000})
                facts = json.loads(history[0]['content'])
                self.assertEqual(''.join(x['content'] for x in facts['sources'][core]['fragments']), texts[core])
                self.assertEqual(facts['sources'][core]['sha256'], digest(texts[core].encode()))
                self.assertLessEqual(len(encoded(history).encode()), 23000)
                f.context.require_visible_edit([{'kind': 'replace', 'path': core,
                    'expected_sha256': digest(texts[core].encode()), 'content': 'new original'}])

    def test_multiple_batches_keep_current_original_and_drop_stale_hash_receipts(self):
        core, wrapper, texts = originals()
        context = self.batch({path: text for path,text in texts.items() if path != core})
        self.batch({core: texts[core]})
        history,_ = context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 23000})
        self.assertEqual(json.loads(history[0]['content'])['sources'][core]['fragments'][0]['content'],texts[core])
        old_hash = digest(texts[core].encode())
        replacement = 'CURRENT_HASH_ORIGINAL\n' + 'n'*7000
        context.sync({**context.current_versions, core: digest(replacement.encode())})
        self.batch({core: replacement})
        history,_ = context.rebuild(1, {'remaining_calls': 8})
        self.assertNotIn(texts[core],encoded(history))
        receipts = [json.loads(x['output']) for x in history if x.get('type')=='function_call_output']
        self.assertTrue(any(x.get('path')==core and x.get('content')==replacement for x in receipts))
        with self.assertRaises(AgentError):
            context.require_visible_diagnosis({'source_evidence':[{'path':core,'sha256':old_hash}]})
        context.require_visible_edit([{'kind':'replace','path':core,'expected_sha256':digest(replacement.encode()),
            'content':'updated'}])

    def test_observed_relative_reference_promotes_discovered_path_without_reading_it(self):
        core, wrapper, texts = originals()
        f = self.fixture
        f.discover([core, wrapper] + [f'input/a{i:02}.txt' for i in range(95)])
        self.batch({wrapper: texts[wrapper]})
        history, _ = f.context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 3000})
        self.assertIn(core, json.loads(history[0]['content'])['discovered_file_paths'])
        self.assertNotIn(core, f.context.visible)

    def test_level_one_complete_native_source_has_no_duplicate_fact_original(self):
        core, _, texts = originals()
        context = self.batch(texts)
        history, _ = context.rebuild(1, {'remaining_calls': 8})
        facts = json.loads(history[0]['content'])
        outputs = [json.loads(item['output']) for item in history if item.get('type') == 'function_call_output']
        self.assertTrue(any(item.get('path') == core and item.get('content') == texts[core] for item in outputs))
        self.assertTrue(all(not source['fragments'] for source in facts['sources'].values()))
        context.require_visible_edit([{'kind': 'replace', 'path': core,
            'expected_sha256': digest(texts[core].encode()), 'content': 'new source'}])

    def test_finish_only_omits_edit_original_but_preserves_gap_and_unverified_state(self):
        core, _, texts = originals()
        context = self.batch(texts)
        context.workflow = {'workflow_phase': 'fill_gap', 'pending_recovery': [core],
            'gaps': [{'id': 'g1', 'status': 'open', 'target': {'tool': 'read_file', 'path': core}}]}
        context.candidate['modified_paths'] = [core]
        context.candidate['verification_status'] = 'unverified'
        history, _ = context.rebuild(2, {'remaining_calls': 1, 'allowed_tools': ['finish'],
                                        'context_history_byte_limit': 9000})
        facts = json.loads(history[0]['content'])
        self.assertFalse(context.visible)
        self.assertFalse(any(x['fragments'] for x in facts['sources'].values()))
        self.assertEqual(facts['repair_workflow']['gaps'][0]['id'], 'g1')
        self.assertEqual(facts['candidate']['modified_paths'], [core])
        self.assertEqual(facts['candidate']['verification_status'], 'unverified')

    def test_latest_full_log_window_survives_when_its_real_text_fits_correction_scope(self):
        from src.request_planner import RequestPlanner
        context = self.batch({'input/code/engine.c': 'v' * 1389})
        raw = ''.join(f'{line}: observed build context for current discriminator\n' for line in range(1, 61))
        self.fixture.log(raw, start=1)
        context.workflow['schema_correction'] = {'action': 'record_diagnosis'}
        history, _ = context.rebuild(2, {'remaining_calls': 8, 'context_history_byte_limit': 15000})
        self.assertIn(raw, json.loads(history[0]['content'])['initial']['log_windows'][0]['text'])
        self.assertEqual(context.visible_log_lines.intersection(range(1, 61)), set(range(1, 61)))
        self.assertEqual(RequestPlanner.correction_scope(context, self.fixture.workflow),
                         ('record_diagnosis', 'apply_edits', 'finish'))
        history,_ = context.rebuild(2, {'remaining_calls':8,'context_history_byte_limit':5000})
        actual_lines = {int(line.split(':',1)[0]) for window in json.loads(history[0]['content'])['initial']['log_windows']
            for line in window['text'].splitlines()}
        self.assertEqual(context.visible_log_lines,actual_lines | {1047,1081,817})
        self.assertNotEqual(actual_lines,set(range(1,61)))
        missing = next(line for line in range(1,61) if line not in actual_lines)
        with self.assertRaisesRegex(AgentError,'log_reference_not_model_visible'):
            context.require_visible_diagnosis({'log_lines':[missing]})


class Round4ControllerBatchTests(unittest.TestCase):
    def test_actual_native_controller_next_wire_contains_one_complete_core_original(self):
        fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        core, wrapper, texts = originals()
        fixture.file.unlink()
        for path, text in texts.items():
            target = fixture.root / 'work/repo' / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode('utf-8'))
        (fixture.root / 'input/initial-build.log').write_text('entry/run.tool:1: error: unsupported invocation\n', encoding='utf-8')
        def envelope(actions, usage):
            return {'raw_envelope': {'status': 'completed', 'usage': {'input_tokens': usage - 50, 'output_tokens': 50},
                'output': [{'type': 'function_call', 'call_id': f'{usage}-{i}', 'name': action['action'],
                            'arguments': json.dumps({key: value for key, value in action.items() if key != 'action'})}
                           for i, action in enumerate(actions)]}}
        def inspect(history):
            facts = json.loads(history[0]['content'])
            pieces = [x['content'] for x in facts['sources'][core]['fragments']]
            pieces += [json.loads(x['output'])['content'] for x in history
                       if x.get('type') == 'function_call_output' and json.loads(x['output']).get('path') == core
                       and 'content' in json.loads(x['output'])]
            self.assertEqual(pieces, [texts[core]])
            return {'action': 'finish', 'message': 'Exact source observed; build unverified'}
        report, provider, _ = fixture.run_script([
            envelope([{'action': 'list_files'}], 8369),
            envelope([{'action': 'read_file', 'path': path, 'limit': 16000} for path in texts], 9631),
            inspect], protocol_profile='deepseek')
        self.assertEqual(report['requests'][2]['remaining_tokens_before'], 62000)
        self.assertEqual(report['requests'][2]['reserved_tokens'], len(provider.bodies[2]) + 512 + report['requests'][2]['max_output'])
        self.assertTrue(report['requests'][2]['finish_capacity']['normal_and_finish_fit_tokens'])
