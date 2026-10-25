import csv
import io
import json
import pathlib
import unittest
import zipfile

from .helpers import Fixture, digest, write


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)

    def import_run(self):
        from tools.buildbench_results.pipeline import import_experiment
        config = write(self.f.root, 'experiment.json', self.f.config)
        return import_experiment(config['path'], self.f.root/'store')

    def test_reimport_and_offline_report_are_byte_identical(self):
        from tools.buildbench_results.pipeline import render_snapshot
        events = write(self.f.root, 'events.json', {'schema_version': 'buildbench.events.v1', 'events': [self.f.round()]})
        self.f.config['inputs'] = [{**events, 'format': 'buildbench.events.v1'}]
        first = self.import_run()
        second = self.import_run()
        self.assertEqual(first, second)
        out = render_snapshot(self.f.root/'store', first, self.f.root/'out')
        original = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}
        pathlib.Path(events['path']).unlink()
        render_snapshot(self.f.root/'store', first, self.f.root/'out')
        self.assertEqual(original, {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()})
        summary = json.loads((out/'summary.json').read_text(encoding='utf-8'))
        self.assertEqual((1,0), (summary['counts']['L'], summary['counts']['S']))
        csv_rows = list(csv.DictReader(io.StringIO((out/'cases.csv').read_text(encoding='utf-8-sig'))))
        self.assertEqual('L', csv_rows[0]['local_category'])
        self.assertIn('本地估计', (out/'report.md').read_text(encoding='utf-8'))

    def test_incremental_new_official_receipt_does_not_add_local_counts(self):
        from tools.buildbench_results.pipeline import render_snapshot
        p = write(self.f.root, 'rounds.json', {'schema_version': 'buildbench.events.v1', 'events': [self.f.round()]})
        self.f.config['inputs'] = [{**p, 'format': 'buildbench.events.v1'}]
        first = self.import_run()
        q = write(self.f.root, 'official.json', {'schema_version': 'buildbench.events.v1', 'events': [self.f.official()]})
        self.f.config['inputs'].append({**q, 'format': 'buildbench.events.v1'})
        second = self.import_run()
        third = self.import_run()
        self.assertNotEqual(first, second)
        self.assertEqual(second, third)
        out = render_snapshot(self.f.root/'store', second, self.f.root/'out')
        self.assertEqual((1,1), tuple(json.loads((out/'summary.json').read_text(encoding='utf-8'))['counts'][k] for k in ['L','S']))

    def test_same_experiment_id_cannot_change_frozen_model(self):
        self.import_run()
        self.f.config['identity']['model']['model'] = 'other-model'
        with self.assertRaisesRegex(ValueError, 'experiment_id_reused'):
            self.import_run()

    def test_partial_input_does_not_reuse_previous_success(self):
        from tools.buildbench_results.pipeline import render_snapshot
        p = write(self.f.root, 'live.json', {'schema_version': 'buildbench.events.v1', 'events': [self.f.round()]})
        self.f.config['inputs'] = [{'path': p['path'], 'format': 'buildbench.events.v1'}]
        self.import_run()
        write(self.f.root, 'live.json', b'{"schema_version": "buildbench.events.v1", "events": [')
        current = self.import_run()
        out = render_snapshot(self.f.root/'store', current, self.f.root/'out')
        s = json.loads((out/'summary.json').read_text(encoding='utf-8'))
        self.assertEqual((0,1), tuple(s['counts'][k] for k in ['L','Q']))
        self.assertTrue(s['issues'])

    def test_unknown_runner_format_pending_and_retained(self):
        from tools.buildbench_results.pipeline import render_snapshot
        p = write(self.f.root, 'runner.json', {'schema': 'future-runner-v99', 'status': 'succeeded'})
        self.f.config['inputs'] = [{**p, 'format': 'future-runner-v99'}]
        out = render_snapshot(self.f.root/'store', self.import_run(), self.f.root/'out')
        s = json.loads((out/'summary.json').read_text(encoding='utf-8'))
        self.assertEqual(1, s['counts']['Q'])
        self.assertIn('unknown_input_format', [x['code'] for x in s['issues']])

    def test_output_cannot_overwrite_evidence(self):
        from tools.buildbench_results.pipeline import render_snapshot
        snap = self.import_run()
        with self.assertRaisesRegex(ValueError, 'output_overlaps_input'):
            render_snapshot(self.f.root/'store', snap, self.f.root)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)

    def test_runner_succeeded_string_is_not_enough(self):
        from tools.buildbench_results.adapters import adapt_local_rounds
        from tools.buildbench_results.snapshot import Snapshot
        from tools.buildbench_results.scoring import summarize
        snapshot = Snapshot(self.f.root/'store')
        raw = {'schema': 'evident-local-rounds-v1', 'package_sha256': 'b'*64,
               'cases': {'case-a': [{'round': 1, 'case_id': 'case-a', 'status': 'succeeded', 'original_hash': '2'*64}]}}
        source = write(self.f.root, 'runner.json', raw)
        # Binding is explicit and must already have been checked by the dispatcher.
        events = adapt_local_rounds(self.f.config, raw, source, snapshot)
        s = summarize(self.f.config, events, snapshot)
        self.assertEqual((0,1), (s['counts']['L'],s['counts']['Q']))
        self.assertEqual('succeeded', s['cases'][0]['rounds'][0]['raw_status'])

    def test_runner_delivery_infrastructure_attribution_preserved(self):
        from tools.buildbench_results.adapters import adapt_local_rounds
        from tools.buildbench_results.snapshot import Snapshot
        from tools.buildbench_results.scoring import summarize
        snapshot = Snapshot(self.f.root/'store')
        raw = {'schema': 'evident-local-rounds-v1', 'package_sha256': 'b'*64,
               'cases': {'case-a': [{'round': 1, 'case_id': 'case-a', 'status': 'delivery_failed', 'original_hash': '2'*64,
                                     'failure_attribution': 'runner_host_import', 'reason': 'file return failed'}]}}
        source = write(self.f.root, 'runner.json', raw)
        s = summarize(self.f.config, adapt_local_rounds(self.f.config, raw, source, snapshot), snapshot)
        self.assertEqual((0,1), (s['counts']['F'], s['counts']['B']))


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)

    def catalog(self, duplicate=False):
        cases = [{'case_id': f'official-{i:03}', 'integrity': {'source_input_aggregate_sha256': 'e'*64},
                  'platform': {'target_arch': 'x86_64', 'direction': 'aarch64-to-x86_64'}} for i in range(200)]
        if duplicate:
            cases[-1] = cases[0]
        catalog = {'schema_version':'buildbench.development-manifest.v0.1', 'dataset':'buildbench-development-cases-v0.1',
                   'version':'v0.1', 'case_count':200, 'cases':cases}
        ref = write(self.f.root, 'manifest.json', catalog)
        archive = self.f.root/'release.zip'
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('buildbench-development-cases-v0.1/manifest.json', pathlib.Path(ref['path']).read_bytes())
        import hashlib
        a = {'path': str(archive), 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}
        release = write(self.f.root, 'release.json', {'schema_version':'buildbench.release.v0.1', 'dataset':catalog['dataset'], 'version':'v0.1', 'case_count':200,
                                                    'files':[{'path':'release.zip','sha256':a['sha256']}]})
        return {'schema_version':'buildbench.coverage-config.v1','statistics_cutoff':'2026-10-26T00:00:00Z',
                'catalog':ref,'archive':a,'release':release,'materials':[]}

    def test_200_coverage_is_not_an_experiment_score(self):
        from tools.buildbench_results.coverage import build_coverage
        from tools.buildbench_results.snapshot import Snapshot
        result = build_coverage(self.catalog(), Snapshot(self.f.root/'store'))
        self.assertEqual(200, len(result['cases']))
        self.assertEqual('未形成统一200例实验', result['experiment_status'])
        self.assertEqual('unknown', result['cases'][0]['material_status'])
        self.assertNotIn('L', result)
        self.assertNotIn('S', result)

    def test_catalog_duplicate_id_is_rejected(self):
        from tools.buildbench_results.coverage import build_coverage
        from tools.buildbench_results.snapshot import Snapshot
        with self.assertRaisesRegex(ValueError, 'official_catalog'):
            build_coverage(self.catalog(True), Snapshot(self.f.root/'store'))

    def test_complete_materials_do_not_imply_environment_available(self):
        from tools.buildbench_results.coverage import build_coverage
        from tools.buildbench_results.snapshot import Snapshot
        cfg = self.catalog()
        row = {'case_id':'official-000','source_sha256':'e'*64,'status':'complete','evidence':[self.f.proof]}
        materials = write(self.f.root,'materials.json',{'schema_version':'buildbench.materials.v1', 'catalog_sha256': cfg['catalog']['sha256'], 'cases':[row]})
        cfg['materials'] = [materials]
        result = build_coverage(cfg, Snapshot(self.f.root/'store'))
        self.assertEqual('complete', result['cases'][0]['material_status'])
        self.assertEqual('unknown', result['cases'][0]['environment_status'])
