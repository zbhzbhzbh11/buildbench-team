"""Historical references must reach the repair model without implying success."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.history import BuildHistory
from test_controller import Sequence, call, response

LIBRARY_HASH = 'c02f0ed39db4ad9e4938a122ef982f08ece9a3b8c63411d25dbf413ac66b6eec'


def workspace(root, package='toy-unrelated'):
    for rel in ('input', 'work/repo/debian', 'output'):
        (root / rel).mkdir(parents=True)
    (root / 'input/case.json').write_text(json.dumps({'case_id': 'history-flow',
        'platform': {'source_arch': 'x86_64', 'target_arch': 'riscv64'}}), encoding='utf-8')
    (root / 'input/initial-build.log').write_text('error: incompatible build configuration\n', encoding='utf-8')
    (root / 'work/repo/debian/control').write_text('Source: ' + package + '\n', encoding='utf-8')
    (root / 'work/repo/debian/changelog').write_text(package + ' (1.0) unstable; urgency=low\n', encoding='utf-8')
    return CaseContext.load(root)


class HistoricalRepairFlow(unittest.TestCase):
    def test_real_historical_case_reaches_next_model_request_and_separate_evidence_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp))
            provider = Sequence([
                response(call('history_case_tool', {'query_log': '_libexecdir tmpfiles.d fail2ban.conf'}, 'lookup')),
                response(call('finish', {'summary': 'historical reference read, current build unverified'}, 'done'))])
            result = AutoRepairClient(context, provider).run()
            trajectory = json.loads((context.output / 'trajectory.json').read_text(encoding='utf-8'))
            lookup = next(e['result'] for e in trajectory if e.get('tool') == 'history_case_tool' and not e.get('origin'))
            self.assertEqual(lookup.get('status'), 'matched')
            self.assertEqual(lookup['library_sha256'], LIBRARY_HASH)
            self.assertEqual(lookup['matches'][0]['id'], 'obs-issue-10186-row-21')
            self.assertTrue(lookup['matches'][0]['methods'])
            self.assertFalse(lookup['matches'][0]['current_repair_verified'])
            wire = json.loads(next(i['output'] for i in provider.requests[1] if i.get('type') == 'function_call_output'))
            self.assertEqual(wire['matches'], lookup['matches'])
            evidence = json.loads((context.output / 'evidence-state.json').read_text(encoding='utf-8'))
            self.assertEqual(evidence['historical_knowledge'], lookup['matches'])
            preflight = json.loads(provider.requests[0][1]['content'])['knowledge_preflight']
            self.assertEqual(evidence['knowledge'], preflight['architecture']['matches'])
            self.assertEqual(result['build_status'], 'unverified')

    def test_same_current_source_package_is_automatically_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp), 'fail2ban')
            result = AutoRepairClient(context, Sequence([])).dispatch('history_case_tool', json.dumps({
                'query_log': '_libexecdir tmpfiles.d fail2ban.conf'}))
            self.assertIn('fail2ban', result['exclusions']['packages'])
            self.assertNotIn('obs-issue-10186-row-21', [r['id'] for r in result['matches']])

    def test_editing_recipe_identity_cannot_remove_initial_package_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp), 'fail2ban')
            client = AutoRepairClient(context, Sequence([]))
            (context.repo / 'debian/control').write_text('Source: renamed\n', encoding='utf-8')
            (context.repo / 'debian/changelog').write_text('renamed (1.0) unstable; urgency=low\n', encoding='utf-8')
            result = client.dispatch('history_case_tool', json.dumps({'query_log': '_libexecdir tmpfiles.d fail2ban.conf'}))
            self.assertIn('fail2ban', result['exclusions']['packages'])
            self.assertNotIn('obs-issue-10186-row-21', [r['id'] for r in result['matches']])

    def test_architecture_lookup_and_history_lookup_preserve_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp))
            client = AutoRepairClient(context, Sequence([]))
            history = client.dispatch('history_case_tool', json.dumps({'query_log': '_libexecdir tmpfiles.d fail2ban.conf'}))
            arch = client.dispatch('arch_knowledge_search_tool', json.dumps({'query': '__riscv_xlen -march -mabi'}))
            self.assertTrue(arch['matches'])
            self.assertEqual(client.state.historical_knowledge, history['matches'])
            self.assertEqual(client.state.knowledge, arch['matches'])
            context.mode = 'development'
            client.backend = lambda h: {'candidate_hash': h, 'status': 'build_failed', 'log_path': str(context.log)}
            client.verify()
            self.assertEqual(client.state.historical_knowledge, [])
            self.assertEqual(client.state.knowledge, [])
            self.assertTrue(history['matches'])
            self.assertTrue(arch['matches'])

    def test_disabled_history_does_not_stop_source_based_repair(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'EVIDENT_HISTORY_MODE': 'off'}):
            context = workspace(Path(tmp))
            provider = Sequence([response(call('history_case_tool', {'query_log': 'libpython3_8-1_0'})),
                                 response(call('finish', {'summary': 'continue from source evidence'}))])
            result = AutoRepairClient(context, provider).run()
            self.assertEqual(result['model_status'], 'completed')
            value = json.loads(provider.requests[1][-1]['output'])
            self.assertEqual(value['status'], 'disabled')


class HistoryPolicy(unittest.TestCase):
    def setUp(self):
        self.library = BuildHistory()
        self.clean_env = patch.dict('os.environ', {'EVIDENT_HISTORY_MODE': 'enriched', 'EVIDENT_HISTORY_METHODS': 'show'})
        self.clean_env.start(); self.addCleanup(self.clean_env.stop)

    def test_merged_pr_is_only_an_unverified_candidate_method(self):
        result = self.library.search('libpython3_8-1_0 3.8.5 python38-base')
        row = result['matches'][0]
        self.assertEqual(row['id'], 'obs-issue-10020-row-3')
        self.assertEqual(row['methods'], [])
        self.assertTrue(row['candidate_methods'])
        self.assertFalse(row['candidate_methods'][0]['historical_effect_confirmed'])
        self.assertFalse(row['current_repair_verified'])

    def test_unknown_or_generic_query_returns_no_arbitrary_records(self):
        for query in ('error no such file not found compilation failed', 'zzneverobservedtoken999', ''):
            with self.subTest(query=query):
                result = self.library.search(query)
                self.assertEqual(result['status'], 'no_match')
                self.assertEqual(result['matches'], [])

    def test_method_hiding_does_not_change_diagnostic_ranking(self):
        query = 'unresolvable preinstalls have choice libstdc++.so.6 groff-base'
        shown = self.library.search(query)
        with patch.dict('os.environ', {'EVIDENT_HISTORY_METHODS': 'hide'}):
            hidden = self.library.search(query)
        self.assertTrue(shown['matches'])
        self.assertEqual([r['id'] for r in shown['matches']], [r['id'] for r in hidden['matches']])
        for a, b in zip(shown['matches'], hidden['matches']):
            self.assertEqual(a['similarity'], b['similarity'])
            self.assertEqual(a['log_excerpt'], b['log_excerpt'])
            self.assertEqual(a['log_evidence'], b['log_evidence'])
            self.assertEqual(b['methods'], [])
            self.assertEqual(b['candidate_methods'], [])
            self.assertNotIn('Prefer: gcc-13.2.0-SLES-15', json.dumps(b))

    def test_source_url_and_patch_identity_exclusions_are_enforced(self):
        query = '_libexecdir tmpfiles.d fail2ban.conf'
        initial = self.library.search(query)['matches'][0]
        excluded = self.library.search(query, source_urls=[initial['source_url'] + '#comment'])
        self.assertNotIn(initial['id'], [r['id'] for r in excluded['matches']])

    def test_bare_sha256_excludes_the_same_typed_patch_digest(self):
        query = 'libpython3_8-1_0 3.8.5 python38-base'
        digest = '7c67f583727b7913a3d1a4a93f71d7fa92e7007379fae040e06afccacfd8cbac'
        for value in (digest, 'sha256:' + digest, 'SHA256:' + digest.upper()):
            result = self.library.search(query, patch_ids=[value])
            self.assertNotIn('obs-issue-10020-row-3', [r['id'] for r in result['matches']])

    def test_confirmed_method_keeps_its_effect_feedback_and_applicability(self):
        row = self.library.search('_libexecdir tmpfiles.d fail2ban.conf')['matches'][0]
        self.assertIn('applicability', row)
        quotes = ' '.join(e['quote'] for e in row['methods'][0]['evidence'])
        self.assertIn('succeeded', quotes.lower())

    def test_exact_stored_patch_identity_remains_supported(self):
        query = 'libpython3_8-1_0 3.8.5 python38-base'
        initial = self.library.search(query)['matches'][0]
        raw = json.loads(next(s for s in (self.library.root / 'build_history_enriched.jsonl').read_text(encoding='utf-8').splitlines()
                              if json.loads(s)['id'] == initial['id']))
        self.assertTrue(raw['patch_ids'])
        excluded = self.library.search(query, patch_ids=raw['patch_ids'][:1])
        self.assertNotIn(initial['id'], [r['id'] for r in excluded['matches']])

    def test_explicit_package_exclusions_and_invalid_config_do_not_silently_disappear(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'exclusions.json'
            path.write_text(json.dumps({'packages': ['FAIL2BAN']}), encoding='utf-8')
            with patch.dict('os.environ', {'EVIDENT_HISTORY_EXCLUSIONS_PATH': str(path)}):
                value = self.library.search('_libexecdir tmpfiles.d fail2ban.conf')
                self.assertNotIn('obs-issue-10186-row-21', [r['id'] for r in value['matches']])
                path.write_text('[]', encoding='utf-8')
                self.assertEqual(self.library.search('fail2ban')['status'], 'unavailable')

    def test_payload_is_bounded_and_repeated_query_is_stable(self):
        value = self.library.search('object_kind action tar_scm SCM integration')
        self.assertEqual(value, self.library.search('object_kind action tar_scm SCM integration'))
        self.assertLessEqual(len(value['matches']), 3)
        self.assertLess(len(json.dumps(value, ensure_ascii=False)), 18000)
        for row in value['matches']:
            self.assertLessEqual(len(row['log_excerpt']), 1000)
            self.assertEqual(row['library_sha256'], LIBRARY_HASH)

    def test_missing_or_tampered_corpus_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = (self.library.root / 'manifest.json').read_bytes()
            (root / 'manifest.json').write_bytes(manifest)
            self.assertEqual(BuildHistory(root).search('fail2ban')['status'], 'unavailable')
            (root / 'build_history_enriched.jsonl').write_bytes(b'{}\n')
            self.assertEqual(BuildHistory(root).search('fail2ban')['errors'][0]['reason'], 'history_hash_mismatch')
            for invalid in ('[]', 'null', '{}'):
                (root / 'manifest.json').write_text(invalid, encoding='utf-8')
                self.assertEqual(BuildHistory(root).search('fail2ban')['status'], 'unavailable')

    def test_cached_records_still_validate_manifest_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('manifest.json', 'build_history_enriched.jsonl'):
                (root / name).write_bytes((self.library.root / name).read_bytes())
            library = BuildHistory(root)
            self.assertEqual(library.search('_libexecdir tmpfiles.d fail2ban.conf')['status'], 'matched')
            manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
            manifest['records'] += 1
            (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            self.assertEqual(library.search('fail2ban')['status'], 'unavailable')
