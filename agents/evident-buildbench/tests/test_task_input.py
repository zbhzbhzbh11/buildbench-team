"""Official Runner input contract, legacy compatibility and safe startup diagnostics."""
import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from src.case_adapter import CaseContext
from src.main import run_worker
import test_official_integration as officialfixtures


def task_document(case_id='hello'):
    # Literal contract from rc5 runner/run-agent-case.sh, not Agent helpers.
    return {'schema_version':'0.1','case_id':case_id,
            'worktree':'/workspace/work/repo',
            'initial_build_log':'/workspace/input/initial-build.log'}


class TaskInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)
        for name in ('input','work/repo','output'):(self.root/name).mkdir(parents=True)
        (self.root/'input/initial-build.log').write_bytes(b'error: initial failure\n')
        self.task=self.root/'input/task.json'
        self.task.write_text(json.dumps(task_document()),encoding='utf-8')

    def test_official_task_loads_without_fabricating_architectures(self):
        before=self.task.read_bytes();ctx=CaseContext.load(self.root)
        self.assertEqual(ctx.case_id,'hello')
        self.assertEqual((ctx.source_arch,ctx.target_arch),('unspecified','unspecified'))
        self.assertEqual(ctx.input_format,'task.json')
        self.assertEqual(ctx.repo,self.root/'work/repo')
        self.assertEqual(ctx.log,self.root/'input/initial-build.log')
        self.assertEqual(self.task.read_bytes(),before)

    def test_official_case_identifier_supports_dot_and_underscore(self):
        self.task.write_text(json.dumps(task_document('example_1.2')),encoding='utf-8')
        self.assertEqual(CaseContext.load(self.root).case_id,'example_1.2')

    def test_legacy_case_takes_precedence_and_keeps_normalization(self):
        legacy={'case_id':'original-case','platform':{'source_arch':'arm64','target_arch':'amd64'},
                'release':{'version':'local-v1'}}
        (self.root/'input/case.json').write_text(json.dumps(legacy),encoding='utf-8')
        self.task.write_text('bad task must not affect legacy input',encoding='utf-8')
        ctx=CaseContext.load(self.root,mode='development')
        self.assertEqual((ctx.case_id,ctx.dataset_version,ctx.source_arch,ctx.target_arch,ctx.mode),
                         ('original-case','local-v1','aarch64','x86_64','development'))
        self.assertEqual(ctx.raw,legacy)

    def test_corrupt_legacy_case_does_not_fall_through_to_task(self):
        (self.root/'input/case.json').write_text('{broken',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'invalid_input_json'):CaseContext.load(self.root)

    def test_invalid_official_fields_fail_closed(self):
        for key,value,reason in (
            ('schema_version','9','unsupported_task_schema'),('case_id','../escape','invalid_case_id'),
            ('case_id',7,'invalid_case_id'),('worktree','/workspace/work/../other','invalid_task_paths'),
            ('initial_build_log','/etc/passwd','invalid_task_paths'),
            ('worktree',None,'invalid_task_paths')):
            with self.subTest(key=key,value=value):
                doc=task_document();doc[key]=value
                self.task.write_text(json.dumps(doc),encoding='utf-8')
                with self.assertRaisesRegex(ValueError,reason):CaseContext.load(self.root)

    def test_missing_both_metadata_files_has_specific_reason(self):
        self.task.unlink()
        with self.assertRaisesRegex(ValueError,'missing_case_or_task'):CaseContext.load(self.root)

    def test_wrong_json_shape_has_safe_reason(self):
        self.task.write_text('[]',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'invalid_input_object'):CaseContext.load(self.root)

    def test_missing_log_has_specific_reason(self):
        (self.root/'input/initial-build.log').unlink()
        with self.assertRaisesRegex(ValueError,'missing_initial_log'):CaseContext.load(self.root)

    @unittest.skipIf(os.name=='nt','POSIX symlink guards checked on Linux')
    def test_task_symlink_and_parent_symlink_remain_rejected(self):
        outside=self.root/'outside';outside.write_text(json.dumps(task_document()),encoding='utf-8')
        self.task.unlink();self.task.symlink_to(outside)
        with self.assertRaises(ValueError):CaseContext.load(self.root)
        self.task.unlink();(self.root/'input').rename(self.root/'real-input')
        (self.root/'real-input/task.json').write_text(json.dumps(task_document()),encoding='utf-8')
        (self.root/'input').symlink_to(self.root/'real-input',target_is_directory=True)
        with self.assertRaises(ValueError):CaseContext.load(self.root)

    def test_unknown_exception_text_is_not_written_to_diagnostic(self):
        output=io.StringIO()
        with patch.dict(os.environ,{'BB_WORKSPACE':str(self.root)}), \
             patch('src.provider.provider_from_environment',side_effect=ValueError('credential-secret-EXAMPLE')), \
             contextlib.redirect_stdout(output):
            self.assertEqual(run_worker(),1)
        diagnostic=(self.root/'output/startup-error.json').read_text(encoding='utf-8')
        data=json.loads(diagnostic)
        self.assertEqual(data['failure_stage'],'model_initialization')
        self.assertEqual(data['error_type'],'ValueError')
        self.assertEqual(data['reason'],'unexpected_error')
        self.assertNotIn('credential-secret-EXAMPLE',diagnostic+output.getvalue())
        self.assertFalse((self.root/'output/agent-result.json').exists())


class TaskEntrypointTests(unittest.TestCase):
    setUp=officialfixtures.OfficialIntegrationTests.setUp
    package=officialfixtures.OfficialIntegrationTests.package
    formal=officialfixtures.OfficialIntegrationTests.formal

    def official_input(self):
        (self.root/'input/case.json').unlink()
        (self.root/'input/task.json').write_text(json.dumps(task_document()),encoding='utf-8')

    def test_formal_task_entrypoint_runs_original_tools_and_handoff(self):
        self.official_input();run,_=self.formal('success')
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual((self.root/'work/repo/README').read_bytes(),b'repaired\n')
        protocol=json.loads((self.root/'output/agent-result.json').read_text())
        self.assertEqual(protocol['modified_paths'],['README'])
        calls=[json.loads(line) for line in (self.root/'output/fixture-observed.jsonl').read_text().splitlines()]
        self.assertEqual(len(calls),4)
        context=json.loads(calls[0]['messages'][1]['content'])
        self.assertEqual((context['source_arch'],context['target_arch']),('unspecified','unspecified'))
        self.assertIn('task.json',calls[0]['messages'][0]['content'])
        self.assertIn('RPM',calls[0]['messages'][0]['content'])
        result=json.loads((self.root/'output/case-result.json').read_text())
        self.assertEqual((result['build_status'],result['build_attempts']),('unverified',0))

    def test_formal_bad_json_reports_input_stage_without_echoing_input(self):
        self.official_input()
        (self.root/'input/task.json').write_text('{credential-secret-EXAMPLE',encoding='utf-8')
        run,_=self.formal('success')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        self.assertIn(b'input_loading',run.stdout);self.assertIn(b'invalid_input_json',run.stdout)
        diagnostic=(self.root/'output/startup-error.json').read_text()
        self.assertEqual(json.loads(diagnostic)['reason'],'invalid_input_json')
        self.assertNotIn('credential-secret-EXAMPLE',diagnostic+run.stdout.decode())
        self.assertFalse((self.root/'output/fixture-observed.jsonl').exists())

    def test_formal_invalid_model_settings_report_model_stage(self):
        self.official_input();self.env['BB_MODEL_NAME']=''
        run,_=self.formal('success')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        data=json.loads((self.root/'output/startup-error.json').read_text())
        self.assertEqual((data['failure_stage'],data['reason']),
                         ('model_initialization','official_configuration_missing'))
        self.assertFalse((self.root/'output/fixture-observed.jsonl').exists())
        self.assertNotIn(b'synthetic-official-token',run.stdout+run.stderr)
