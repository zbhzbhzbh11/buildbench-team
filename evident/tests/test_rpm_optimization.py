import asyncio
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import client as client_module
import server
from tools.repair.archive_io import extract_checked, repack_checked
from tools.repair.edit_guard import EditRejected, review_change


class RootCauseLookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'hashed-run' / 'source'
        self.source.mkdir(parents=True)
        self.analysis = self.root / 'analysis'
        self.analysis.mkdir()
        for state in server.server_state.values():
            state.clear()
        server.server_state['active_workspaces']['failed_demo'] = str(self.source)

    def test_registered_case_identifies_solution_despite_source_basename(self):
        (self.analysis / 'failed_demo.txt').write_text('Root cause: old API\nSolution: update API', encoding='utf-8')
        with patch.object(server, 'get_path', return_value=str(self.analysis), create=True):
            value = json.loads(server.get_failure_solution(str(self.source)))
        self.assertTrue(value['available'])
        self.assertEqual(value['package_name'], 'failed_demo')
        self.assertEqual(value['content'], 'update API')

    def test_missing_material_is_explicitly_optional_not_a_build_failure(self):
        with patch.object(server, 'get_path', return_value=str(self.analysis), create=True):
            value = json.loads(server.get_failure_solution(str(self.source)))
        self.assertFalse(value['available'])
        self.assertEqual(value['reason_code'], 'analysis_material_missing')
        self.assertEqual(value['package_name'], 'failed_demo')

    def test_unregistered_workspace_cannot_select_other_case_solution(self):
        outside = self.root / 'outside'
        outside.mkdir()
        value = json.loads(server.get_failure_solution(str(outside)))
        self.assertFalse(value['available'])
        self.assertEqual(value['reason_code'], 'inactive_workspace')


class ArchiveLinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.archive = self.root / 'demo.tar.gz'
        self.extracted = self.root / 'extracted'
        self.state = self.root / 'state.json'

    def make_archive(self, links):
        with tarfile.open(self.archive, 'w:gz') as writer:
            # Forward references are valid: links precede their target.
            for name, target, kind in links:
                info = tarfile.TarInfo(name)
                info.type = kind
                info.linkname = target
                info.mode = 0o644
                writer.addfile(info)
            for name in ['demo/docs/news.rst', 'demo/README.rst']:
                info = tarfile.TarInfo(name)
                info.mode = 0o640
                info.size = 8
                writer.addfile(info, io.BytesIO(b'original'))

    def test_internal_links_roundtrip_and_follow_updated_real_target(self):
        self.make_archive([('demo/README', 'README.rst', tarfile.SYMTYPE),
                           ('demo/NEWS.rst', 'docs/news.rst', tarfile.SYMTYPE),
                           ('demo/COPY', 'demo/README.rst', tarfile.LNKTYPE)])
        extract_checked(self.archive, self.extracted, self.state, 'r:gz')
        self.assertEqual((self.extracted / 'demo/NEWS.rst').read_bytes(), b'original')
        self.assertFalse((self.extracted / 'demo/README').is_symlink())
        (self.extracted / 'demo/README.rst').write_bytes(b'updated!')
        repack_checked(self.archive, self.extracted, self.state, 'r:gz')
        with tarfile.open(self.archive) as reader:
            self.assertTrue(reader.getmember('demo/README').issym())
            self.assertEqual(reader.getmember('demo/README').linkname, 'README.rst')
            self.assertTrue(reader.getmember('demo/COPY').islnk())
            self.assertEqual(reader.extractfile('demo/README').read(), b'updated!')
            self.assertEqual(reader.getmember('demo/README.rst').mode, 0o640)

    def test_alias_edit_is_rejected_instead_of_silently_discarded(self):
        self.make_archive([('demo/README', 'README.rst', tarfile.SYMTYPE)])
        original = self.archive.read_bytes()
        extract_checked(self.archive, self.extracted, self.state, 'r:gz')
        (self.extracted / 'demo/README').write_bytes(b'edited alias')
        with self.assertRaisesRegex(ValueError, 'link alias'):
            repack_checked(self.archive, self.extracted, self.state, 'r:gz')
        self.assertEqual(self.archive.read_bytes(), original)

    def test_escaping_dangling_and_cyclic_links_never_publish_extraction(self):
        fixtures = [
            [('demo/README', '../../outside', tarfile.SYMTYPE)],
            [('demo/README', 'missing', tarfile.SYMTYPE)],
            [('demo/A', 'B', tarfile.SYMTYPE), ('demo/B', 'A', tarfile.SYMTYPE)],
        ]
        for links in fixtures:
            with self.subTest(links=links):
                self.make_archive(links)
                original = self.archive.read_bytes()
                with self.assertRaises(ValueError):
                    extract_checked(self.archive, self.extracted, self.state, 'r:gz')
                self.assertFalse(self.extracted.exists())
                self.assertFalse(self.state.exists())
                self.assertEqual(self.archive.read_bytes(), original)


class NarrowTestMigrationTests(unittest.TestCase):
    def test_warning_migration_rejects_reverse_and_recorder_specific_apis(self):
        before = 'import pytest\nwith pytest.warns(None) as record:\n    work()\n    record.pop(DeprecationWarning)\n'
        after = 'import pytest\nimport warnings\nwith warnings.catch_warnings(record=True) as record:\n    warnings.simplefilter("always")\n    work()\n    record.pop(DeprecationWarning)\n'
        with self.assertRaises(EditRejected):
            review_change('tests/test_a.py', before, after)
        before = before.replace('    record.pop(DeprecationWarning)\n', '')
        after = after.replace('    record.pop(DeprecationWarning)\n', '')
        with self.assertRaises(EditRejected):
            review_change('tests/test_a.py', after, before)

    def test_backwards_migration_and_lost_warning_import_are_rejected(self):
        with self.assertRaises(EditRejected):
            review_change('tests/test_a.py', 'self.assertEqual(a, b)', 'self.assertEquals(a, b)')
        before = 'import warnings\nwith pytest.warns(None):\n    warnings.warn("original")\n'
        with self.assertRaises(EditRejected):
            review_change('tests/test_a.py', before, before.replace('import warnings\n', ''))

    def test_mock_assertion_migration_retains_argument_checks(self):
        before = 'def test_send():\n    assert conn.send.called_with(request)\n'
        after = 'def test_send():\n    conn.send.assert_called_with(request)\n'
        review_change('test/test_send.py', before, after)
        with self.assertRaises(EditRejected):
            review_change('test/test_send.py', before, after.replace('request', 'other'))

    def test_outer_assert_is_removed_from_none_returning_mock_assertion(self):
        before = 'def test_send():\n    assert conn.send.assert_called_once_with(request)\n'
        after = 'def test_send():\n    conn.send.assert_called_once_with(request)\n'
        review_change('tests/test_send.py', before, after)

    def test_warning_recording_migration_does_not_invent_no_warning_requirement(self):
        before = 'import pytest\ndef test_item():\n    with pytest.warns(None):\n        make_item(1, 2)\n'
        after = 'import pytest\nimport warnings\ndef test_item():\n    with warnings.catch_warnings(record=True):\n        warnings.simplefilter("always")\n        make_item(1, 2)\n'
        review_change('tests/test_item.py', before, after)
        with self.assertRaises(EditRejected):
            review_change('tests/test_item.py', before, after.replace('make_item(1, 2)', 'make_item(9, 2)'))

    def test_patch_allows_same_mock_migration_but_rejects_expected_value_change(self):
        before = '--- a/test/test_send.py\n+++ b/test/test_send.py\n@@ -1,2 +1,2 @@\n def test_send():\n-    assert conn.send.called_with(request)\n+    assert conn.send.called_with(request)\n'
        after = before.replace('+    assert conn.send.called_with(request)', '+    conn.send.assert_called_with(request)')
        review_change('compat.patch', before, after)
        with self.assertRaises(EditRejected):
            review_change('compat.patch', before, after.replace('+    conn.send.assert_called_with(request)', '+    assert result == 9'))


class ToolArgumentTests(unittest.TestCase):
    tools = [{'type': 'function', 'function': {'name': 'apply_text_edits_tool', 'parameters': {
        'type': 'object', 'required': ['file_path', 'expected_sha256', 'edits'],
        'properties': {'file_path': {'type': 'string'}, 'expected_sha256': {'type': 'string'}, 'edits': {'type': 'array'}}}}}]

    def test_wrong_arguments_produce_actionable_feedback_without_dispatch(self):
        args, error = client_module.validate_tool_arguments('apply_text_edits_tool', '{"content":"stop"}', self.tools)
        self.assertIsNone(args)
        self.assertEqual(error['reason_code'], 'invalid_tool_arguments')
        self.assertIn('file_path', error['missing_fields'])

    def test_invalid_json_and_wrong_types_are_control_errors(self):
        for raw in ['{bad', '[]', '{"file_path":4,"expected_sha256":"abc","edits":[]}']:
            with self.subTest(raw=raw):
                args, error = client_module.validate_tool_arguments('apply_text_edits_tool', raw, self.tools)
                self.assertIsNone(args)
                self.assertEqual(error['reason_code'], 'invalid_tool_arguments')

    def test_valid_local_edit_arguments_are_not_changed(self):
        raw = {'file_path': '/tmp/a.py', 'expected_sha256': 'abc', 'edits': [{'old_text': 'a', 'new_text': 'b'}]}
        args, error = client_module.validate_tool_arguments('apply_text_edits_tool', json.dumps(raw), self.tools)
        self.assertEqual(args, raw)
        self.assertIsNone(error)


class ClientFeedbackTests(unittest.TestCase):
    def run_sequence(self, sequence, responses, tools=None):
        client = client_module.AutoRepairClient.__new__(client_module.AutoRepairClient)
        client.max_model_calls, client.model_call_count, client.max_tool_rounds = 30, 0, 30
        client.model, client.validator_backend, client.latest_build_result = 'fixture', 'docker', None
        client._log = lambda *args: None
        calls, messages = [], []
        choices = []
        for i, (name, args) in enumerate(sequence):
            tool = SimpleNamespace(id=str(i), function=SimpleNamespace(name=name, arguments=json.dumps(args)))
            tool.model_dump = lambda tool=tool: {'id': tool.id, 'type': 'function'}
            choices.append(SimpleNamespace(finish_reason='tool_calls', message=SimpleNamespace(content='', tool_calls=[tool])))
        choices.append(SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='final report')))
        iterator = iter(choices)
        client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(choices=[next(iterator)]))))
        async def call_tool(name, args):
            calls.append(name)
            value = responses.get(name, {'allowed': True, 'hit': False})
            if name == 'check_build_result':
                value = {'status': 'failed', 'build_executed': True}
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(value))])
        client.session = SimpleNamespace(call_tool=call_tool)
        asyncio.run(client._llm_tools_loop('failed_demo', '/tmp/source', messages, tools or []))
        return client, calls, messages

    def test_missing_optional_analysis_is_dispatched_once(self):
        _, calls, messages = self.run_sequence([('get_failure_solution', {'package_path': '/tmp/source'})] * 3,
            {'get_failure_solution': {'available': False, 'reason_code': 'analysis_material_missing'}})
        self.assertEqual(calls.count('get_failure_solution'), 1)
        self.assertTrue(any('Use the supplied build log' in m.get('content', '') for m in messages))

    def test_repeated_edit_mismatch_requires_successful_snapshot(self):
        edit = ('apply_text_edits_tool', {'file_path': '/tmp/source/a.py'})
        sequence = [edit, edit, edit, ('read_file_snapshot_tool', {'file_path': '/tmp/source/a.py'}), edit]
        _, calls, messages = self.run_sequence(sequence, {
            'apply_text_edits_tool': {'success': False, 'reason_code': 'fragment_not_unique'},
            'read_file_snapshot_tool': {'success': True}})
        self.assertEqual(calls.count('apply_text_edits_tool'), 3)
        self.assertTrue(any('refresh_snapshot_required' in m.get('content', '') for m in messages))

    def test_bad_arguments_never_dispatch_an_edit(self):
        _, calls, messages = self.run_sequence([('apply_text_edits_tool', {'content': 'stop'})], {}, ToolArgumentTests.tools)
        self.assertNotIn('apply_text_edits_tool', calls)
        self.assertTrue(any('invalid_tool_arguments' in m.get('content', '') for m in messages))


class BudgetFallbackTests(unittest.TestCase):
    def test_premature_control_check_keeps_candidate_pending(self):
        client = client_module.AutoRepairClient.__new__(client_module.AutoRepairClient)
        client.max_model_calls, client.model_call_count, client.max_tool_rounds = 1, 0, 5
        client.model, client.validator_backend, client.latest_build_result = 'fixture', 'docker', None
        client._log = lambda *args: None
        tools = []
        for i, name in enumerate(['apply_text_edits_tool', 'check_build_result']):
            tool = SimpleNamespace(id=str(i), function=SimpleNamespace(name=name, arguments='{}'))
            tool.model_dump = lambda tool=tool: {'id': tool.id, 'type': 'function'}
            tools.append(tool)
        choice = SimpleNamespace(finish_reason='tool_calls', message=SimpleNamespace(content='', tool_calls=tools))
        client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(choices=[choice]))))
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source'; (source / 'extracted').mkdir(parents=True)
            calls = []
            async def call_tool(name, args):
                calls.append(name)
                body = {'allowed': True, 'hit': False, 'success': True}
                if name == 'check_build_result':
                    body = {'status': 'failed', 'build_executed': False, 'reason': 'Recompress extracted source before build'} if calls.count(name) == 1 else {'status': 'succeeded', 'artifacts_checked': True, 'build_executed': True}
                text = 'Success: packed' if name == 'compress_to_archive_tool' else json.dumps(body)
                return SimpleNamespace(content=[SimpleNamespace(text=text)])
            client.session = SimpleNamespace(call_tool=call_tool)
            _, ok = asyncio.run(client._llm_tools_loop('failed_demo', str(source), [], []))
        self.assertTrue(ok)
        self.assertIn('compress_to_archive_tool', calls)
        self.assertEqual(calls.count('check_build_result'), 2)

    def test_finishing_notice_and_tool_restriction_persist_across_requests(self):
        client = client_module.AutoRepairClient.__new__(client_module.AutoRepairClient)
        client.max_model_calls, client.model_call_count = 30, 22
        client.model_finish_reserve = 8
        client.model = 'fixture'
        sent = []
        client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: sent.append(dict(kw)))))
        messages = []
        tools = [{'function': {'name': name}} for name in ['get_failure_solution', 'apply_text_edits_tool', 'check_build_result']]
        client._request_completion(messages, tools)
        client._request_completion(messages, tools)
        self.assertEqual(len(messages), 1)
        self.assertIn('8 model requests remain', messages[0]['content'])
        self.assertEqual([t['function']['name'] for t in sent[1]['tools']], ['apply_text_edits_tool', 'check_build_result'])

    def test_exhausted_model_budget_still_validates_completed_candidate(self):
        client = client_module.AutoRepairClient.__new__(client_module.AutoRepairClient)
        client.max_model_calls = 1
        client.model_call_count = 0
        client.max_tool_rounds = 5
        client.model = 'fixture'
        client.validator_backend = 'docker'
        client.latest_build_result = None
        client._log = lambda *args: None
        tool = SimpleNamespace(id='edit-1', function=SimpleNamespace(name='apply_text_edits_tool', arguments='{}'))
        tool.model_dump = lambda: {'id': tool.id, 'type': 'function'}
        choice = SimpleNamespace(finish_reason='tool_calls', message=SimpleNamespace(content='', tool_calls=[tool]))
        client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(choices=[choice]))))
        calls = []
        async def call_tool(name, args):
            calls.append(name)
            body = {'allowed': True, 'hit': False, 'success': True}
            if name == 'check_build_result':
                body = {'status': 'succeeded', 'artifacts_checked': True, 'build_executed': True, 'candidate_sha256': 'new'}
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(body))])
        client.session = SimpleNamespace(call_tool=call_tool)
        _, ok = asyncio.run(client._llm_tools_loop('failed_demo', '/tmp/source', [], []))
        self.assertTrue(ok)
        self.assertIn('check_build_result', calls)
        self.assertEqual(client.last_actual_build['candidate_sha256'], 'new')


if __name__ == '__main__':
    unittest.main()
