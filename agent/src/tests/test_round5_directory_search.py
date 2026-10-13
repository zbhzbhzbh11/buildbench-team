"""Inventory-bounded directory searches through real source and native tools."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.common import AgentError, digest, write_json
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.policy_guard import MAX_FILE_BYTES, inventory
from src.source_tools import SourceTools
from src.tests import test_runtime as runtime_fixture
from src.tests.test_repair_workflow import diagnosis


def retain_evidence(name, provider, report, audit, observations):
    destination = os.environ.get('BUILD_BENCH_ROUND5_DIRECTORY_EVIDENCE_DIR')
    if destination:
        target = Path(destination) / name
        target.mkdir(parents=True, exist_ok=True)
        for index, body in enumerate(provider.bodies, 1):
            (target / f'{index:02d}.request.json').write_bytes(body)
        write_json(target / 'report.json', report)
        write_json(target / 'observations.json', observations)
        (target / 'history.json').write_bytes(audit)


class DirectorySourceSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        (self.repo / 'input').mkdir(parents=True)
        self.tools = SourceTools(SimpleNamespace(repo=self.repo, prefix='input'), self.root / 'audit')

    def source(self, path, content):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return target

    def test_known_directories_search_recursively_in_renamed_reordered_inventories(self):
        for count, directory, filename, reverse in (
                (39, 'input/recipes/deep', 'invoke.task', False),
                (97, 'input/alternate/layout', 'launch.source', True)):
            if reverse:
                self.setUp()
            with self.subTest(count=count, directory=directory):
                paths = [(f'{directory}/{filename}', 'OPTION_MARKER first\n'),
                         (f'{directory}/nested/second.txt', 'OPTION_MARKER second\n'),
                         (f'{directory}-other/decoy.txt', 'OPTION_MARKER decoy\n')]
                paths += [(f'input/noise{count}/item{i:03}.txt', 'unrelated\n') for i in range(count - 3)]
                for path, content in reversed(paths) if reverse else paths:
                    self.source(path, content)
                self.assertEqual(len(inventory(self.repo, 'input')), count)
                for pattern in (directory, directory + '/'):
                    result = self.tools.search_text('OPTION_MARKER', pattern)
                    self.assertEqual([item['path'] for item in result['matches']],
                                     sorted([f'{directory}/{filename}', f'{directory}/nested/second.txt']))
                    self.assertEqual(result['pattern'], pattern)
                    self.assertEqual((result.get('matched_files'), result.get('searched_files'), result.get('skipped_files')), (2, 2, 0))

    def test_glob_and_exact_file_results_keep_existing_path_matching(self):
        self.source('input/recipe/root.txt', 'TOKEN root\n')
        self.source('input/recipe/nested/detail.txt', 'TOKEN nested\n')
        self.source('input/recipe/nested/other.c', 'TOKEN other\n')
        cases = [('input/recipe/root.txt', ['input/recipe/root.txt']),
                 ('input/recipe/*.txt', ['input/recipe/nested/detail.txt', 'input/recipe/root.txt']),
                 ('input/recipe/*/other.[ch]', ['input/recipe/nested/other.c']),
                 ('*.txt', ['input/recipe/nested/detail.txt', 'input/recipe/root.txt'])]
        for pattern, expected in cases:
            with self.subTest(pattern=pattern):
                result = self.tools.search_text('TOKEN', pattern)
                self.assertEqual([item['path'] for item in result['matches']], expected)
                self.assertEqual(result.get('matched_files'), len(expected))

    def test_no_matching_files_and_no_content_hits_have_distinct_honest_counts(self):
        self.source('input/recipe/visible.txt', 'ordinary current text\n')
        absent = self.tools.search_text('MISSING', 'input/unknown')
        searched = self.tools.search_text('MISSING', 'input/recipe')
        self.assertEqual(absent['matches'], [])
        self.assertEqual(searched['matches'], [])
        self.assertEqual((absent.get('matched_files'), absent.get('searched_files')), (0, 0))
        self.assertEqual((searched.get('matched_files'), searched.get('searched_files')), (1, 1))
        with self.assertRaisesRegex(AgentError, 'observation'):
            self.tools.validate_edits([{'kind': 'edit', 'path': 'input/recipe/visible.txt',
                'expected_sha256': digest(b'ordinary current text\n'), 'old_text': 'ordinary',
                'new_text': 'updated', 'reason': 'No source fragment was returned'}])

    def test_binary_non_utf8_and_oversized_matches_are_skipped_not_searched(self):
        self.source('input/recipe/a.txt', 'TOKEN valid\n')
        self.source('input/recipe/binary.bin', b'TOKEN\0binary')
        self.source('input/recipe/encoding.txt', b'TOKEN\xff')
        self.source('input/recipe/large.txt', b'TOKEN' + b'x' * MAX_FILE_BYTES)
        result = self.tools.search_text('TOKEN', 'input/recipe')
        self.assertEqual([item['path'] for item in result['matches']], ['input/recipe/a.txt'])
        self.assertEqual((result.get('matched_files'), result.get('searched_files'), result.get('skipped_files')), (4, 1, 3))
        self.assertFalse(result['truncated'])

    def test_directory_search_never_resolves_unknown_outside_or_parent_paths(self):
        self.source('input/recipe/visible.txt', 'TOKEN permitted\n')
        self.source('outside/secret.txt', 'TOKEN outside permitted root\n')
        (self.root / 'external.txt').write_text('TOKEN external\n', encoding='utf-8')
        for pattern in ('outside', 'outside/*', '../', '../*', 'input/../outside', 'input//recipe',
                        '/input/recipe', str(self.root), 'input/recipe/unknown', 'input/recipe/*/'):
            with self.subTest(pattern=pattern):
                result = self.tools.search_text('TOKEN', pattern)
                self.assertEqual(result['matches'], [])
                self.assertEqual((result.get('matched_files'), result.get('searched_files')), (0, 0))
        self.assertEqual([x['path'] for x in self.tools.search_text('TOKEN', 'input')['matches']],
                         ['input/recipe/visible.txt'])

    def test_directory_symlink_cannot_expand_search_into_external_source(self):
        outside = self.root / 'external'
        outside.mkdir()
        (outside / 'secret.txt').write_text('TOKEN secret\n', encoding='utf-8')
        try:
            os.symlink(outside, self.repo / 'input/linked', target_is_directory=True)
        except OSError as exc:
            if os.name == 'nt' and getattr(exc, 'winerror', None) == 1314:
                self.skipTest('Windows lacks symlink privilege; run in WSL')
            raise
        with self.assertRaisesRegex(AgentError, 'links|reparse'):
            self.tools.search_text('TOKEN', 'input/linked')

    def test_directory_hit_keeps_unicode_offsets_crlf_hash_and_fragment_only_edits(self):
        text = '前言🙂\r\nENABLE_OLD = 1\r\n' + 'hidden tail ' * 80 + '\r\n'
        target = self.source('input/recipe/action.txt', text)
        matches = self.tools.search_text('ENABLE_OLD', 'input/recipe')['matches']
        self.assertEqual([item['path'] for item in matches], ['input/recipe/action.txt'])
        match = matches[0]
        self.assertEqual((match['line'], match['offset'], match['end_offset']), (2, 5, 21))
        self.assertEqual(match['text'], 'ENABLE_OLD = 1\r\n')
        self.assertEqual(match['sha256'], digest(text.encode('utf-8')))
        edit = {'kind': 'edit', 'path': 'input/recipe/action.txt', 'expected_sha256': match['sha256'],
                'old_text': 'ENABLE_OLD', 'new_text': 'ENABLE_NEW', 'reason': 'Observed option spelling'}
        with self.assertRaisesRegex(AgentError, 'complete current source'):
            self.tools.validate_edits([{'kind': 'replace', 'path': edit['path'],
                'expected_sha256': match['sha256'], 'content': 'replaced\r\n', 'reason': 'Must read full original'}])
        self.tools.apply_edits([edit])
        self.assertEqual(target.read_bytes(), text.replace('ENABLE_OLD', 'ENABLE_NEW').encode('utf-8'))
        with self.assertRaisesRegex(AgentError, 'stale'):
            self.tools.validate_edits([{**edit, 'old_text': 'ENABLE_NEW', 'new_text': 'ENABLE_NEXT'}])

    def test_truncated_directory_search_keeps_cap_and_counts_only_attempted_files(self):
        self.source('input/recipe/a.txt', 'TOKEN\n' * 201)
        self.source('input/recipe/z.txt', 'TOKEN later\n')
        result = self.tools.search_text('TOKEN', 'input/recipe')
        self.assertTrue(result['truncated'])
        self.assertEqual(len(result['matches']), 200)
        self.assertEqual(result['matches'][-1]['line'], 200)
        self.assertEqual((result.get('matched_files'), result.get('searched_files'), result.get('skipped_files')), (2, 1, 0))
        with self.assertRaisesRegex(AgentError, 'complete current source'):
            self.tools.validate_edits([{'kind': 'replace', 'path': 'input/recipe/a.txt',
                'expected_sha256': digest(('TOKEN\n' * 201).encode()), 'content': 'updated\n',
                'reason': 'Search truncation does not cover the original'}])

    def test_list_files_keeps_lexical_prefix_and_pagination_contract(self):
        self.source('input/recipe/a.txt', 'a\n')
        self.source('input/recipe/deep/b.txt', 'b\n')
        self.source('input/recipe-other/c.txt', 'c\n')
        first = self.tools.list_files('input/recipe/', limit=1)
        second = self.tools.list_files('input/recipe/', offset=first['next_offset'], limit=1)
        self.assertEqual([x['path'] for x in first['files']], ['input/recipe/a.txt'])
        self.assertEqual([x['path'] for x in second['files']], ['input/recipe/deep/b.txt'])
        self.assertEqual((second['next_offset'], second['total'], second['complete']), (None, 2, True))
        self.assertEqual(self.tools.list_files('input/recipe')['total'], 3)


class NativeDirectorySearchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.root / 'work/repo'
        self.directory = 'input/recipes/deep'
        self.path = self.directory + '/invoke.task'
        target = self.repo / self.path
        target.parent.mkdir(parents=True)
        target.write_bytes(b'OPTION_MARKER current discriminator\n')
        self.observations = []
        self.context = None

    def gap_diagnosis(self, pattern=None):
        data = diagnosis('fill_gap')
        data['gaps'] = [{'id': 'directory-gap', 'question': 'Does the current helper select this option?',
            'target': {'tool': 'search_text', 'query': 'OPTION_MARKER', 'pattern': pattern or self.directory},
            'expected_discriminator': 'Current helper option text, or an explicitly empty search scope.', 'status': 'open'}]
        return data

    def run_native(self, script, **options):
        real_observe = ContextManager.observe
        def observe(manager, name, args, receipt):
            shown, novelty = real_observe(manager, name, args, receipt)
            self.context = manager
            self.observations.append({'action': name, 'arguments': deepcopy(args),
                'receipt': deepcopy(receipt), 'shown': deepcopy(shown), 'novelty': deepcopy(novelty)})
            return shown, novelty
        with patch.object(ContextManager, 'observe', observe):
            result = self.fixture.run_script(script,
                protocol_profile='deepseek' if options.get('native_chat') else 'openai', **options)
        report, provider, _ = result
        retain_evidence(self._testMethodName + ('-chat' if options.get('native_chat') else '-responses'),
            provider, report, (self.fixture.output / 'history.json').read_bytes(), self.observations)
        return result

    def test_actual_registered_directory_gap_keeps_exact_target_native_wire_and_source_visibility(self):
        for native_chat in (False, True):
            if native_chat:
                self.setUp()
            with self.subTest(native_chat=native_chat):
                search = {'action': 'search_text', 'query': 'OPTION_MARKER', 'pattern': self.directory,
                          'evidence': {'gap_id': 'directory-gap', 'reason': 'Inspect accepted exact directory scope'}}
                def inspect(history):
                    return {'action': 'finish', 'message': 'Directory discriminator observed; no target build run'}
                report, provider, ledger = self.run_native([
                    {'action': 'read_file', 'path': 'input/main.c'},
                    {'action': 'record_diagnosis', 'diagnosis': self.gap_diagnosis()},
                    {**search, 'pattern': self.directory + '/'}, search, inspect],
                    native_chat=native_chat, max_attempts=8)
                receipts = [x['receipt'] for x in self.observations]
                self.assertEqual(receipts[2]['error_code'], 'evidence_action_does_not_match_gap_target')
                self.assertTrue(receipts[3]['ok'])
                self.assertEqual([x['path'] for x in receipts[3]['matches']], [self.path])
                self.assertEqual(receipts[3]['matched_files'], 1)
                self.assertIn('OPTION_MARKER current discriminator', json.dumps(provider.histories[4]))
                self.context.require_visible_edit([{'kind': 'edit', 'path': self.path,
                    'expected_sha256': digest(b'OPTION_MARKER current discriminator\n'),
                    'old_text': 'OPTION_MARKER', 'new_text': 'OPTION_UPDATED'}])
                observation = report['workflow']['gap_observations']['directory-gap']
                self.assertEqual(observation['target']['pattern'], self.directory)
                self.assertEqual(observation['source_versions'], {self.path: digest(b'OPTION_MARKER current discriminator\n')})
                self.assertEqual(report['workflow']['open_gap_ids'], ['directory-gap'])
                self.assertEqual(report['candidate']['modified_paths'], [])
                self.assertEqual(report['candidate']['verification_status'], 'unverified')
                self.assertEqual(ledger.summary()['attempts'], 5)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                expected = ('search_text', 'record_diagnosis', 'finish')
                wire = json.loads(provider.bodies[3])
                names = [x['function']['name'] if native_chat else x['name'] for x in wire['tools']]
                self.assertEqual(names, list(expected))
                self.assertEqual(provider.bodies[3], provider.prepare(SYSTEM, provider.histories[3],
                    provider.output_limits[3], allowed_tools=expected))
                self.context.rebuild(2, {'remaining_calls': 8, 'allowed_tools': ['finish'], 'context_history_byte_limit': 2000})
                with self.assertRaisesRegex(AgentError, 'omits edit source'):
                    self.context.require_visible_edit([{'kind': 'edit', 'path': self.path,
                        'expected_sha256': digest(b'OPTION_MARKER current discriminator\n'),
                        'old_text': 'OPTION_MARKER', 'new_text': 'OPTION_UPDATED'}])

    def test_unmatched_query_directory_observation_tracks_hash_for_resolution_and_new_search(self):
        self.fixture.file.write_bytes(b'int value = 1;\n')
        data = self.gap_diagnosis()
        data['gaps'][0]['target']['query'] = 'ABSENT_MARKER'
        report, _, _ = self.run_native([
            {'action': 'read_file', 'path': 'input/main.c'},
            {'action': 'record_diagnosis', 'diagnosis': data},
            {'action': 'search_text', 'query': 'ABSENT_MARKER', 'pattern': self.directory,
                'evidence': {'gap_id': 'directory-gap', 'reason': 'Check absence in accepted source scope'}},
            {'action': 'finish', 'message': 'Empty current content result is evidence, not a repair'}], max_attempts=8)
        observation = report['workflow']['gap_observations']['directory-gap']
        self.assertEqual(observation['source_versions'], {self.path: digest(b'OPTION_MARKER current discriminator\n')})
        resolved = deepcopy(data['gaps'][0])
        resolved.update(status='answered', resolution='Current UTF-8 helper was searched without the marker')
        self.context.require_visible_diagnosis({'gaps': [resolved]})
        (self.repo / self.path).write_bytes(b'OPTION_MARKER changed source\n')
        self.context.sync({p: item['sha256'] for p, item in inventory(self.repo, 'input').items()})
        with self.assertRaisesRegex(AgentError, 'gap_resolution_requires_target_evidence'):
            self.context.require_visible_diagnosis({'gaps': [resolved]})
        tools = SourceTools(SimpleNamespace(repo=self.repo, prefix='input'), self.fixture.root / 'second-audit')
        receipt = {'ok': True, **tools.search_text('ABSENT_MARKER', self.directory)}
        shown, novelty = self.context.observe('search_text', {'query': 'ABSENT_MARKER', 'pattern': self.directory}, receipt)
        self.assertEqual(novelty['new_search_results'], 1)
        self.assertFalse(shown.get('cached', False))

    def test_illegal_diagnosis_never_registers_or_authorizes_directory_gap(self):
        invalid = self.gap_diagnosis()
        invalid['stage'] = 'invented-stage'
        report, _, _ = self.run_native([
            {'action': 'read_file', 'path': 'input/main.c'},
            {'action': 'record_diagnosis', 'diagnosis': invalid},
            {'action': 'search_text', 'query': 'OPTION_MARKER', 'pattern': self.directory,
                'evidence': {'gap_id': 'directory-gap', 'reason': 'Invalid judgment supplies no authorization'}},
            {'action': 'finish', 'message': 'Invalid judgment remains unresolved'}], max_attempts=8)
        self.assertEqual(report['workflow']['gaps'], [])
        self.assertEqual(report['workflow']['gap_observations'], {})
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertTrue(any(not x['receipt'].get('ok') for x in self.observations if x['action'] == 'search_text'))
