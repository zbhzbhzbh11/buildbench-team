import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.fullfile_eval import prepare_case, summarize, make_bundle, check_bundle, _preflight
from tools.fixed_regression import load


REPO = Path(__file__).resolve().parents[2]
ARCHIVE = REPO.parent / '数据集/buildbench-development-cases-v0.1.zip'
SUITE = REPO / 'regression/suite.json'


class EvalTests(unittest.TestCase):
    def test_preflight_accepts_existing_dev_model_names(self):
        values = {'BB_DEV_MODEL_BASE_URL': 'https://example.invalid/v1', 'BB_DEV_MODEL_NAME': 'model',
                  'BB_DEV_MODEL_API_KEY': 'injected-key', 'BB_FULLFILE_MAX_USD': '1',
                  'BB_FULLFILE_INPUT_USD_PER_M': '1', 'BB_FULLFILE_OUTPUT_USD_PER_M': '1',
                  'BB_FULLFILE_BATCH_MAX_USD': '2', 'BB_FULLFILE_BATCH_MAX_CALLS': '4'}
        with patch.dict('os.environ', values, clear=True):
            _preflight()
        cny = {key: value for key, value in values.items() if not key.endswith('_USD') and '_USD_' not in key}
        for old, new in (('BB_FULLFILE_MAX_USD', 'BB_FULLFILE_MAX_CNY'),
                         ('BB_FULLFILE_INPUT_USD_PER_M', 'BB_FULLFILE_INPUT_CNY_PER_M'),
                         ('BB_FULLFILE_OUTPUT_USD_PER_M', 'BB_FULLFILE_OUTPUT_CNY_PER_M'),
                         ('BB_FULLFILE_BATCH_MAX_USD', 'BB_FULLFILE_BATCH_MAX_CNY')):
            cny[new] = values[old]
        with patch.dict('os.environ', cny, clear=True):
            _preflight()

    @unittest.skipUnless(ARCHIVE.is_file(), 'public dataset ZIP unavailable')
    def test_real_dsc_is_unpacked_in_isolated_workspace(self):
        _, _, by_id = load(ARCHIVE, SUITE)
        case = by_id['launchpad-focal-arm64-amd64-cysignals-efa90da21cf9']
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'case'
            prepare_case(ARCHIVE, case, root)
            self.assertTrue((root / 'work/repo/debian/rules').is_file())
            self.assertTrue((root / 'input/case.json').is_file())
            self.assertTrue((root / 'input/initial-build.log').is_file())
            self.assertEqual(json.loads((root / 'input/case.json').read_text())['case_id'], case['case_id'])

    def test_summary_never_calls_unverified_patch_success(self):
        rows = [{'case_id': 'a', 'platform': {'direction': 'x86_64-to-aarch64'}},
                {'case_id': 'b', 'platform': {'direction': 'aarch64-to-x86_64'}}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'a').mkdir()
            (root / 'a/result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'usage': {'total_tokens': 10, 'cost_usd': 0.1}, 'elapsed_seconds': 2}))
            summary = summarize(rows, root)
            self.assertEqual(summary['x86_64-to-aarch64']['success'], 0)
            self.assertEqual(summary['x86_64-to-aarch64']['unverified_patch'], 1)
            self.assertEqual(summary['aarch64-to-x86_64']['not_run'], 1)
            self.assertIsNone(summary['x86_64-to-aarch64']['success_wilson_95'])

    def test_summary_includes_retry_resources_once(self):
        rows = [{'case_id': 'a', 'platform': {'direction': 'x86_64-to-aarch64'}}]
        with tempfile.TemporaryDirectory() as temp:
            case = Path(temp) / 'a'
            case.mkdir()
            first = {'baseline_status': 'model_error', 'usage': {'currency': 'CNY',
                'model_calls': 1, 'total_tokens': 0, 'cost': 0, 'unmetered_reserved_cost': 0.1},
                'elapsed_seconds': 10}
            second = {'baseline_status': 'no_repair', 'usage': {'currency': 'CNY',
                'model_calls': 2, 'total_tokens': 20, 'cost': 0.2, 'unmetered_reserved_cost': 0},
                'elapsed_seconds': 20}
            (case / 'attempt-001.json').write_text(json.dumps(first))
            (case / 'attempt-002.json').write_text(json.dumps(second))
            (case / 'result.json').write_text(json.dumps(second))
            summary = summarize(rows, Path(temp))['x86_64-to-aarch64']
            self.assertEqual(summary['run_count'], 1)
            self.assertEqual(summary['attempt_count'], 2)
            self.assertEqual(summary['model_calls'], 3)
            self.assertEqual(summary['total_tokens'], 20)
            self.assertEqual(summary['total_seconds'], 30)
            self.assertEqual(summary['costs_by_currency']['CNY']['unmetered_reserved_cost'], 0.1)

    def test_bundle_has_official_layout(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case_id = 'case-a'
            workspace = root / case_id / 'attempt-001'
            repo = workspace / 'work/repo/debian'
            repo.mkdir(parents=True)
            for name in ('control', 'changelog', 'rules'):
                (repo / name).write_text(name)
            (root / case_id / 'result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'workspace': str(workspace)}))
            target = root / 'bundle.zip'
            make_bundle([{'case_id': case_id}], root, target, 'development-recommended-v1')
            self.assertEqual(check_bundle(target)['cases'], 1)
            import zipfile
            with zipfile.ZipFile(target) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['cases'][0]['worktree'], 'cases/case-a/worktree')
                self.assertIn('cases/case-a/worktree/input/debian/rules', archive.namelist())

    @unittest.skipUnless(ARCHIVE.is_file(), 'public dataset ZIP unavailable')
    def test_symlink_case_bundle_rebuilds_complete_source_package(self):
        _, _, by_id = load(ARCHIVE, SUITE)
        case = by_id['launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17']
        with tempfile.TemporaryDirectory() as temp:
            runs = Path(temp)
            workspace = runs / case['case_id'] / 'attempt-001'
            prepare_case(ARCHIVE, case, workspace)
            self.assertTrue(any(p.is_symlink() for p in (workspace / 'work/repo').rglob('*')))
            rules = workspace / 'work/repo/debian/rules'
            rules.write_text(rules.read_text() + '\n# offline bundle test\n')
            (runs / case['case_id'] / 'result.json').write_text(json.dumps({'baseline_status': 'unverified_patch',
                'workspace': str(workspace)}))
            bundle = runs / 'symlink-bundle.zip'
            make_bundle([case], runs, bundle, 'development-recommended-v1')
            self.assertEqual(check_bundle(bundle)['cases'], 1)
            import zipfile
            with zipfile.ZipFile(bundle) as archive:
                names = archive.namelist()
                self.assertTrue(any(name.endswith('.dsc') for name in names))
                self.assertFalse(any(name.endswith('/debian/rules') for name in names))


if __name__ == '__main__':
    unittest.main()
