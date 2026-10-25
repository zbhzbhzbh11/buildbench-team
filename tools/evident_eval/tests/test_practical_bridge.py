"""Offline routing tests: no models, containers, or real build invocation."""
import hashlib
import importlib
import importlib.util
import json
import pathlib
import shutil
import tempfile
import types
import unittest
from unittest.mock import patch

from tools.evident_eval.source import save, sha
from tools.evident_eval.validator import candidate_digest


class PracticalBridgeTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.practical_bridge'),
                             'current controlled runtime lacks final-source v29 routing')
        return importlib.import_module('tools.evident_eval.practical_bridge')

    def fixture(self, root, quilt=False, origin='agent_budget_delivery'):
        ws=root/'agent'; final=ws/'independent-final-workspace'; run=root/'run';run.mkdir()
        for p in [ws/'original-source',ws/'work/repo',ws/'output',final/'work/repo',final/'input',final/'output']:
            p.mkdir(parents=True,exist_ok=True)
        (ws/'original-source/probe').write_text('before\n');(ws/'work/repo/probe').write_text('after\n')
        source=ws/'output/exact-source';source.mkdir();(source/'roundtrip').mkdir()
        (source/'roundtrip/probe').write_text('after\n')
        metadata=[]
        if quilt:
            (source/'roundtrip/debian/patches').mkdir(parents=True)
            (source/'roundtrip/debian/patches/series').write_text('exported-patch\n')
            metadata=['debian/patches/series']
        shutil.copytree(source/'roundtrip',final/'work/repo',dirs_exist_ok=True)
        (source/'candidate.dsc').write_text('offline DSC identity fixture\n')
        (source/'candidate.tar').write_bytes(b'original payload identity')
        audit={'status':'verified','candidate_hash':candidate_digest(ws/'work/repo'),
               'dsc':str(source/'candidate.dsc'),'dsc_sha256':sha(source/'candidate.dsc'),
               'source_files':[{'name':'candidate.tar','bytes':(source/'candidate.tar').stat().st_size,'sha256':sha(source/'candidate.tar')}],
               'roundtrip_inventory_sha256':candidate_digest(source/'roundtrip'),
               'metadata_changes':metadata,'source_origin':origin}
        save(final/'input/delivered-source.json',audit)
        save(ws/'agent-process-receipt.json',{'agent_wall_seconds':3,'exited_monotonic':4})
        catalog=run/'catalog.json';save(catalog,{'schema':'evident.practical-v29.v1','cases':{'outside-strict9':{'image_id':'sha256:offline'}}})
        config={'mode':'development','practical_catalog':str(catalog),'practical_catalog_sha256':sha(catalog),
                'controlled_runtime':{'delivery_policy':'candidate_first'}}
        return ws,final,run,config,audit

    def exercise(self, root, *, quality='clean', quilt=False, origin='agent_budget_delivery', package='succeeded', legacy_audit=False):
        bridge=self.module();ws,final,run,config,audit=self.fixture(root,quilt,origin);observed={}
        if legacy_audit:
            audit.pop('roundtrip_inventory_sha256')
            save(final/'input/delivered-source.json',audit)
        def from_run(workspace,case,run,config):
            observed['workspace']=workspace
            def build(candidate,*,exported_source):
                observed.update(candidate=candidate,exported_source=exported_source,
                    original=(workspace/'original-source/probe').read_text())
                return {'candidate_hash':candidate,'status':'review_required' if quality!='clean' else 'success',
                        'package_build_status':package,'quality':{'status':quality},'valid_repair':quality=='clean',
                        'artifacts':[{'name':'fixture.deb'}] if package=='succeeded' else [],
                        'log_path':str(workspace/'output/actual-build.log')}
            return build
        with patch.object(bridge,'_support',return_value=types.SimpleNamespace(from_run=from_run)):
            result=bridge.from_run(final,{'case_id':'outside-strict9'},run,config)(candidate_digest(final/'work/repo'))
        return result,observed,audit,ws

    def test_exact_budget_source_and_original_quality_context_reach_v29(self):
        with tempfile.TemporaryDirectory() as d:
            result,seen,audit,ws=self.exercise(pathlib.Path(d))
            self.assertEqual(seen['workspace'],ws);self.assertEqual(seen['original'],'before\n')
            self.assertEqual(seen['exported_source'],audit);self.assertEqual(result['status'],'success')
            self.assertEqual(result['submitted_dsc_sha256'],audit['dsc_sha256'])

    def test_quilt_roundtrip_hash_is_distinct_without_substituting_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            result,seen,audit,ws=self.exercise(pathlib.Path(d),quilt=True)
            self.assertNotEqual(result['candidate_hash'],seen['candidate'])
            self.assertEqual(seen['candidate'],audit['candidate_hash'])
            self.assertEqual(result['candidate_hash'],audit['roundtrip_inventory_sha256'])

    def test_package_pass_keeps_separate_quality_hold(self):
        with tempfile.TemporaryDirectory() as d:
            result,_,_,_=self.exercise(pathlib.Path(d),quality='review_required')
            self.assertEqual(result['status'],'success');self.assertEqual(result['acceptance_status'],'review_required')
            self.assertFalse(result['valid_repair']);self.assertEqual(result['quality']['status'],'review_required')

    def test_post_agent_salvage_source_origin_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            result,_,audit,_=self.exercise(pathlib.Path(d),origin='post_Agent_salvage')
            self.assertEqual(result['source_export']['source_origin'],'post_Agent_salvage')
            self.assertEqual(result['submitted_dsc_sha256'],audit['dsc_sha256'])

    def test_post_agent_export_legacy_audit_uses_actual_roundtrip_identity(self):
        with tempfile.TemporaryDirectory() as d:
            result,seen,audit,ws=self.exercise(pathlib.Path(d),origin='post_Agent_salvage',legacy_audit=True)
            self.assertNotIn('roundtrip_inventory_sha256',seen['exported_source'])
            self.assertEqual(result['delivery_roundtrip_sha256'],candidate_digest(ws/'work/repo'))

    def test_package_failure_never_becomes_success(self):
        with tempfile.TemporaryDirectory() as d:
            result,_,_,_=self.exercise(pathlib.Path(d),package='build_failed')
            self.assertEqual(result['status'],'build_failed');self.assertFalse(result['valid_repair'])

    def test_delivery_tamper_rejected_before_build(self):
        bridge=self.module()
        with tempfile.TemporaryDirectory() as d:
            ws,final,run,config,audit=self.fixture(pathlib.Path(d));pathlib.Path(audit['dsc']).write_text('changed')
            with patch.object(bridge,'_support') as support:
                with self.assertRaisesRegex(ValueError,'bridge_delivered_dsc_changed'):
                    bridge.from_run(final,{'case_id':'outside-strict9'},run,config)(candidate_digest(final/'work/repo'))
                support.assert_not_called()

    def test_final_builder_requires_agent_exit(self):
        bridge=self.module()
        with tempfile.TemporaryDirectory() as d:
            ws,final,run,config,audit=self.fixture(pathlib.Path(d));(ws/'agent-process-receipt.json').unlink()
            with self.assertRaisesRegex(ValueError,'bridge_agent_exit_required'):
                bridge.from_run(final,{'case_id':'outside-strict9'},run,config)(candidate_digest(final/'work/repo'))

    def test_candidate_working_stage_cannot_start_a_build(self):
        bridge=self.module()
        with tempfile.TemporaryDirectory() as d:
            ws,final,run,config,audit=self.fixture(pathlib.Path(d))
            with self.assertRaisesRegex(ValueError,'bridge_independent_final_only'):
                bridge.from_run(ws,{'case_id':'outside-strict9'},run,config)(candidate_digest(ws/'work/repo'))

    def test_local_after_delivery_can_reuse_the_same_independent_bridge(self):
        bridge = self.module()
        with tempfile.TemporaryDirectory() as directory:
            _, final, run, config, _ = self.fixture(pathlib.Path(directory))
            config['controlled_runtime']['delivery_policy'] = 'after_delivery'
            config['validation_source'] = 'local_development'
            self.assertEqual(bridge.from_run(final, {'case_id':'outside-strict9'}, run, config).workspace, final)
            config['validation_source'] = 'official_development_validation'
            with self.assertRaises(ValueError): bridge.from_run(final, {'case_id':'outside-strict9'}, run, config)
