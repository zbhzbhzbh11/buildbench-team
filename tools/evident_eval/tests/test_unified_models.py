"""New local Chat profiles opt in; existing frozen profiles keep Responses."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import official_suite as suite, runner

PROFILES = {'deepseek':('deepseek-flash','https://api.deepseek.com/v1','metered'),
            'longcat':('LongCat-2.0','https://api.longcat.chat/openai/v1','metered'),
            'novacode':('gpt-5.6-luna','https://ai.novacode.top/v1','usage_only')}

class UnifiedModelTests(unittest.TestCase):
    def test_adapter_readiness_checks_selector_capability_not_only_file_names(self):
        from tools.evident_eval.model_config import local_chat_ready
        with tempfile.TemporaryDirectory() as temporary:
            source=Path(temporary)/'agent/src';source.mkdir(parents=True)
            for name in ('local_chat.py','official_provider.py','provider.py'):(source/name).write_text('# old fixture\n')
            self.assertFalse(local_chat_ready(temporary))
            (source/'provider.py').write_text("LOCAL_CHAT_PROTOCOL='bb-local-chat-v1'\n")
            self.assertTrue(local_chat_ready(temporary))

    def test_generic_snapshot_rejects_legacy_agent_for_new_chat_profile(self):
        import zipfile
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);run=root/'run';run.mkdir();native=root/'native';native.mkdir()
            (run/'run-config.json').write_text(json.dumps({'provider':{'name':'deepseek','protocol':'chat_completions'}}))
            with zipfile.ZipFile(run/'agent-0.1.0.zip','w') as archive:
                archive.writestr('src/provider.py','# legacy factory\n')
            with self.assertRaisesRegex(ValueError,'local_chat_agent_required'):runner.snapshot(run,native)
    def test_batch_local_profiles_freeze_bb_connection_and_policies(self):
        for vendor,(model,base,billing) in PROFILES.items():
            config={'provider':vendor,'model':model,'base_url':base,'model_protocol':'chat_completions',
                    'key_file':'/private/token','billing_mode':billing,'repair_rounds':3}
            selected=suite.model_settings(config)
            self.assertEqual(selected['endpoint'],base+'/chat/completions')
            env=suite.agent_environment('/run',config, {'PATH':'/bin','BB_MODEL_PROVIDER':'wrong','LONGCAT_API_KEY':'stale'})
            self.assertEqual(env['BB_MODEL_PROVIDER'],vendor)
            self.assertEqual(env['BB_MODEL_BASE_URL'],base)
            self.assertEqual(env['BB_MODEL_TOKEN_FILE'],'/private/token')
            self.assertEqual(env['BB_MODEL_BILLING_MODE'],billing)
            self.assertEqual(env['BB_MODEL_TIMEOUT_RETRIES'],'2' if vendor=='novacode' else '0')
            self.assertEqual(env['EVIDENT_RUN_SECONDS'],'1200')
            self.assertFalse(any(k.startswith(('LONGCAT_','DEEPSEEK_','NOVACODE_')) for k in env))
            self.assertEqual(suite.model_settings(selected),selected)

    @unittest.skipUnless(hasattr(os,'memfd_create'), 'Linux anonymous credential file')
    def test_longcat_runtime_token_survives_child_and_supervisor_without_disk_copy(self):
        with patch.dict(os.environ,{'LONGCAT_API_KEY':'offline-token'},clear=False):
            with suite.model_credential({'provider':'longcat','model_protocol':'chat_completions',
                                         'key_env':'LONGCAT_API_KEY'}) as path:
                self.assertTrue(Path(path).is_file())
                child=subprocess.check_output([sys.executable,'-c',
                    'import pathlib,sys;print(pathlib.Path(sys.argv[1]).read_text())',path],text=True)
                self.assertEqual(child.strip(),'offline-token')
            self.assertFalse(Path(path).exists())

    def test_generic_queue_chat_uses_same_profile_contract(self):
        for vendor,(model,base,billing) in PROFILES.items():
            config={'provider':{'name':vendor,'model':model,'protocol':'chat_completions','base_url':base},
                    'billing_mode':billing,'transport_retries':2 if vendor=='novacode' else 0}
            with tempfile.TemporaryDirectory() as temporary:
                path=Path(temporary)/'token'; path.write_text('offline-token')
                env=runner.provider_environment(config,token_file=str(path))
            self.assertEqual(env['BB_MODEL_PROVIDER'],vendor)
            self.assertEqual(env['BB_MODEL_BASE_URL'],base)
            self.assertNotIn('LONGCAT_API_KEY',env)

    def test_invalid_local_policy_does_not_fall_back(self):
        for changes in ({'base_url':'https://wrong/v1'}, {'model':'wrong'},
                        {'timeout_retries':2}, {'key_env':'PATH'}):
            config={'provider':'deepseek','model_protocol':'chat_completions',**changes}
            with self.assertRaises(ValueError): suite.model_settings(config)

    def test_stdin_credential_is_temporary_and_does_not_replace_unrelated_env(self):
        import io
        from tools.evident_eval.model_config import stdin_credential
        config={'provider':'longcat','model_protocol':'chat_completions','key_env':'LONGCAT_API_KEY'}
        with patch.dict(os.environ,{'LONGCAT_API_KEY':'before'}):
            with stdin_credential(config,io.StringIO('{"key":"offline-temporary"}')):
                self.assertEqual(os.environ['LONGCAT_API_KEY'],'offline-temporary')
            self.assertEqual(os.environ['LONGCAT_API_KEY'],'before')
            with self.assertRaisesRegex(ValueError,'credential_input_invalid'):
                with stdin_credential(config,io.StringIO('{"key":"bad\\nkey"}')):pass

    def test_generic_chat_freeze_accepts_original_vendor_retry_policy(self):
        import copy,hashlib
        with tempfile.TemporaryDirectory() as temporary:
            package=Path(temporary)/'agent.zip';package.write_bytes(b'fixture')
            for vendor,(model,base,billing) in PROFILES.items():
                config={'frozen':True,'code_commit':'commit','package_sha256':hashlib.sha256(b'fixture').hexdigest(),
                    'case_ids':['a'],'mode':'development','max_tool_rounds_per_attempt':30,'max_output_tokens':16000,
                    'timeout_seconds':180,'transport_retries':2 if vendor=='novacode' else 0,'stagnation_rounds':7,
                    'max_build_attempts':3,'billing_mode':billing,
                    'provider':{'name':vendor,'model':model,'base_url':base,'protocol':'chat_completions'}}
                runner.require_freeze(config,package,['a'],'commit',copy.deepcopy(config))
                changed={**config,'billing_mode':'metered' if billing=='usage_only' else 'usage_only'}
                with self.assertRaises(ValueError):runner.require_freeze(changed,package,['a'],'commit',config)
