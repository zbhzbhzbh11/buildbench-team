import copy
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import runner
from tools.evident_eval.source import sha


class Practical(unittest.TestCase):
    def test_existing_ledger_required_and_never_created(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)
            with self.assertRaisesRegex(ValueError,'existing_cumulative_ledger_required'):
                runner.budget_ledger_path(root,{'validation_mode':'practical-v29'})
            self.assertFalse((root/'model-ledger.json').exists())

    def test_practical_profile_is_frozen_too(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'a.zip';p.write_bytes(b'agent')
            c=dict(frozen=True,code_commit='abc',package_sha256=sha(p),case_ids=['a'],mode='development',
                   max_tool_rounds_per_attempt=30,max_output_tokens=16000,timeout_seconds=180,transport_retries=2,
                   stagnation_rounds=7,max_build_attempts=3,validation_mode='practical-v29',practical_catalog='old')
            f=copy.deepcopy(c);c['practical_catalog']='other'
            with self.assertRaisesRegex(ValueError,'frozen_environment_or_profile_changed'):
                runner.require_freeze(c,p,['a'],'abc',f)

    def test_overlay_does_not_rewrite_official_expectation(self):
        from tools.evident_eval.practical import execution_contract
        original={'case_id':'case','checksums':{'manifest':'official-m','buildconfig':'official-b','dependency_lock':'lock'},
                  'build':{'effective_timeout_seconds':14400,'jobs':2},'contract_sha256':'official-contract'}
        profile={'case_id':'case','manifest':{'sha256':'actual-m'},'buildconfig':{'sha256':'actual-b'},
                 'dependency_lock':{'sha256':'lock'}}
        result=execution_contract(original,profile)
        self.assertEqual(original['checksums']['buildconfig'],'official-b')
        self.assertEqual(result['checksums']['buildconfig'],'actual-b')
        self.assertEqual(result['practical_overlay']['official_contract_sha256'],'official-contract')
        self.assertNotEqual(result['contract_sha256'],original['contract_sha256'])

    def test_profile_tamper_rejected_before_materials_or_model(self):
        from tools.evident_eval.practical import verified_json
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'profile.json';p.write_text('{}')
            with self.assertRaisesRegex(ValueError,'practical_identity_changed'):
                verified_json({'path':str(p),'sha256':'0'*64})

    def test_case_cost_excludes_other_workers_and_old_tickets(self):
        from tools.evident_eval.runner import episode_usage
        records=[{'id':'old','stage':'a','status':'settled','cost_cny':10},
                 {'id':'x','stage':'b','status':'settled','cost_cny':4},
                 {'id':'y','stage':'a','status':'settled','cost_cny':0.25},
                 {'id':'z','stage':'a','status':'unsettled','reservation_cny':0.1}]
        self.assertEqual(episode_usage(records,['old'],'a'),{'http_calls':2,'cost_cny':0.25,'reserved_cny':0.1})

    def test_final_acceptance_keeps_model_status_separate(self):
        from tools.evident_eval.runner import final_acceptance
        result={'model_status':'completed','build_status':'unverified','candidate_hash':'abc'}
        builder=lambda h:{'candidate_hash':h,'status':'review_rejected','source_export':{'status':'verified'},
                          'package_build_status':'succeeded','valid_repair':False,'quality':{'status':'rejected'}}
        final_acceptance(result,builder,'abc')
        self.assertEqual(result['model_status'],'completed')
        self.assertEqual(result['package_build_status'],'succeeded')
        self.assertEqual(result['build_status'],'review_rejected')
        self.assertFalse(result['valid_repair'])

    def test_rejected_quality_still_gets_package_verdict_without_acceptance(self):
        from tools.evident_eval.delivery import DeliveryBuilder
        from tools.evident_eval.validator import candidate_digest
        class InspectAll(DeliveryBuilder):
            build_rejected_candidates=True
            def build(self,dsc,output,execution):
                output.mkdir();(output/'receipt.json').write_text('{}')
                return {'build_status':'succeeded','validation_level':'practical-v29',
                        'dependency_status':'verified','execution_consistency':'known_difference',
                        'differences':[],'unknowns':[],'expected':{},'observed':{},
                        'source_identity':{'tree':{'sha256':'tree'}}}
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);ws=root/'ws'
            for p in ('original-source/debian','work/repo/debian','output'):(ws/p).mkdir(parents=True)
            (ws/'original-source/debian/rules').write_text('%:\n\tdh $@\n')
            (ws/'work/repo/debian/rules').write_text('%:\n\tdh $@\noverride_dh_auto_test:\n\t:\n')
            b=InspectAll(ws,{'case_id':'a','dependencies':[]},root,execution_template={},allowed_case_ids=['a'])
            with patch('tools.evident_eval.delivery.export_worktree',return_value={'dsc':str(root/'a.dsc'),'dsc_sha256':'dsc'}):
                f=b(candidate_digest(ws/'work/repo'))
            self.assertEqual(f['quality']['status'],'rejected')
            self.assertEqual(f['package_build_status'],'succeeded')
            self.assertEqual(f['status'],'review_rejected');self.assertFalse(f['valid_repair'])

    def test_practical_export_failure_cannot_silently_replace_candidate(self):
        from tools.evident_eval.runner import record_source_export
        from tools.evident_eval.validator import candidate_digest
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);(root/'work/repo').mkdir(parents=True)
            result={'validator':'final_source_locked_local','candidate_hash':candidate_digest(root/'work/repo'),
                    'source_export':{'status':'failed','error':'cannot_export'},'valid_repair':True}
            with patch('tools.evident_eval.runner.export_original_source') as fallback:
                record_source_export(result,root,root,'fixed24','a',allow_original_fallback=False)
            fallback.assert_not_called()
            self.assertEqual(result['bundle_source_origin'],'unsubmittable_candidate')
            self.assertFalse(result['valid_repair'])
