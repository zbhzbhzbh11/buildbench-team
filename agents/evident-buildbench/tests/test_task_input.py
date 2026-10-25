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
    return {'schema_version': '0.1', 'case_id': case_id, 'worktree': '/workspace/work/repo', 'initial_build_log': '/workspace/input/initial-build.log'}

class TaskInputTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        for name in ('input', 'work/repo', 'output'):
            (self.root / name).mkdir(parents=True)
        (self.root / 'input/initial-build.log').write_bytes(b'error: initial failure\n')
        self.task = self.root / 'input/task.json'
        self.task.write_text(json.dumps(task_document()), encoding='utf-8')

    def test_official_task_loads_without_fabricating_architectures(self):
        before = self.task.read_bytes()
        ctx = CaseContext.load(self.root)
        self.assertEqual(ctx.case_id, 'hello')
        self.assertEqual((ctx.source_arch, ctx.target_arch), ('unspecified', 'unspecified'))
        self.assertEqual(ctx.input_format, 'task.json')
        self.assertEqual(ctx.repo, self.root / 'work/repo')
        self.assertEqual(ctx.log, self.root / 'input/initial-build.log')
        self.assertEqual(self.task.read_bytes(), before)

    def test_official_case_identifier_supports_dot_and_underscore(self):
        self.task.write_text(json.dumps(task_document('example_1.2')), encoding='utf-8')
        self.assertEqual(CaseContext.load(self.root).case_id, 'example_1.2')

    def test_legacy_case_takes_precedence_and_keeps_normalization(self):
        legacy = {'case_id': 'original-case', 'platform': {'source_arch': 'arm64', 'target_arch': 'amd64'}, 'release': {'version': 'local-v1'}}
        (self.root / 'input/case.json').write_text(json.dumps(legacy), encoding='utf-8')
        self.task.write_text('bad task must not affect legacy input', encoding='utf-8')
        ctx = CaseContext.load(self.root, mode='development')
        self.assertEqual((ctx.case_id, ctx.dataset_version, ctx.source_arch, ctx.target_arch, ctx.mode), ('original-case', 'local-v1', 'aarch64', 'x86_64', 'development'))
        self.assertEqual(ctx.raw, legacy)

    def test_corrupt_legacy_case_does_not_fall_through_to_task(self):
        (self.root / 'input/case.json').write_text('{broken', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'invalid_input_json'):
            CaseContext.load(self.root)

    def test_invalid_official_fields_fail_closed(self):
        for key, value, reason in (('schema_version', '9', 'unsupported_task_schema'), ('case_id', '../escape', 'invalid_case_id'), ('case_id', 7, 'invalid_case_id'), ('worktree', '/workspace/work/../other', 'invalid_task_paths'), ('initial_build_log', '/etc/passwd', 'invalid_task_paths'), ('worktree', None, 'invalid_task_paths')):
            with self.subTest(key=key, value=value):
                doc = task_document()
                doc[key] = value
                self.task.write_text(json.dumps(doc), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, reason):
                    CaseContext.load(self.root)

    def test_missing_both_metadata_files_has_specific_reason(self):
        self.task.unlink()
        with self.assertRaisesRegex(ValueError, 'missing_case_or_task'):
            CaseContext.load(self.root)

    def test_wrong_json_shape_has_safe_reason(self):
        self.task.write_text('[]', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'invalid_input_object'):
            CaseContext.load(self.root)

    def test_missing_log_has_specific_reason(self):
        (self.root / 'input/initial-build.log').unlink()
        with self.assertRaisesRegex(ValueError, 'missing_initial_log'):
            CaseContext.load(self.root)

    @unittest.skipIf(os.name == 'nt', 'POSIX symlink guards checked on Linux')
    def test_task_symlink_and_parent_symlink_remain_rejected(self):
        outside = self.root / 'outside'
        outside.write_text(json.dumps(task_document()), encoding='utf-8')
        self.task.unlink()
        self.task.symlink_to(outside)
        with self.assertRaises(ValueError):
            CaseContext.load(self.root)
        self.task.unlink()
        (self.root / 'input').rename(self.root / 'real-input')
        (self.root / 'real-input/task.json').write_text(json.dumps(task_document()), encoding='utf-8')
        (self.root / 'input').symlink_to(self.root / 'real-input', target_is_directory=True)
        with self.assertRaises(ValueError):
            CaseContext.load(self.root)

class TaskEntrypointTests(unittest.TestCase):
    setUp = officialfixtures.OfficialIntegrationTests.setUp
    package = officialfixtures.OfficialIntegrationTests.package
    formal = officialfixtures.OfficialIntegrationTests.formal

    def official_input(self):
        (self.root / 'input/case.json').unlink()
        (self.root / 'input/task.json').write_text(json.dumps(task_document()), encoding='utf-8')

    def test_formal_task_entrypoint_runs_original_tools_and_handoff(self):
        self.official_input()
        repo=self.root/'work/repo'
        (repo/'input').mkdir()
        (repo/'README').rename(repo/'input/README')
        (repo/'manifest.json').write_text('{"fixture":"protected envelope"}',encoding='utf-8')
        fixture=officialfixtures.FIXTURE_SITE.replace("'file_path':'README'", "'file_path':'input/README'").replace('work/repo/README','work/repo/input/README')
        with patch.object(officialfixtures,'FIXTURE_SITE',fixture):
            run, _ = self.formal('success')
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual((self.root / 'work/repo/input/README').read_bytes(), b'repaired\n')
        protocol = json.loads((self.root / 'output/agent-result.json').read_text(encoding='utf-8'))
        self.assertEqual(protocol['modified_paths'], ['input/README'])
        self.assertEqual((repo/'manifest.json').read_text(encoding='utf-8'),'{"fixture":"protected envelope"}')
        calls = [json.loads(line) for line in (self.root / 'output/fixture-observed.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(calls), 4)
        context = json.loads(calls[0]['messages'][1]['content'])
        self.assertEqual((context['source_arch'], context['target_arch']), ('unspecified', 'unspecified'))
        self.assertIn('task.json', calls[0]['messages'][0]['content'])
        self.assertIn('RPM', calls[0]['messages'][0]['content'])
        result = json.loads((self.root / 'output/case-result.json').read_text(encoding='utf-8'))
        self.assertEqual((result['build_status'], result['build_attempts']), ('unverified', 0))

    def test_formal_invalid_task_has_safe_reason_and_no_model_request(self):
        self.official_input()
        (self.root/'input/task.json').write_text('{private-invalid-input',encoding='utf-8')
        run,_=self.formal('success')
        self.assertEqual(run.returncode,1,run.stdout+run.stderr)
        self.assertIn(b'invalid_input_json',run.stdout)
        self.assertIn(b'workspace_initialization',run.stdout)
        self.assertNotIn(b'private-invalid-input',run.stdout+run.stderr)
        self.assertFalse((self.root/'output/fixture-observed.jsonl').exists())

    def _blocked_envelope_write(self,tool,path):
        self.official_input()
        target=self.root/'work/repo'/path
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b'old\n')
        start=officialfixtures.FIXTURE_SITE.index('def completion(body,step):')
        end=officialfixtures.FIXTURE_SITE.index('class Response:')
        completion="""def completion(body,step):
    results=[json.loads(m['content']) for m in body['messages'] if m['role']=='tool']
    path=TEST_PATH
    if step==0:return reply('get_file_content_tool',{'file_path':path},'read')
    if step==1:
        if TEST_TOOL=='edit_file_tool':
            args={'file_path':path,'version_id':results[-1]['version_id'],'replacements':[{'old_text':'old','new_text':'repaired'}]}
        else:args={'file_path':path,'expected_hash':results[-1]['sha256'],'new_content':'repaired\\n'}
        return reply(TEST_TOOL,args,'edit')
    assert step==2 and results[-1]['success'] is False
    assert (root/'work/repo'/path).read_bytes()==b'old\\n'
    return reply('finish',{'summary':'protected envelope write rejected'},'finish')
""".replace('TEST_PATH',repr(path)).replace('TEST_TOOL',repr(tool))
        fixture=officialfixtures.FIXTURE_SITE[:start]+completion+officialfixtures.FIXTURE_SITE[end:]
        with patch.object(officialfixtures,'FIXTURE_SITE',fixture):run,_=self.formal('success')
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual(target.read_bytes(),b'old\n')
        result=json.loads((self.root/'output/agent-result.json').read_text(encoding='utf-8'))
        self.assertEqual(result['modified_paths'],[])

    def test_task_partial_edit_cannot_change_manifest(self):
        self._blocked_envelope_write('edit_file_tool','manifest.json')

    def test_task_full_replace_cannot_change_manifest(self):
        self._blocked_envelope_write('modify_file_tool','manifest.json')

    def test_task_partial_edit_cannot_change_config(self):
        self._blocked_envelope_write('edit_file_tool','config/build.yaml')

    def test_task_full_replace_cannot_change_config(self):
        self._blocked_envelope_write('modify_file_tool','config/build.yaml')
