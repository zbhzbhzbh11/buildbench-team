import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.diagnostic_runner'), 'U2 runner missing')
        from tools.evident_eval.diagnostic_runner import DiagnosticHost, seal_manifest
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scene = self.root/'original'; self.scene.mkdir()
        (self.scene/'object.o').write_bytes(b'object')
        self.host = DiagnosticHost(self.root/'out', environment='env', target='amd64')
        self.manifest = seal_manifest(dict(run_id='run', case_id='case', origin='baseline',
            candidate_hash='hash', build_id='b1', step_id='s1', environment='env', target='amd64',
            argv=['fixed-tool', 'object.o'], cwd='.', tool_identity='tool-v1',
            paths=[dict(path='object.o', role='immutable_input')]), self.scene)

    def register(self, executor):
        self.host.register_template('link-v1', '1', 'diagnostic', 'link_failure', executor)
        self.host.register_scene(self.manifest, self.scene)

    def test_D03_D12_missing_scene_never_executes(self):
        self.assertEqual(self.host.request(dict(kind='link_failure', step_id='s1'), 900)['status'], 'unavailable')
        self.assertEqual(self.host.runs, 0)

    def test_I01_I02_cache_identity_and_version(self):
        calls = []
        def execute(scene, manifest, limits):
            calls.append(1); return dict(status='observed', reproduction_status='reproduced', evidence='trace')
        self.register(execute)
        request = dict(kind='link_failure', step_id='s1', request_id='q1')
        self.assertFalse(self.host.request(request, 900)['cache_hit'])
        self.assertTrue(self.host.request(dict(request, request_id='q2'), 900)['cache_hit'])
        self.assertEqual(len(calls), 1)
        self.host.register_template('link-v1', '2', 'diagnostic', 'link_failure', execute)
        self.assertFalse(self.host.request(request, 900)['cache_hit'])
        self.assertEqual(len(calls), 2)

    def test_D15_D24_purpose_and_limits(self):
        self.register(lambda *args: dict(status='timed_out', reproduction_status='unknown'))
        self.assertEqual(self.host.request(dict(kind='link_failure', step_id='s1', purpose='preflight'), 900)['reason'], 'purpose_mismatch')
        self.assertEqual(self.host.request(dict(kind='link_failure', step_id='s1'), 180)['reason'], 'budget_insufficient')
        for n in range(2): self.host.request(dict(kind='link_failure', step_id='s1'), 900)
        self.assertEqual(self.host.request(dict(kind='link_failure', step_id='s1'), 900)['reason'], 'diagnostic_limit_reached')

    def test_D29_D30_independent_copy_and_immutable_check(self):
        def bad(scene, manifest, limits):
            (scene/'object.o').write_bytes(b'changed')
            return dict(status='observed', reproduction_status='not_reproduced')
        self.register(bad)
        result = self.host.request(dict(kind='link_failure', step_id='s1'), 900)
        self.assertEqual(result['reason'], 'context_mismatch')
        self.assertEqual(result['reproduction_status'], 'unknown')
        self.assertEqual((self.scene/'object.o').read_bytes(), b'object')

    def test_D28_scene_quota_before_start(self):
        self.host.scene_limit = 2
        self.register(lambda *args: self.fail('not allowed to start'))
        self.assertEqual(self.host.request(dict(kind='link_failure', step_id='s1'), 900)['reason'], 'scene_quota_exceeded')
        self.assertEqual(self.host.runs, 0)

    def test_I03_deleted_evidence_cannot_hit_cache(self):
        def execute(scene,manifest,limits):
            (limits['output']/'trace.log').write_text('trace')
            return dict(status='observed',reproduction_status='unknown')
        self.register(execute)
        request=dict(kind='link_failure',step_id='s1')
        r=self.host.request(request,900)
        Path(r['evidence_files'][0]['path']).unlink()
        result=self.host.request(request,900)
        self.assertFalse(result['cache_hit']);self.assertEqual(self.host.runs,2)

    def test_I02_manifest_and_argv_changes_invalidate_identity(self):
        from tools.evident_eval.diagnostic_runner import seal_manifest
        self.register(lambda *args:dict(status='observed',reproduction_status='unknown'))
        req=dict(kind='link_failure',step_id='s1')
        self.host.request(req,900)
        self.manifest['argv'].append('--new')
        new=seal_manifest(self.manifest,self.scene)
        self.host.register_scene(new,self.scene)
        self.assertFalse(self.host.request(req,900)['cache_hit'])

    def test_I03_incomplete_identity_and_execution_spec_never_cache(self):
        self.register(lambda *args:dict(status='observed',reproduction_status='reproduced',executed_spec_hash='wrong'))
        result=self.host.request(dict(kind='link_failure',step_id='s1'),900)
        self.assertEqual(result['reason'],'context_mismatch')
        self.assertFalse(self.host.state['cache'])
        broken=dict(self.manifest);broken.pop('tool_identity')
        self.host.scenes['s1']=(broken,self.scene)
        self.assertEqual(self.host.request(dict(kind='link_failure',step_id='s1'),900)['reason'],'cache_identity_unknown')

    def test_D29_D30_second_execution_restores_original_mutable_input(self):
        from tools.evident_eval.diagnostic_runner import seal_manifest
        self.manifest['paths'][0]['role']='mutable_work'
        self.manifest=seal_manifest(self.manifest,self.scene)
        seen=[]
        def execute(scene,meta,limits):
            seen.append((scene/'object.o').read_bytes());(scene/'object.o').write_bytes(b'mutated')
            return dict(status='execution_failed',reproduction_status='unknown')
        self.register(execute)
        for n in range(2):self.host.request(dict(kind='link_failure',step_id='s1'),900)
        self.assertEqual(seen,[b'object',b'object'])
        self.assertEqual((self.scene/'object.o').read_bytes(),b'object')
        with self.assertRaisesRegex(ValueError,'ambiguous_path_roles'):
            seal_manifest(dict(self.manifest,paths=[self.manifest['paths'][0]]*2),self.scene)


if __name__ == '__main__': unittest.main()
