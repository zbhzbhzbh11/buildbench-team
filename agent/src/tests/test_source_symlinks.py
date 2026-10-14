import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.candidate import CandidateStore, tree_sha256
from src.case_loader import Workspace, prepare
from src.common import AgentError, digest
from src.policy_guard import inventory
from src.source_tools import SourceTools


class SourceSymlinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'workspace/work/repo'
        (self.repo / 'input/src').mkdir(parents=True)
        (self.repo / 'input/src/value.c').write_bytes(b'int value = 1;\n')
        (self.repo / 'input/other.c').write_bytes(b'int other = 3;\n')
        self.alias = self.repo / 'input/alias.c'
        self.link('src/value.c', self.alias)
        self.link('src', self.repo / 'input/alias-dir', directory=True)
        (self.root / 'workspace/input').mkdir()
        (self.root / 'workspace/input/initial-build.log').write_text('error: incompatible value\n')
        self.output = self.root / 'output'

    def link(self, target, path, directory=False):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except OSError as exc:
            if os.name == 'nt' and getattr(exc, 'winerror', None) == 1314:
                self.skipTest('Windows symlink privilege unavailable; must run on Linux')
            raise

    def tools(self):
        return SourceTools(Workspace.load(self.root / 'workspace', development=False), self.output)

    def edit(self, tools):
        receipt = tools.read_file('input/src/value.c')
        return {'kind': 'edit', 'path': receipt['path'], 'expected_sha256': receipt['sha256'],
                'old_text': 'value = 1', 'new_text': 'value = 2', 'reason': 'Correct incompatible value'}

    def test_direct_controller_reaches_model_edit_and_completion_with_preserved_links(self):
        from src.tests import test_direct_controller as direct_tests
        harness = direct_tests.DirectTests()
        harness.root = self.root / 'workspace'
        harness.file = self.repo / 'input/src/value.c'
        (harness.root / 'output').mkdir()
        script = [{'action': 'read_file', 'path': 'input/src/value.c'},
                  {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/src/value.c',
                    'expected_sha256': digest(b'int value = 1;\n'), 'old_text': 'value = 1',
                    'new_text': 'value = 2', 'reason': 'Correct the observed incompatible value'}]},
                  {'action': 'finish', 'message': 'Applied source change; target build not run'}]
        with patch('socket.create_connection', side_effect=AssertionError('No network in synthetic model test')):
            report, provider, ledger = harness.run_script(script)
        self.assertEqual(len(provider.bodies), 3)
        self.assertEqual(ledger.summary()['attempts'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['modified_paths'], ['input/src/value.c'])
        self.assertEqual(report['target_validation'], 'not_run')
        self.assertEqual(harness.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(os.readlink(self.alias), 'src/value.c')
        self.assertEqual(os.readlink(self.repo / 'input/alias-dir'), 'src')
        result = json.loads((harness.root / 'output/agent-result.json').read_text())
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['modified_paths'], ['input/src/value.c'])

    def test_legacy_controller_preserves_links_through_read_edit_and_finish(self):
        from src.tests import test_runtime as runtime_tests
        harness = runtime_tests.RuntimeTests()
        harness.root = self.root / 'workspace'
        harness.file = self.repo / 'input/src/value.c'
        harness.output = harness.root / 'output/runtime'
        harness.output.mkdir(parents=True)
        script = [{'action': 'read_file', 'path': 'input/src/value.c'},
                  {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/src/value.c',
                    'expected_sha256': digest(b'int value = 1;\n'), 'old_text': 'value = 1',
                    'new_text': 'value = 2', 'reason': 'Correct the observed incompatible value'}]},
                  {'action': 'finish', 'message': 'Applied source change; target build not run'}]
        with patch('socket.create_connection', side_effect=AssertionError('No network in synthetic model test')), \
             patch('subprocess.Popen', side_effect=AssertionError('No external process in synthetic controller test')):
            report, provider, ledger = harness.run_script(script, rag_enabled=False)
        self.assertEqual(len(provider.bodies), 3)
        self.assertEqual(ledger.summary()['attempts'], 3)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['modified_paths'], ['input/src/value.c'])
        self.assertEqual(harness.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(os.readlink(self.alias), 'src/value.c')
        self.assertEqual(os.readlink(self.repo / 'input/alias-dir'), 'src')
        self.assertEqual(json.loads((harness.root / 'output/agent-result.json').read_text())['status'], 'completed')

    def test_first_read_of_cold_symlinks_is_not_mistaken_for_link_mutation(self):
        for load in (lambda: inventory(self.repo, 'input'),
                     lambda: Workspace.load(self.root / 'workspace', development=False).baseline):
            for path in (self.alias, self.repo / 'input/alias-dir'):
                os.utime(path, ns=(1, 1), follow_symlinks=False)
            state = load()
            self.assertEqual(state['input/alias.c'], {'link': 'src/value.c'})
            self.assertEqual(state['input/alias-dir'], {'link': 'src'})

    def test_atime_only_updates_do_not_change_link_identity_on_any_mount(self):
        from types import SimpleNamespace
        from src.policy_guard import source_alias, source_link
        original = Path.lstat
        reads = 0
        def observed(path, *args, **kwargs):
            nonlocal reads
            info = original(path, *args, **kwargs)
            if path != self.alias:
                return info
            reads += 1
            fields = {name: getattr(info, name) for name in dir(info) if name.startswith('st_')}
            fields.update(st_atime=info.st_atime + reads, st_atime_ns=info.st_atime_ns + reads * 1000000000)
            return SimpleNamespace(**fields)
        with patch.object(Path, 'lstat', observed):
            self.assertEqual(source_alias(self.repo, 'input/alias.c', 'input'), self.repo / 'input/src/value.c')
            self.assertEqual(source_link(self.repo, 'input/alias.c', 'input'), {'link': 'src/value.c'})

    def test_formal_load_listing_edit_snapshot_and_replay_preserve_file_and_directory_links(self):
        tools = self.tools()
        state = inventory(self.repo, 'input')
        self.assertEqual(state['input/alias.c'], {'link': 'src/value.c'})
        self.assertEqual(state['input/alias-dir'], {'link': 'src'})
        self.assertNotIn('input/alias-dir/value.c', state)
        self.assertEqual(tools.store.baseline_sha256, tree_sha256(state))
        self.assertEqual({x['path'] for x in tools.list_files()['files']}, set(state))
        matches = tools.search_text('value', 'input/*')['matches']
        self.assertEqual([x['path'] for x in matches], ['input/src/value.c'])
        tools.apply_edits([self.edit(tools)])
        self.assertEqual(tools.candidate()['modified_paths'], ['input/src/value.c'])
        destination = self.root / 'replay'
        result = tools.replay(destination)
        self.assertEqual(result['candidate_sha256'], tools.candidate()['candidate_sha256'])
        self.assertEqual(inventory(destination, 'input'), inventory(self.repo, 'input'))
        self.assertEqual(os.readlink(destination / 'input/alias.c'), 'src/value.c')
        self.assertEqual(os.readlink(destination / 'input/alias-dir'), 'src')
        restarted = self.tools()
        self.assertEqual(restarted.store.baseline_sha256, tree_sha256(state))
        self.assertEqual(restarted.store.baseline_content('input/src/value.c'), b'int value = 1;\n')

    def test_alias_read_hint_does_not_grant_target_coverage_and_alias_writes_reject(self):
        tools = self.tools()
        for alias in ('input/alias.c', 'input/alias-dir/value.c'):
            with self.subTest(alias=alias), self.assertRaises(AgentError) as caught:
                tools.read_file(alias)
            self.assertEqual(caught.exception.refusal['resolved_path'], 'input/src/value.c')
        version = digest(b'int value = 1;\n')
        edit = {'kind': 'edit', 'path': 'input/src/value.c', 'expected_sha256': version,
                'old_text': 'value = 1', 'new_text': 'value = 2', 'reason': 'Correct value'}
        with self.assertRaises(AgentError):
            tools.apply_edits([edit])
        tools.read_file('input/src/value.c')
        for alias in ('input/alias.c', 'input/alias-dir/value.c'):
            with self.subTest(alias=alias), self.assertRaises(AgentError):
                tools.apply_edits([{**edit, 'path': alias}])
        with self.assertRaises(AgentError):
            tools.apply_edits([{'kind': 'create', 'path': 'input/alias-dir/new.c',
                               'content': 'int new_value;\n', 'reason': 'New helper'}])
        self.assertEqual((self.repo / 'input/src/value.c').read_bytes(), b'int value = 1;\n')

    def test_relative_parent_target_inside_prefix_is_preserved(self):
        self.link('../other.c', self.repo / 'input/src/parent.c')
        tools = self.tools()
        self.assertEqual(tools.store.baseline['input/src/parent.c'], {'link': '../other.c'})
        tools.replay(self.root / 'parent-replay')

    def test_absolute_external_prefix_escape_and_cycles_are_rejected(self):
        (self.root / 'workspace/work/outside.c').write_bytes(b'int outside_repo;\n')
        (self.repo / 'outside.c').write_bytes(b'int outside_prefix;\n')
        for target in (str(self.repo / 'input/other.c'), '../../outside.c', '../outside.c',
                       'alias.c', 'alias-dir/../alias.c'):
            self.alias.unlink()
            self.link(target, self.alias)
            with self.subTest(target=target), self.assertRaises(AgentError):
                inventory(self.repo, 'input')
        self.assertEqual((self.repo / 'outside.c').read_bytes(), b'int outside_prefix;\n')
        self.assertEqual((self.root / 'workspace/work/outside.c').read_bytes(), b'int outside_repo;\n')

    def test_internal_links_cannot_target_protected_paths(self):
        (self.repo / 'input/.env').write_text('secret-placeholder')
        (self.repo / 'input/.git').mkdir()
        (self.repo / 'input/.git/config').write_text('private-placeholder')
        for target in ('.env', '.git/config'):
            self.alias.unlink()
            self.link(target, self.alias)
            with self.subTest(target=target), self.assertRaises(AgentError):
                inventory(self.repo, 'input')

    def test_link_chain_cannot_hide_absolute_target_or_cycle(self):
        self.alias.unlink()
        self.link('chain.c', self.alias)
        chain = self.repo / 'input/chain.c'
        self.link(str(self.repo / 'input/other.c'), chain)
        with self.assertRaises(AgentError):
            inventory(self.repo, 'input')
        chain.unlink()
        self.link('alias.c', chain)
        with self.assertRaises(AgentError):
            inventory(self.repo, 'input')

    def test_changed_deleted_added_or_replaced_links_cannot_be_candidates(self):
        for mutation in ('changed', 'deleted', 'added', 'regular'):
            tools = self.tools()
            if mutation == 'added':
                extra = self.repo / 'input/extra.c'
                self.link('other.c', extra)
            else:
                self.alias.unlink()
                if mutation == 'changed': self.link('other.c', self.alias)
                if mutation == 'regular': self.alias.write_text('int alias;\n')
            with self.subTest(mutation=mutation), self.assertRaises(AgentError):
                tools.candidate()
            with self.subTest(mutation=mutation), self.assertRaises(AgentError):
                tools.replay(self.root / ('replay-' + mutation))
            if mutation == 'added': extra.unlink()
            elif mutation != 'deleted': self.alias.unlink()
            if mutation != 'added': self.link('src/value.c', self.alias)

    def test_snapshot_rechecks_link_identity_before_publishing_manifest(self):
        from src.common import atomic_write
        def replace_link(path, data, *args):
            self.alias.unlink()
            self.link('other.c', self.alias)
            return atomic_write(path, data, *args)
        with patch('src.candidate.atomic_write', side_effect=replace_link):
            with self.assertRaises(AgentError): self.tools()
        self.assertFalse((self.output / 'source-state/baseline.json').exists())

    def test_replay_rechecks_parent_after_loading_snapshot_bytes(self):
        tools = self.tools()
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'value.c').write_bytes(b'int protected = 9;\n')
        destination = self.root / 'replay-race'
        original = tools.store.baseline_content
        def swap(relative):
            data = original(relative)
            if relative == 'input/src/value.c':
                directory = destination / 'input/src'
                if directory.exists(): directory.rmdir()
                self.link(outside, directory, directory=True)
            return data
        with patch.object(tools.store, 'baseline_content', side_effect=swap):
            with self.assertRaises(AgentError): tools.replay(destination)
        self.assertEqual((outside / 'value.c').read_bytes(), b'int protected = 9;\n')

    def test_recovery_rejects_swapped_parent_then_restores_only_owned_regular_file(self):
        tools = self.tools()
        edit = self.edit(tools)
        publish = tools._publish
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'value.c').write_bytes(b'int protected = 9;\n')
        source = self.repo / 'input/src'
        moved = self.repo / 'input/saved-src'
        def swap_after_publish(directory, entry, side):
            publish(directory, entry, side)
            source.rename(moved)
            self.link(outside, source, directory=True)
            raise OSError('Synthetic concurrent directory replacement')
        with patch.object(tools, '_publish', side_effect=swap_after_publish):
            with self.assertRaises((AgentError, OSError)): tools.apply_edits([edit])
        with self.assertRaises(AgentError): tools.recover()
        self.assertEqual((outside / 'value.c').read_bytes(), b'int protected = 9;\n')
        source.unlink()
        moved.rename(source)
        tools.recover()
        self.assertEqual((source / 'value.c').read_bytes(), b'int value = 1;\n')
        self.assertEqual(os.readlink(self.alias), 'src/value.c')

    def test_development_prepare_copies_links_without_dereferencing(self):
        log = self.root / 'log'
        log.write_text('error\n')
        ws = prepare(self.repo / 'input', log, self.root / 'development')
        self.assertEqual(os.readlink(ws.repo / 'alias.c'), 'src/value.c')
        self.assertEqual(os.readlink(ws.repo / 'alias-dir'), 'src')
        self.assertEqual(inventory(ws.repo), inventory(self.repo / 'input'))


class OrdinaryInventoryCompatibilityTests(unittest.TestCase):
    def test_regular_inventory_and_digest_format_are_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a.c').write_bytes(b'int value;\n')
            expected = {'a.c': {'sha256': digest(b'int value;\n'),
                                'mode': stat.S_IMODE((root / 'a.c').stat().st_mode)}}
            self.assertEqual(inventory(root), expected)
            expected_hash = digest(json.dumps(expected, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode())
            self.assertEqual(tree_sha256(expected), expected_hash)


if __name__ == '__main__':
    unittest.main()
