"""Synthetic end-to-end tests; no external requests or build processes."""
from __future__ import annotations
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.case_loader import Workspace
from src.common import digest, write_json


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'input').mkdir()
        (self.root / 'work/repo/input').mkdir(parents=True)
        (self.root / 'output').mkdir()
        (self.root / 'input/initial-build.log').write_text('src/main.c:1: error: unsupported flag\nmake: *** Error 1\n')
        write_json(self.root / 'input/task.json', {'schema_version': '0.1', 'case_id': 'synthetic',
                     'platform': {'source_arch': 'amd64', 'target_arch': 'arm64'}})
        self.file = self.root / 'work/repo/input/main.c'
        self.file.write_bytes(b'int value = 1;\n')
        self.output = self.root / 'output/runtime'
        self.output.mkdir()

    def run_script(self, script, *, protocol_profile='openai', development=False, case_budget_override=None, **options):
        self.assertIsNotNone(importlib.util.find_spec('src.controller'), 'formal action controller is missing')
        from src.controller import run
        from src.providers import Provider
        from src.budget import Ledger, CaseBudget
        from src.tool_registry import specs
        class Scripted(Provider):
            def __init__(self):
                from src.runtime_config import PROFILES
                base,model,protocol,mode,_,parameters=PROFILES[protocol_profile]
                super().__init__(base, 'synthetic-key', model, provider_id=protocol_profile,
                    protocol=protocol, mode=mode, parameters=parameters, tool_specs=specs())
                self.steps = iter(script)
                self.histories = []
                self.timeouts = []
            def complete(self, prompt, history, max_output):
                self.timeouts.append(self.timeout)
                self.histories.append(json.loads(json.dumps(history)))
                step = next(self.steps)
                if callable(step):
                    step = step(history)
                if isinstance(step, BaseException):
                    raise step
                if isinstance(step,dict) and 'raw_envelope' in step:
                    return self.parse(step['raw_envelope'])
                calls = step if isinstance(step, list) else [step]
                if self.protocol == 'chat_completions':
                    return self.parse({'id':'r','model':self.model,'usage':{'prompt_tokens':30,'completion_tokens':20},
                        'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':json.dumps(calls[0])}}]})
                return self.parse({'id': 'r', 'status': 'completed', 'model': self.model,
                     'usage': {'input_tokens': 30, 'output_tokens': 20},
                     'output': [{'type': 'function_call', 'call_id': 'call' + str(len(self.histories)) + '_' + str(i),
                                  'name': x['action'], 'arguments': json.dumps({k:v for k,v in x.items() if k != 'action'})}
                                for i,x in enumerate(calls)]})
        provider = Scripted()
        ledger = Ledger(self.root / 'output/ledger.json')
        workspace=Workspace.load(self.root,development=False)
        workspace.development=development
        report = run(workspace, provider, ledger,
                     case_budget_override or CaseBudget(), self.output, stage='case1', input_price=2, output_price=10,
                     pricing_basis='synthetic conservative price', **options)
        return report, provider, ledger

    @staticmethod
    def edit(history):
        content = '\n'.join(json.dumps(x) for x in history)
        assert 'int value = 1;' in content, 'model did not receive source content before edit'
        return {'action':'apply_edits', 'edits':[{'kind':'edit', 'path':'input/main.c',
                    'expected_sha256':digest(b'int value = 1;\n'), 'old_text':'value = 1',
                    'new_text':'value = 2', 'reason':'observed unsupported source value'}]}

    def test_native_read_edit_finish_applies_and_stays_unverified(self):
        report, provider, ledger = self.run_script([
            {'action':'read_file', 'path':'input/main.c'}, self.edit, {'action':'finish','message':'candidate applied'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(report['candidate']['verification_status'], 'unverified')
        self.assertEqual(report['candidate']['modified_paths'], ['input/main.c'])
        self.assertEqual(ledger.summary()['attempts'], 3)
        result = json.loads((self.root / 'output/agent-result.json').read_text())
        self.assertEqual((result['schema_version'], result['status']), ('0.1','completed'))
        self.assertNotIn('build_succeeded', result)
        self.assertTrue(report['diagnosis'])
        self.assertTrue(any(x['source_versions'].get('input/main.c') == digest(b'int value = 1;\n') for x in report['diagnosis']))
        # Every call id in a sent history is paired with a receipt exactly once.
        h = provider.histories[-1]
        ids = [x['call_id'] for x in h if x.get('type') == 'function_call']
        self.assertCountEqual(ids, [x['call_id'] for x in h if x.get('type') == 'function_call_output'])

    def test_same_response_read_and_write_do_not_apply_unsent_source(self):
        edit = {'action':'apply_edits','edits':[{'kind':'replace','path':'input/main.c',
            'expected_sha256':digest(b'int value = 1;\n'),'content':'int value = 2;\n','reason':'source'}]}
        report, provider, _ = self.run_script([[{'action':'read_file','path':'input/main.c'},edit],
                                              {'action':'finish','message':'no safe candidate'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
        receipts = [json.loads(x['output']) for x in provider.histories[-1] if x.get('type') == 'function_call_output']
        self.assertTrue(any(x.get('error') == 'conflicting_tool_batch' for x in receipts))
        self.assertEqual(report['candidate']['modified_paths'], [])

    def test_finish_with_mutation_is_rejected_and_every_id_paired(self):
        report, provider, _ = self.run_script([[{'action':'finish','message':'stop'},
            {'action':'apply_edits','edits':[]}], {'action':'finish','message':'clean stop'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 1;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        receipts = [json.loads(x['output']) for x in provider.histories[-1] if x.get('type') == 'function_call_output']
        self.assertEqual(len(receipts), 2)
        self.assertTrue(all(x.get('error') == 'conflicting_tool_batch' for x in receipts))

    def test_tool_failure_is_receipt_then_model_can_recover(self):
        report, provider, _ = self.run_script([{'action':'read_file','path':'input/missing.c'},
            {'action':'read_file','path':'input/main.c'}, self.edit, {'action':'finish','message':'recovered'}])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertIn('tool_failure', json.dumps(provider.histories[1]))

    def test_repeated_read_is_not_immediate_failure_then_new_evidence_works(self):
        report, _, _ = self.run_script([{'action':'read_file','path':'input/main.c'},
            {'action':'read_file','path':'input/main.c'}, self.edit, {'action':'finish','message':'done'}])
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')

    def test_context_compaction_keeps_source_required_for_current_edit(self):
        (self.file.parent/'long.c').write_text('界'*30000,encoding='utf-8')
        report,provider,_=self.run_script([{'action':'read_file','path':'input/main.c'},
            {'action':'read_file','path':'input/long.c','offset':0,'limit':8192},
            {'action':'read_file','path':'input/long.c','offset':8192,'limit':8192},
            self.edit, {'action':'finish','message':'candidate remains coherent'}])
        self.assertIn('int value = 1;',json.dumps(provider.histories[3]))
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')

    def test_budget_stop_after_edit_keeps_complete_candidate(self):
        report, _, ledger = self.run_script([{'action':'read_file','path':'input/main.c'}, self.edit], max_attempts=2)
        self.assertEqual(report['termination']['kind'], 'budget_exhausted')
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(ledger.summary()['attempts'], 2)
        self.assertEqual(report['candidate']['verification_status'], 'unverified')

    def test_timeout_reserves_finalization_and_late_response_never_mutates(self):
        from src.budget import CaseBudget
        clock=[0.0]
        budget=CaseBudget(seconds=1,clock=lambda:clock[0])
        def late_edit(history):
            clock[0]=1.5
            return self.edit(history)
        report,provider,ledger=self.run_script([{'action':'read_file','path':'input/main.c'},late_edit],
                    case_budget_override=budget)
        self.assertEqual(report['termination']['kind'],'budget_exhausted')
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertTrue(all(0 < timeout < 1 for timeout in provider.timeouts))
        self.assertEqual(ledger.summary()['attempts'],2)

    def test_rag_disabled_and_no_net_change_is_reported(self):
        report, _, _ = self.run_script([{'action':'search_knowledge','query':'unknown-symbol'},
                    {'action':'finish','message':'insufficient evidence'}], rag_enabled=False)
        self.assertEqual(report['candidate']['modified_paths'], [])
        self.assertEqual(report['knowledge_ids_injected'], [])

    def test_formal_no_build_tool_exists(self):
        self.assertIsNotNone(importlib.util.find_spec('src.tool_registry'))
        from src.tool_registry import specs
        self.assertTrue(all(x['name'] not in {'build','run_shell','docker','consume_feedback'} for x in specs()))

    def test_formal_nested_source_discovers_debian_and_build_system(self):
        (self.file.parent/'debian').mkdir()
        (self.file.parent/'debian/control').write_text('Source: synthetic\n')
        (self.file.parent/'setup.py').write_text('print("setup")\n')
        report,_,_=self.run_script([{'action':'finish','message':'no fix'}])
        self.assertEqual(report['environment']['ecosystem'],'debian')
        self.assertEqual(report['environment']['build_system'],'python')

    def test_search_source_version_can_support_diagnosis_and_local_edit(self):
        diagnosis={'stage':'compile','log_lines':[1],'hypothesis':'Current source causes the failure',
            'supporting_evidence':['log line 1 unsupported flag'],'opposing_evidence':[],
            'missing_information':['target build'],'next_step':'edit observed source',
            'source_evidence':[{'path':'input/main.c','sha256':digest(b'int value = 1;\n')}]}
        report,provider,_=self.run_script([{'action':'search_text','query':'value = 1'},
            {'action':'record_diagnosis','diagnosis':diagnosis},self.edit,{'action':'finish','message':'done'}])
        self.assertNotIn('Source evidence is stale',json.dumps(provider.histories[2]))
        self.assertTrue(any(x['hypothesis']=='Current source causes the failure' for x in report['diagnosis']))
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')

    def test_formal_controller_refuses_development_feedback(self):
        from src.common import AgentError
        with self.assertRaises(AgentError):
            self.run_script([{'action':'finish','message':'no build'}], development_feedback={})

    def test_development_controller_consumes_matching_failure_without_verifying_candidate(self):
        from src.source_tools import SourceTools
        from src.environment_profile import profile
        from src.common import json_bytes
        workspace=Workspace.load(self.root,development=False)
        candidate=SourceTools(workspace,self.output/'source-state').candidate()
        environment=profile(workspace.metadata,workspace.repo/workspace.prefix)
        feedback={'status':'failed','candidate_sha256':candidate['candidate_sha256'],
            'environment_sha256':digest(json_bytes(environment)),'target_arch':'aarch64','exit_code':1,
            'exit_reason':'synthetic compile failure','log_summary':'error remains','log_path':'synthetic.log','artifacts':[]}
        report,provider,_=self.run_script([{'action':'finish','message':'insufficient new source evidence'}],
                    development=True,development_feedback=feedback)
        self.assertEqual(report['development_feedback']['status'],'failed')
        self.assertEqual(report['candidate']['verification_status'],'unverified')
        self.assertIn('error remains',json.dumps(provider.histories[0]))

    def test_deepseek_and_longcat_run_the_same_read_edit_finish_contract(self):
        for profile in ('deepseek','longcat'):
            with self.subTest(provider=profile):
                report,_,_=self.run_script([{'action':'read_file','path':'input/main.c'},self.edit,
                    {'action':'finish','message':'done'}],protocol_profile=profile)
                self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
                self.assertEqual(report['termination']['kind'],'model_finished')
                # Separate workspaces/ledgers as used in actual model comparisons.
                self.tearDown()
                self.setUp()

    def test_transport_retries_count_unknown_reservations_and_are_bounded(self):
        from src.providers import TransportError
        report,_,ledger=self.run_script([TransportError('model_connection_error')]*3)
        self.assertEqual(report['termination']['kind'],'transport_error')
        self.assertEqual(ledger.summary()['attempts'],3)
        self.assertEqual(ledger.summary()['unknown_attempts'],3)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_truncated_response_never_executes_mutation_and_format_correction_counts(self):
        envelope={'status':'incomplete','usage':{'input_tokens':10,'output_tokens':9},'output':[
            {'type':'function_call','call_id':'truncated','name':'apply_edits','arguments':json.dumps({'edits':[
                {'kind':'replace','path':'input/main.c','content':'bad','reason':'unsafe',
                 'expected_sha256':digest(b'int value = 1;\n')} ]})}]}
        report,provider,ledger=self.run_script([{'raw_envelope':envelope},{'action':'finish','message':'no patch'}])
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertIn('truncated',json.dumps(provider.histories[-1]))
        self.assertEqual(ledger.summary()['attempts'],2)

    def test_runtime_config_never_reuses_other_domain_key(self):
        self.assertIsNotNone(importlib.util.find_spec('src.runtime_config'))
        from src.runtime_config import RuntimeConfig
        from src.common import AgentError
        with patch.dict(os.environ, {'BB_AGENT_PROVIDER':'deepseek','BB_AGENT_ALLOW_NETWORK':'1',
             'LUNA_API_KEY':'wrong-domain','API_KEY':'wrong-domain'}, clear=True), self.assertRaises(AgentError):
            RuntimeConfig.from_env()

    def test_isolated_bundle_entrypoint_writes_protocol_without_provider(self):
        bundle = self.root / 'bundle'
        source = Path(__file__).resolve().parents[2]
        shutil.copytree(source, bundle, ignore=shutil.ignore_patterns('__pycache__'))
        env = {'BB_WORKSPACE': str(self.root), 'PYTHONDONTWRITEBYTECODE':'1',
               'PATH':os.environ.get('PATH',''), 'SYSTEMROOT':os.environ.get('SYSTEMROOT','')}
        outcome = subprocess.run([sys.executable,'-m','src.main'], cwd=bundle, env=env,
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
        result = json.loads((self.root / 'output/agent-result.json').read_text())
        self.assertEqual(result['status'], 'completed')
        reports = list((self.root / 'output').rglob('run-report.json'))
        self.assertEqual(len(reports), 1)
        self.assertEqual(json.loads(reports[0].read_text())['termination']['kind'], 'configuration_error')


if __name__ == '__main__':
    unittest.main()
