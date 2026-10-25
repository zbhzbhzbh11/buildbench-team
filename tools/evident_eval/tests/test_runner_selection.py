import copy
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import runner
from tools.evident_eval.source import sha
from tools.evident_eval.delivery import from_run


class RunnerSelection(unittest.TestCase):
    def test_official_case_cannot_use_a_local_materialization_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);handoff=root/'handoff.json';catalog=root/'catalog.json'
            handoff.write_text(json.dumps({'measurement_gate':{'status':'passed_for_scoped_locked_local'}}));catalog.write_text('{}')
            config={'environment_handoff':str(handoff),'environment_handoff_sha256':sha(handoff),'environment_catalog':str(catalog),
                    'environment_catalog_sha256':sha(catalog),'local_profiles':{'official-id':{}}}
            with patch('tools.evident_eval.environment_contract.load_catalog',return_value={'cases':[{'case_id':'official-id'}]}):
                with self.assertRaisesRegex(ValueError,'official_case_cannot_use_local_materialization_fallback'):
                    from_run(root,{'case_id':'official-id','platform':{'target_arch':'riscv64'}},root,config)

    def test_official_bundle_contains_only24_and_retains_the_required30_terminals(self):
        selection=[{'case':{'case_id':'case-%d'%i},'group':'official_fixed24' if i<24 else 'local_riscv6'} for i in range(30)]
        rows=[{'case_id':'case-%d'%i,'source_export':{'dsc':'fixture'}} for i in range(30)]
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);(root/'run-config.json').write_text(json.dumps({'selection_path':'frozen30','case_ids':[row['case_id'] for row in rows]}))
            (root/'fixed30-results.json').write_text(json.dumps(rows))
            with patch.object(runner,'run_inputs',return_value=selection),patch.object(runner,'make_bundle',return_value={}) as build:
                runner.bundle(root,root)
                self.assertEqual([cid for cid,_ in build.call_args.args[0]],['case-%d'%i for i in range(24)])
                (root/'fixed30-results.json').write_text(json.dumps(rows[:-1]))
                with self.assertRaisesRegex(ValueError,'fixed30_incomplete'):runner.bundle(root,root)
    def test_explicit30_selection_uses_the_verified_dataset_reader(self):
        rows=[{'case':{'case_id':'local-x86_64-riscv64-case'},'archive':'local-failures.zip','group':'local_riscv6'}]
        with patch('tools.evident_eval.selection.load_fixed30',return_value=rows) as read:
            actual=runner.run_inputs({'selection_path':'fixed30.json','selection_sha256':'a'*64})
        self.assertEqual(actual,rows);self.assertEqual(read.call_args.args[1],'a'*64)

    def test_unreleased_case_stops_before_model_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'handoff.json';path.write_text(json.dumps({'measurement_gate':{'status':'passed_for_scoped_locked_local'},'next_agent_work_allowed':{'case_runs_allowed':['ready']}}))
            config={'environment_handoff':str(path),'environment_handoff_sha256':sha(path),'validation_mode':'locked-local'}
            runner.require_released_cases(config,['ready'])
            with self.assertRaisesRegex(ValueError,'environment_not_released'):runner.require_released_cases(config,['blocked'])

    def test_changed_handoff_cannot_release_a_new_case(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'handoff.json';path.write_text('{}')
            with self.assertRaisesRegex(ValueError,'environment_handoff_changed'):
                runner.require_released_cases({'environment_handoff':str(path),'environment_handoff_sha256':'0'*64,'validation_mode':'locked-local'},['case'])

    def test_fixed30_requires_strict_development_execution(self):
        for config in [{'selection_path':'fixed30.json','validation_mode':'exploratory','mode':'development'},
                       {'selection_path':'fixed30.json','validation_mode':'locked-local','mode':'competition'}]:
            with self.subTest(config=config),self.assertRaisesRegex(ValueError,'fixed30_requires_locked_development'):
                runner.require_selection_mode(config)
