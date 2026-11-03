"""Formal v0.1 loop tests; scripted model, real workspace/tools/accounting."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.budget import CaseBudget, Ledger
from src.case_loader import Workspace
from src.common import digest, write_json
from src.providers import Provider, TransportError


class DirectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'input').mkdir()
        (self.root / 'work/repo/input').mkdir(parents=True)
        (self.root / 'output').mkdir()
        (self.root / 'input/initial-build.log').write_text('src/value.c:1: error: invalid constant\n')
        write_json(self.root / 'input/task.json', {'case_id': 'unseen-fixture',
            'platform': {'source_arch': 'amd64', 'target_arch': 'arm64'}})
        self.file = self.root / 'work/repo/input/value.c'
        self.file.write_bytes(b'int value = 1;\n')

    def run_script(self, script, **options):
        self.assertIsNotNone(importlib.util.find_spec('src.direct_controller'),
                             'Formal direct repair controller is not implemented')
        from src.direct_controller import run, specs

        class Scripted(Provider):
            def __init__(self):
                super().__init__('https://api.deepseek.com', 'synthetic-secret', 'synthetic-model',
                    provider_id='deepseek', protocol='responses', mode='native', parameters={}, tool_specs=specs())
                self.steps, self.bodies = iter(script), []

            def complete_prepared(self, body):
                self.bodies.append(body)
                step = next(self.steps)
                if isinstance(step, BaseException):
                    raise step
                if callable(step):
                    step = step(json.loads(body)['input'])
                if 'raw' in step:
                    return self.parse(step['raw'])
                calls = step if isinstance(step, list) else [step]
                return self.parse({'status': 'completed', 'usage': {'input_tokens': 30, 'output_tokens': 20},
                    'output': [{'type': 'function_call', 'call_id': f'c{len(self.bodies)}_{i}',
                        'name': x['action'], 'arguments': json.dumps({k: v for k, v in x.items() if k != 'action'})}
                        for i, x in enumerate(calls)]})

        provider = Scripted()
        ledger = Ledger(self.root / 'output/ledger.json', max_cny=1)
        override=options.pop('case_budget_override',None)
        budget = override or CaseBudget(max_calls=options.pop('max_calls', 12), token_limit=options.pop('tokens', 120000))
        with patch('subprocess.Popen', side_effect=AssertionError('Formal Agent must not launch a build')):
            report = run(Workspace.load(self.root, development=False), provider, ledger, budget,
                         self.root / 'output/runtime', rag_enabled=options.pop('rag_enabled', False), **options)
        return report, provider, ledger

    def edit(self, old='1', new='2', version=None):
        return {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/value.c',
            'expected_sha256': version or digest(b'int value = 1;\n'), 'old_text': f'value = {old}',
            'new_text': f'value = {new}', 'reason': 'Correct the observed invalid constant; target build unverified'}]}

    def test_read_edit_finish_uses_formal_inputs_without_diagnosis_or_build(self):
        report, provider, ledger = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'}, self.edit(), {'action': 'finish'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['target_validation'], 'not_run')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        self.assertEqual(ledger.summary()['attempts'], 3)
        payload = json.loads(provider.bodies[-1])
        names = [x['name'] for x in payload['tools']]
        self.assertNotIn('record_diagnosis', names)
        self.assertFalse(set(names) & {'build', 'shell', 'validate_target'})
        history = payload['input']
        self.assertIn('int value = 1;', json.dumps(history))
        self.assertCountEqual([x['call_id'] for x in history if x.get('type') == 'function_call'],
                              [x['call_id'] for x in history if x.get('type') == 'function_call_output'])
        self.assertEqual(json.loads((self.root / 'output/agent-result.json').read_text())['status'], 'completed')

    def test_unread_and_stale_edits_remain_rejected(self):
        report, _, _ = self.run_script([self.edit(), {'action': 'read_file', 'path': 'input/value.c'},
            self.edit(), self.edit(new='3'), {'action': 'finish'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(sum(not x['ok'] for x in report['tool_results']), 2)

    def test_read_and_write_in_same_response_cannot_grant_write_permission(self):
        report, _, _ = self.run_script([[{'action': 'read_file', 'path': 'input/value.c'}, self.edit()],
                                       {'action': 'finish'}])
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')

    def test_noop_and_test_bypass_are_rejected(self):
        self.file.write_bytes(b'int value = 1;\n')
        rules = self.root / 'work/repo/input/debian/rules'
        rules.parent.mkdir()
        rules.write_bytes(b'override_dh_auto_test:\n\tdh_auto_test\n')
        bypass = {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/debian/rules',
            'expected_sha256': digest(rules.read_bytes()), 'old_text': '\tdh_auto_test',
            'new_text': '\tdh_auto_test || true', 'reason': 'ignore failing tests'}]}
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'}, self.edit(new='1'),
            {'action': 'read_file', 'path': 'input/debian/rules'}, bypass, {'action': 'finish'}])
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(sum(not x['ok'] for x in report['tool_results']), 2)

    def test_exact_budget_stop_keeps_applied_candidate_without_extra_finish_request(self):
        report, _, ledger = self.run_script([{'action': 'read_file', 'path': 'input/value.c'}, self.edit()], max_calls=2)
        self.assertEqual(report['candidate']['modified_paths'], ['input/value.c'])
        self.assertEqual(ledger.summary()['attempts'], 2)
        self.assertEqual(report['termination']['kind'], 'budget_exhausted')

    def test_authentication_error_is_not_retried_and_unknown_usage_stays_charged(self):
        report, _, ledger = self.run_script([TransportError('model_http_401', 'authentication', False)])
        self.assertEqual(report['termination']['code'], 'model_http_401')
        self.assertEqual(ledger.summary()['attempts'], 1)
        self.assertGreater(report['case_budget']['unknown_reserved_tokens'], 0)

    def test_incomplete_response_never_applies_a_valid_looking_edit(self):
        raw = {'status': 'incomplete', 'output': [{'type': 'function_call', 'call_id': 'bad',
            'name': 'apply_edits', 'arguments': json.dumps({k: v for k, v in self.edit().items() if k != 'action'})}]}
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'}, {'raw': raw}, {'action': 'finish'}])
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_other_language_and_target_architecture_use_same_controller(self):
        self.file.unlink()
        file = self.root / 'work/repo/input/module.py'
        file.write_bytes(b'import math\nvalue = math.pi\n')
        write_json(self.root / 'input/task.json', {'case_id': 'different-fixture',
            'platform': {'source_arch': 'arm64', 'target_arch': 'riscv64'}})
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/module.py'},
            {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/module.py',
                'expected_sha256': digest(file.read_bytes()), 'old_text': 'value = math.pi',
                'new_text': 'value = math.tau', 'reason': 'Use the specified constant while preserving the computation'}]},
            {'action': 'finish'}])
        self.assertEqual(file.read_bytes(), b'import math\nvalue = math.tau\n')
        self.assertEqual(report['candidate']['target_arch'], 'riscv64')

    def test_overlapping_log_reads_keep_evidence_without_repeating_payload(self):
        marker = 'unique detailed diagnostic context ' * 20
        (self.root / 'input/initial-build.log').write_text('error: failure\n' + marker + '\n' + 'detail\n' * 80)
        _, provider, _ = self.run_script([{'action': 'read_log_window', 'start': 1, 'count': 40},
            {'action': 'read_log_window', 'start': 1, 'count': 100}, {'action': 'finish'}])
        before = json.dumps(json.loads(provider.bodies[0])['input'])
        after = json.dumps(json.loads(provider.bodies[-1])['input'])
        self.assertEqual(after.count(marker), before.count(marker), 'Already-visible log text consumes budget twice')
        self.assertIn('82: detail', after, 'New lines from an overlapping window must remain available')

    def test_initial_discovery_does_not_spend_budget_on_unread_file_hashes(self):
        _, provider, _ = self.run_script([{'action': 'finish'}])
        first = json.loads(json.loads(provider.bodies[0])['input'][0]['content'])
        self.assertEqual(first['source_listing']['files'], ['input/value.c'])
        self.assertNotIn(digest(self.file.read_bytes()), json.dumps(first['source_listing']))

    def test_directory_search_finds_nested_source_and_reports_actual_scope(self):
        nested = self.root / 'work/repo/input/src/nested/value.c'
        nested.parent.mkdir(parents=True)
        nested.write_bytes(b'int nested_value = 7;\n')
        report, _, _ = self.run_script([{'action': 'search_text', 'query': 'nested_value', 'pattern': 'input/src'},
                                       {'action': 'finish'}])
        receipt = report['tool_results'][0]
        self.assertEqual([x['path'] for x in receipt['matches']], ['input/src/nested/value.c'])
        self.assertEqual(receipt['pattern'], 'input/src/*')

    def test_default_read_pages_medium_source_and_can_explicitly_finish_reading(self):
        self.file.write_bytes(b'/* medium sized source */\n' * 400)
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'},
            {'action': 'read_file', 'path': 'input/value.c', 'offset': 4096, 'limit': 65536},
            {'action': 'finish'}])
        first, second = report['tool_results'][:2]
        self.assertFalse(first['complete'])
        self.assertEqual(first['next_offset'], 4096)
        self.assertEqual(len(first['content']), 4096)
        self.assertTrue(second['complete'])
        self.assertEqual((first['content'] + second['content']).encode(), self.file.read_bytes())

    def test_initial_knowledge_is_general_reference_and_does_not_authorize_unread_edit(self):
        (self.root / 'input/initial-build.log').write_text('dpkg-gensymbols: error: some symbols or patterns disappeared\n')
        report, provider, _ = self.run_script([self.edit(), {'action': 'finish'}], rag_enabled=True)
        first = json.loads(json.loads(provider.bodies[0])['input'][0]['content'])
        self.assertTrue(first.get('diagnostic_references', {}).get('items'))
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_omitted_hash_binds_to_last_observed_version_not_current_disk(self):
        edit = self.edit()
        del edit['edits'][0]['expected_sha256']
        report, _, _ = self.run_script([edit, {'action': 'read_file', 'path': 'input/value.c'}, edit,
            {'action': 'finish'}])
        self.assertFalse(report['tool_results'][0]['ok'], 'Implicit version must never authorize an unread write')
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')

    def test_implicit_version_rejects_changed_disk_without_reread(self):
        def edit_after_external_change(history):
            self.file.write_bytes(b'int value = 9;\n')
            action = self.edit(old='9', new='3')
            del action['edits'][0]['expected_sha256']
            return action
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'},
            edit_after_external_change, {'action': 'finish'}])
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(self.file.read_bytes(), b'int value = 9;\n')

    def test_disjoint_same_file_edits_commit_as_one_transaction(self):
        self.file.write_bytes(b'int value = 1;\nint second = 3;\n')
        one = self.edit(version=digest(self.file.read_bytes()))['edits'][0]
        two = {**one, 'old_text': 'second = 3', 'new_text': 'second = 4'}
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'},
            {'action': 'apply_edits', 'edits': [one, two]}, {'action': 'finish'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\nint second = 4;\n')
        self.assertEqual(report['candidate']['modified_paths'], ['input/value.c'])

    def test_overlapping_same_file_edits_reject_whole_transaction(self):
        one = self.edit()['edits'][0]
        two = {**one, 'old_text': '1;', 'new_text': '3;'}
        report, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'},
            {'action': 'apply_edits', 'edits': [one, two]}, {'action': 'finish'}])
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')

    def test_disjoint_edits_preserve_unread_intervening_source(self):
        content = b'int a = 1;\n/* unread middle */\nint b = 2;\n'
        self.file.write_bytes(content)
        one = {'kind': 'edit', 'path': 'input/value.c', 'old_text': '1', 'new_text': '3', 'reason': 'first constant'}
        two = {**one, 'old_text': '2', 'new_text': '4'}
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c', 'offset': content.index(b'1'), 'limit': 1},
            {'action': 'read_file', 'path': 'input/value.c', 'offset': content.index(b'2'), 'limit': 1},
            {'action': 'apply_edits', 'edits': [one, two]}, {'action': 'finish'}])
        self.assertTrue(report['tool_results'][2]['ok'])
        self.assertEqual(self.file.read_bytes(), b'int a = 3;\n/* unread middle */\nint b = 4;\n')

    def test_disjoint_group_still_rejects_actual_unread_modification(self):
        content = b'int a = 1;\n/* unread middle */\nint b = 2;\n'
        self.file.write_bytes(content)
        one = {'kind':'edit','path':'input/value.c','old_text':'1','new_text':'3','reason':'first'}
        unread = {**one, 'old_text':'unread', 'new_text':'changed'}
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/value.c','offset':content.index(b'1'),'limit':1},
            {'action':'apply_edits','edits':[one,unread]}, {'action':'finish'}])
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(self.file.read_bytes(),content)


    def test_wall_time_converges_without_imposing_a_new_read_or_call_limit(self):
        clock=[0.0]
        budget=CaseBudget(seconds=1200,max_calls=2**63-1,clock=lambda:clock[0])
        self.file.write_bytes(b'abcdefghijklmnopqrstuvwxyz0123456789\n')
        script=[]
        for offset in range(23):
            def read(history, offset=offset):
                clock[0]+=40
                return {'action':'read_file','path':'input/value.c','offset':offset,'limit':1}
            script.append(read)
        script.append({'action':'finish'})
        with patch('src.direct_controller.time.monotonic',side_effect=lambda:clock[0]):
            report,provider,_=self.run_script(script,case_budget_override=budget,max_attempts=2**63-1,
                repair_guards_enabled=True,candidate_review_enabled=True,repeated_action_limit=0)
        status=json.loads(json.loads(provider.bodies[-1])['input'][-1]['content'])['budget']
        self.assertGreater(status['remaining_calls'],1000000)
        self.assertEqual(status['phase'],'edit')
        self.assertTrue(status['time_planning']['converge'])
        self.assertEqual(report['http_attempts'],24)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(len([r for r in report['tool_results'] if r['tool']=='read_file' and r['ok']]),23)
        self.assertIn('apply_edits',[tool['name'] for tool in json.loads(provider.bodies[-1])['tools']])


if __name__ == '__main__':
    unittest.main()
