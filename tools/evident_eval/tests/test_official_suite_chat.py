"""Offline launcher contracts; no model service, Docker or real extraction."""
import csv
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.evident_eval import official_suite as suite


class OfficialChatSuiteTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os,'memfd_create'), 'Linux anonymous credential file')
    def test_new_local_chat_batches_freeze_policies_without_key_material(self):
        for vendor,billing in (('deepseek','usage_only'),('longcat','metered'),('novacode','usage_only')):
            profile=self.root/(vendor+'-profile.json')
            profile.write_text(json.dumps({'provider':vendor,'model_protocol':'chat_completions',
                'billing_mode':billing,'key_env':vendor.upper()+'_API_KEY'}))
            run=self.root/(vendor+'-run')
            ready=self.prepare(run,env={vendor.upper()+'_API_KEY':'local-offline-secret'},profile=profile)
            self.assertTrue(ready['ready'])
            frozen=json.loads((run/'run-config.json').read_text())
            self.assertEqual(frozen['model_protocol'],'chat_completions')
            self.assertEqual(frozen['repair_rounds'],3)
            self.assertEqual(frozen['billing_mode'],billing)
            self.assertIsNone(frozen['key_file'])
            self.assertTrue((run/'STOP').exists())
            for path in run.rglob('*.json'):
                self.assertNotIn('local-offline-secret',path.read_text())

    @unittest.skipUnless(hasattr(os,'memfd_create'), 'Linux anonymous credential file')
    def test_local_chat_requires_capable_agent_before_baseline_build(self):
        with zipfile.ZipFile(self.agent_zip,'w') as archive:
            for name in ('local_eval.py','feedback.py','runtime.py','official_provider.py'):
                archive.writestr('src/'+name,'# legacy fixture\n')
            archive.writestr('src/provider.py','# no local Chat selector\n')
        profile=self.root/'local-profile.json'
        profile.write_text(json.dumps({'provider':'deepseek','model_protocol':'chat_completions',
                                     'key_env':'DEEPSEEK_API_KEY'}))
        ready=self.prepare(self.root/'legacy-agent-chat',env={'DEEPSEEK_API_KEY':'fixture-token'},profile=profile)
        self.assertFalse(ready['ready'])
        self.assertFalse(ready['local_chat_adapter_ready'])
        self.assertEqual(ready['case_builds_this_check'],0)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.token = self.root / 'task-token'
        self.token.write_text('offline-only-token', encoding='utf-8')
        self.repo = self.root / 'repo'
        implementation = self.repo / 'tools/evident_eval'
        implementation.mkdir(parents=True)
        (implementation / '__init__.py').write_text('')
        self.dataset = self.root / 'dataset'
        self.bundle = self.root / 'bundle'
        (self.bundle / 'tools').mkdir(parents=True)
        script = self.bundle / 'tools/build-case-docker'
        script.write_text('# offline material fixture\n')
        self.script_hash = suite.sha(script)
        self.selection = self.root / 'selection.csv'
        rows = []
        for number in range(10):
            cid = 'case-' + str(number)
            rows.append({'case_id':cid, 'direction':'x86_64 -> aarch64',
                         'target_architecture':'arm64'})
            public = self.dataset / 'x86_64-to-aarch64' / cid
            for folder in ('source/input', 'checksums', 'logs'):
                (public / folder).mkdir(parents=True)
            source = public / 'source/input/toy.dsc'
            source.write_text('Source: fixture\n')
            (public / 'checksums/source-input.sha256.json').write_text(json.dumps({
                'aggregate_sha256':'fixture', 'files':[{'path':'toy.dsc',
                'bytes':source.stat().st_size, 'sha256':suite.sha(source)}]}))
            (public / 'case.json').write_text(json.dumps({
                'case_id':cid, 'integrity':{'source_input_aggregate_sha256':'fixture'}}))
            (public / 'logs/target-failure.log').write_text('fixture failure\n')
            material = self.bundle / 'cases' / cid
            material.mkdir(parents=True)
            (material / 'buildconfig').write_text('fixture config')
            (material / 'dependency-lock').write_text('fixture lock')
            (material / 'manifest.json').write_text(json.dumps({'case_id':cid, 'build':{
                'architecture':'arm64', 'buildconfig':'buildconfig',
                'dependency_lock':'dependency-lock', 'timeout_seconds':1}}))
        with self.selection.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        self.agent_zip = self.root / 'agent.zip'
        with zipfile.ZipFile(self.agent_zip, 'w') as archive:
            for name in ('local_eval.py', 'feedback.py', 'runtime.py', 'official_provider.py','local_chat.py'):
                archive.writestr('src/' + name, '# offline fixture\n')
            archive.writestr('src/provider.py',"LOCAL_CHAT_PROTOCOL='bb-local-chat-v1'\n")
        self.env = {'BB_MODEL_BASE_URL':'https://model.example/v1',
                    'BB_MODEL_NAME':'organizer-alias', 'BB_MODEL_TOKEN_FILE':str(self.token)}

    def prepare(self, run, env=None, profile=None):
        def extract(command, **kwargs):
            if command[:2] != ['dpkg-source', '-x']:
                raise AssertionError('unexpected external command')
            source = Path(command[-1])
            source.mkdir(parents=True)
            (source / 'message.py').write_text('message = "fixture"\n')
            return subprocess.CompletedProcess(command, 0)
        with patch.dict(os.environ, self.env if env is None else env, clear=True), \
             patch.object(suite.shutil, 'which', return_value='offline-tool'), \
             patch.object(suite.subprocess, 'run', side_effect=extract), \
             patch.object(suite.official, 'SCRIPT_SHA256', self.script_hash), \
             contextlib.redirect_stdout(io.StringIO()):
            return suite.prepare(self.repo, self.dataset, self.selection,
                                 self.agent_zip, run, bundle=self.bundle, model_profile=profile)

    def test_new_batch_defaults_to_official_and_freezes_only_configuration(self):
        run = self.root / 'new-run'
        ready = self.prepare(run)
        config = json.loads((run / 'run-config.json').read_text())
        self.assertEqual(config['provider'], 'official')
        self.assertEqual(config['model'], 'organizer-alias')
        self.assertEqual(config['base_url'], 'https://model.example/v1')
        self.assertEqual(config['endpoint'], 'https://model.example/v1/chat/completions')
        self.assertEqual(config['key_file'], str(self.token))
        self.assertTrue(ready['ready'])
        self.assertTrue((run / 'STOP').is_file())
        self.assertEqual(ready['model_requests_this_check'], 0)
        self.assertEqual(ready['case_builds_this_check'], 0)
        for path in run.rglob('*.json'):
            self.assertNotIn('offline-only-token', path.read_text())
        self.assertFalse(any(p.name == 'task-token' for p in run.rglob('*')))

    def test_official_environment_uses_frozen_settings_and_removes_personal_credentials(self):
        config = {'provider':'official', 'base_url':'https://model.example/v1/',
                  'model':'organizer-alias', 'key_file':str(self.token)}
        ambient = {**self.env, 'BB_MODEL_NAME':'wrong', 'DEEPSEEK_API_KEY':'private',
                   'NOVACODE_TIMEOUT_RETRIES':'2', 'LONGCAT_API_KEY':'private', 'PATH':'unchanged'}
        env = suite.agent_environment(self.root, config, ambient)
        self.assertEqual(env['EVIDENT_PROVIDER'], 'official')
        self.assertEqual(env['BB_MODEL_BASE_URL'], 'https://model.example/v1')
        self.assertEqual(env['BB_MODEL_NAME'], 'organizer-alias')
        self.assertEqual(env['BB_MODEL_TOKEN_FILE'], str(self.token))
        self.assertEqual(env['PATH'], 'unchanged')
        self.assertFalse(any(k.startswith(('DEEPSEEK_', 'NOVACODE_', 'LONGCAT_')) for k in env))

    def test_missing_official_configuration_never_falls_back_to_personal_model(self):
        for missing in self.env:
            with self.subTest(missing=missing):
                run = self.root / ('missing-' + missing)
                env = {k:v for k,v in self.env.items() if k != missing}
                env.update(EVIDENT_PROVIDER='novacode', NOVACODE_API_KEY='personal')
                with self.assertRaisesRegex(ValueError, 'official_'):
                    self.prepare(run, env)
                self.assertFalse(run.exists())

    def test_profile_can_use_injected_values_and_ready_check_does_not_read_ambient_settings(self):
        profile = self.root / 'profile.json'
        profile.write_text(json.dumps({'provider':'official'}))
        run = self.root / 'profile-run'
        self.prepare(run, profile=profile)
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(suite.shutil, 'which', return_value='offline-tool'), \
             patch.object(suite.official, 'SCRIPT_SHA256', self.script_hash):
            self.assertTrue(suite.check_ready(run)['ready'])

    def test_official_base_url_and_fixed_request_options_are_validated(self):
        config = {'provider':'official', 'base_url':'https://model.example/v1',
                  'model':'organizer-alias'}
        self.assertEqual(suite.model_settings(config)['endpoint'],
                         'https://model.example/v1/chat/completions')
        for changed in ({'base_url':'https://model.example/v1/chat/completions'},
                        {'base_url':'https://user:password@model.example/v1'},
                        {'reasoning_effort':'none'}, {'max_output_tokens':32000}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                suite.model_settings({**config, **changed})

    def test_official_readonly_token_does_not_require_personal_key_permissions(self):
        self.token.chmod(0o444)
        try:
            self.assertTrue(self.prepare(self.root / 'readonly-run')['ready'])
        finally:
            self.token.chmod(0o600)

    def test_explicit_local_profile_never_inherits_official_configuration(self):
        config = {'provider':'deepseek', 'key_file':'/private/local.key'}
        env = suite.agent_environment(self.root, config, self.env)
        self.assertEqual(env['EVIDENT_PROVIDER'], 'deepseek')
        self.assertEqual(env['DEEPSEEK_API_KEY_FILE'], '/private/local.key')
        self.assertFalse(any(key.startswith('BB_MODEL_') for key in env))

    def test_old_agent_package_without_official_adapter_is_not_ready(self):
        with zipfile.ZipFile(self.agent_zip, 'w') as archive:
            for name in ('local_eval.py', 'feedback.py', 'runtime.py'):
                archive.writestr('src/' + name, '# old offline fixture\n')
        ready = self.prepare(self.root / 'old-agent-run')
        self.assertFalse(ready['ready'])
        self.assertFalse(ready['official_model_adapter_ready'])

    def test_legacy_unlabelled_frozen_batch_still_selects_original_luna(self):
        config = {'schema':'evident.official10.v1', 'key_file':'/private/original.key'}
        env = suite.agent_environment(self.root, config, self.env)
        self.assertEqual(env['EVIDENT_PROVIDER'], 'novacode')
        self.assertEqual(env['NOVACODE_API_KEY_FILE'], '/private/original.key')
        self.assertFalse(any(k.startswith('BB_MODEL_') for k in env))


if __name__ == '__main__':
    unittest.main()
