"""Offline investigation-to-action and ABI boundary regressions.

Fake providers only. Synthetic edits never contain historical repair patches.
"""
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.file_tools import Files
from src.debian_tools import log_excerpt
from test_investigation_progress import response


class DiagnosisRegression(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        for name in ('input', 'work/repo', 'output'):
            (self.root / name).mkdir(parents=True)
        (self.root / 'input/case.json').write_text(json.dumps({'case_id': 'synthetic-diagnosis',
            'platform': {'source_arch': 'amd64', 'target_arch': 'arm64'}}))
        (self.root / 'input/initial-build.log').write_text('error: synthetic unresolved link\n')
        self.repo = self.root / 'work/repo'
        self.probe = self.repo / 'probe'
        self.probe.write_bytes(b'old\n')
        self.ctx = CaseContext.load(self.root)

    def test_fresh_reads_receive_checkpoint_and_can_reach_guarded_edit(self):
        for i in range(30):
            (self.repo / ('fact' + str(i))).write_text('new independent fact ' + str(i))
        client = AutoRepairClient(self.ctx, None, max_rounds=30)
        class Investigator:
            reads = 0
            edited = False
            def request(provider, items, tools, stage, force=None):
                if force:
                    return response('finish', {'summary': 'unresolved at hard cap'}, 'forced')
                checkpoints = [json.loads(m['content']) for m in items if m.get('role') == 'user'
                    and m['content'].startswith('{') and json.loads(m['content']).get('type') == 'investigation_checkpoint']
                if checkpoints and not provider.edited:
                    provider.edited = True
                    return response('apply_edits', {'file_path': 'probe',
                        'expected_hash': client.files.read('probe')['sha256'],
                        'edits': [{'old_text': 'old', 'new_text': 'new'}]}, 'synthetic-edit')
                if provider.edited:
                    return response('finish', {'summary': 'synthetic edit remains unverified'}, 'active')
                name = 'fact' + str(provider.reads)
                provider.reads += 1
                return response('get_file_content_tool', {'file_path': name}, name)
        client.provider = Investigator()
        result = client.run()
        self.assertEqual(self.probe.read_bytes(), b'new\n')
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertFalse(result['valid_repair'])

    def test_checkpoint_is_advisory_and_does_not_expand_round_budget(self):
        seen = []
        for i in range(30): (self.repo / ('fact' + str(i))).write_text(str(i))
        class Reader:
            def request(provider, items, tools, stage, force=None):
                seen.append({'items': json.loads(json.dumps(items)), 'tools': {t['name'] for t in tools}})
                if force: return response('finish', {'summary': 'unresolved'}, 'end')
                return response('get_file_content_tool', {'file_path': 'fact' + str(len(seen)-1)}, 'r'+str(len(seen)))
        result = AutoRepairClient(self.ctx, Reader()).run()
        checkpoints = [json.loads(m['content']) for m in seen[-1]['items'] if m.get('role') == 'user'
            and m['content'].startswith('{') and json.loads(m['content']).get('type') == 'investigation_checkpoint']
        self.assertEqual([x['remaining_rounds'] for x in checkpoints], [20, 10])
        self.assertIn('get_file_content_tool', seen[10]['tools'])
        self.assertIn('apply_edits', seen[10]['tools'])
        self.assertEqual(len(seen), 31)
        self.assertEqual(result['stop_reason'], 'forced_finish_round_limit')
        self.assertEqual(self.probe.read_bytes(), b'old\n')

    def replay_readonly(self, label):
        fixture = json.loads(pathlib.Path(__file__).with_name('fixtures').joinpath('diagnosis-v34-readonly.json').read_text())
        case = next(c for c in fixture['cases'] if label in c['case_id'])
        reads = []; results = {}
        for turn in case['turns']:
            outputs = []
            for archived in turn['calls']:
                self.assertNotIn(archived['name'], ('modify_file_tool', 'apply_edits', 'finish', 'check_build_result'))
                results[archived['call_id']] = archived
                outputs.append({k: v for k, v in archived.items() if k != 'result'})
            reads.append({'status': 'completed', 'output': outputs, 'usage': {'input_tokens': 1, 'output_tokens': 1}})
        # Extra synthetic evidence makes the 9-turn raa prefix reach a checkpoint.
        reads.append(response('get_file_content_tool', {'file_path': 'probe'}, 'probe-read'))
        client = AutoRepairClient(self.ctx, None)
        iterator = iter(reads); dispatch = client.dispatch; edited = False
        class Replay:
            def request(provider, items, tools, stage, force=None):
                nonlocal edited
                if force: return response('finish', {'summary': 'forced unresolved'}, 'forced')
                if any(e.get('checkpoint') for e in client.events) and not edited:
                    edited = True
                    return response('apply_edits', {'file_path': 'probe', 'expected_hash': client.files.read('probe')['sha256'],
                        'edits': [{'old_text': 'old', 'new_text': 'new'}]}, 'synthetic-edit')
                if edited: return response('finish', {'summary': 'synthetic only'}, 'active')
                return next(iterator)
        def archived_dispatch(name, raw):
            for c in results.values():
                if c['name'] == name and c['arguments'] == raw: return c['result']
            return dispatch(name, raw)
        client.provider = Replay()
        with patch.object(client, 'dispatch', side_effect=archived_dispatch): result = client.run()
        self.assertEqual(self.probe.read_bytes(), b'new\n')
        self.assertEqual(result['stop_reason'], 'model_finish')
        self.assertEqual(result['build_status'], 'unverified')
        self.assertFalse(result['valid_repair'])

    def test_archived_libunwind_readonly_prefix_reaches_action_checkpoint(self):
        self.replay_readonly('libunwind-')

    def test_archived_raa_readonly_prefix_reaches_action_checkpoint(self):
        self.replay_readonly('libbpp-raa-')

    def test_rejected_symbol_edit_can_be_corrected_without_losing_original_contract(self):
        (self.repo / 'debian').mkdir()
        symbols = self.repo / 'debian/libfixture.symbols'
        original = 'libfixture.so.1 libfixture #MINVER#\n required@Base 1.0\n'
        symbols.write_text(original)
        client = AutoRepairClient(self.ctx, None)
        class Corrector:
            turn = 0
            def request(provider, items, tools, stage, force=None):
                provider.turn += 1
                if provider.turn == 1:
                    return response('apply_edits', {'file_path': 'debian/libfixture.symbols',
                        'expected_hash': client.files.read('debian/libfixture.symbols')['sha256'],
                        'edits': [{'old_text': ' required@Base 1.0\n', 'new_text': ''}]}, 'bad-symbol-edit')
                if provider.turn == 2:
                    failure = json.loads(items[-1]['output'])
                    if failure.get('success') is False and 'symbol_requirements_must_be_preserved' in failure.get('reason', ''):
                        return response('apply_edits', {'file_path': 'probe', 'expected_hash': client.files.read('probe')['sha256'],
                            'edits': [{'old_text': 'old', 'new_text': 'new'}]}, 'correct-source')
                return response('finish', {'summary': 'synthetic fix, ABI contract retained'}, 'end')
        client.provider = Corrector()
        result = client.run()
        self.assertEqual(symbols.read_text(), original)
        self.assertEqual(self.probe.read_bytes(), b'new\n')
        self.assertEqual(result['changed_paths'], ['probe'])
        self.assertEqual(result['stop_reason'], 'model_finish')


class SymbolRequirements(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = pathlib.Path(temporary.name)
        (self.repo / 'debian').mkdir()
        self.path = self.repo / 'debian/libfixture1.symbols.amd64'
        self.original = 'libfixture.so.1 libfixture1 #MINVER#\n required_api@Base 1.0\n other_api@Base 1.0\n'
        self.path.write_bytes(self.original.encode())
        self.files = Files(self.repo)

    def test_full_replacement_cannot_remove_required_symbols(self):
        with self.assertRaisesRegex(ValueError, 'symbol_requirements_must_be_preserved'):
            self.files.replace('debian/libfixture1.symbols.amd64',
                self.original.replace(' required_api@Base 1.0\n', ''), self.files.read('debian/libfixture1.symbols.amd64')['sha256'])
        self.assertEqual(self.path.read_bytes(), self.original.encode())

    def test_atomic_edits_cannot_weaken_tags_versions_or_remove_requirements(self):
        for new in ['', ' (optional)required_api@Base 1.0\n',
                    ' (arch=arm64)required_api@Base 1.0\n', ' required_api@Base 1.1\n']:
            self.path.write_bytes(self.original.encode())
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, 'symbol_requirements_must_be_preserved'):
                self.files.apply_edits('debian/libfixture1.symbols.amd64',
                    self.files.read('debian/libfixture1.symbols.amd64')['sha256'],
                    [{'old_text': ' required_api@Base 1.0\n', 'new_text': new}])
            self.assertEqual(self.path.read_bytes(), self.original.encode())

    def test_both_debian_symbols_names_are_protected(self):
        self.path.rename(self.repo / 'debian/libfixture1.symbols')
        with self.assertRaisesRegex(ValueError, 'symbol_requirements_must_be_preserved'):
            self.files.replace('debian/libfixture1.symbols', self.original.replace(' required_api@Base 1.0\n', ''),
                self.files.read('debian/libfixture1.symbols')['sha256'])

    def test_additions_and_comment_changes_keep_existing_requirements(self):
        new = '# retained ABI contract\n' + self.original + ' new_api@Base 1.1\n'
        receipt = self.files.replace('debian/libfixture1.symbols.amd64', new,
            self.files.read('debian/libfixture1.symbols.amd64')['sha256'])
        self.assertTrue(receipt['changed'])
        self.assertIn(b' required_api@Base 1.0\n', self.path.read_bytes())


class CausalLogContext(unittest.TestCase):
    def excerpt(self, lines):
        with tempfile.TemporaryDirectory() as temporary:
            path = pathlib.Path(temporary) / 'build.log'
            path.write_text('\n'.join(lines) + '\n')
            return log_excerpt(path)

    def test_hidden_link_diagnostic_precedes_generic_final_link_failure(self):
        result = self.excerpt(['compile complete',
            '/usr/bin/ld: app: hidden symbol `helper` in libcompiler.a(x.o) is referenced by DSO',
            '/usr/bin/ld: final link failed: bad value', 'make: *** Error 2'])
        self.assertEqual(result['first_error']['line'], 2)
        self.assertIn('hidden symbol', result['first_error']['text'])

    def test_warning_and_setup_probe_do_not_displace_explicit_build_error(self):
        result = self.excerpt(['dpkg-source: warning: failed to verify signature on ./fixture.dsc',
            '/var/lib/dpkg/info/base-files.postinst: helper: not found', 'compilation succeeded',
            'dpkg-gensymbols: error: some symbols or patterns disappeared in the symbols file',
            'make: *** Error 2'])
        self.assertEqual(result['first_error']['line'], 4)
        self.assertIn('warning: failed to verify', result['excerpt'])
        self.assertIn('helper: not found', result['excerpt'])

    def test_not_found_remains_failure_evidence_without_explicit_error(self):
        result = self.excerpt(['setup', 'compiler: not found'])
        self.assertEqual(result['first_error']['line'], 2)

    def test_missing_compiler_is_not_displaced_by_make_wrapper(self):
        result = self.excerpt(['compiler: not found', 'make: *** Error 127'])
        self.assertEqual(result['first_error']['line'], 1)

    def test_zero_error_test_summary_is_not_a_failure(self):
        result = self.excerpt(['# PASS: 80', '# FAIL: 0', '# ERROR: 0'])
        self.assertIsNone(result['first_error'])

    def test_signature_warning_alone_is_not_an_error(self):
        result = self.excerpt(['dpkg-source: warning: failed to verify signature on ./fixture.dsc', 'build done'])
        self.assertIsNone(result['first_error'])


if __name__ == '__main__': unittest.main()
