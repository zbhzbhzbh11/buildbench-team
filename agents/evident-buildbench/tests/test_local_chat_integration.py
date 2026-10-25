"""Run the unchanged supervised module and real tools with local Chat fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import test_official_integration as official_fixture
from test_local_chat import PROFILES

class LocalChatIntegrationTests(unittest.TestCase):
    def formal(self,vendor,*,over_limit=False,scenario='success'):
        base,model=PROFILES[vendor]
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        root=Path(temporary.name)
        for folder in ('input','work/repo','output','fixture'):(root/folder).mkdir(parents=True)
        (root/'input/case.json').write_text(json.dumps({'case_id':'offline-local-chat',
            'platform':{'source_arch':'x86_64','target_arch':'aarch64'}}))
        (root/'input/initial-build.log').write_text('error: old should be repaired\n')
        (root/'work/repo/README').write_text('old\n')
        token=root/'token';token.write_text('synthetic-official-token')
        script=official_fixture.FIXTURE_SITE.replace(
            "assert request.full_url=='http://official-fixture.invalid/v1/chat/completions'",
            "assert request.full_url==os.environ['BB_MODEL_BASE_URL']+'/chat/completions'").replace(
            "assert body['model']=='injected-official-alias' and body['store'] is False and body['n']==1",
            "assert body['model']==os.environ['BB_MODEL_NAME'] and body['n']==1")
        if over_limit:script=script.replace("'completion_tokens':20","'completion_tokens':16001")
        script=script.replace('        return Response(value)',
            "        if scenario=='malformed':\n            value['choices'][0]['message']['tool_calls'][0]['function']['arguments']={}\n        return Response(value)")
        script+='\nurllib.request.urlopen=lambda request,timeout: Opener().open(request,timeout)\n'
        (root/'fixture/sitecustomize.py').write_text(script)
        env={k:v for k,v in os.environ.items() if not k.startswith(('BB_MODEL_','EVIDENT_'))}
        env.update(BB_WORKSPACE=str(root),BB_MODEL_PROVIDER=vendor,BB_MODEL_BASE_URL=base,
            BB_MODEL_NAME=model,BB_MODEL_TOKEN_FILE=str(token),PYTHONPATH=str(root/'fixture'),
            OFFICIAL_FIXTURE_SCENARIO=scenario,EVIDENT_RUN_SECONDS='15')
        run=subprocess.run([sys.executable,'-B','-m','src.main'],
            cwd=Path(__file__).resolve().parents[1],env=env,capture_output=True,timeout=10)
        self.assertFalse((root/'output/fixture-network-attempts.jsonl').exists())
        return root,run

    def test_all_profiles_use_supervised_entrypoint_and_edit_tools(self):
        for vendor in PROFILES:
            with self.subTest(vendor=vendor):
                root,run=self.formal(vendor)
                self.assertEqual(run.returncode,0,run.stdout+run.stderr)
                self.assertEqual((root/'work/repo/README').read_text(),'repaired\n')
                result=json.loads((root/'output/case-result.json').read_text(encoding='utf-8'))
                self.assertEqual(result['build_status'],'unverified')
                self.assertEqual(result['build_attempts'],0)
                self.assertEqual(result['budget']['http_calls'],4)
                self.assertEqual(result['budget']['unpriced_http_calls'],4 if vendor=='novacode' else 0)

    def test_formal_entrypoint_continues_after_complete_over_limit_reply(self):
        root,run=self.formal('novacode',over_limit=True)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertEqual((root/'work/repo/README').read_text(),'repaired\n')
        protocol=json.loads((root/'output/agent-result.json').read_text(encoding='utf-8'))
        self.assertEqual(protocol['status'],'completed')
        self.assertEqual(protocol['modified_paths'],['README'])
        self.assertEqual(len((root/'output/fixture-observed.jsonl').read_text().splitlines()),4)
        self.assertIn(b'model_output_limit_ignored',run.stderr)
        self.assertEqual(len(list((root/'output').rglob('*-warning.json'))),4)

    def test_formal_entrypoint_still_rejects_invalid_over_limit_reply(self):
        for scenario,code in (('length','response_output_limit'),('refusal','official_response_refusal'),
                              ('malformed','official_invalid_tool_calls')):
            with self.subTest(scenario=scenario):
                root,run=self.formal('novacode',over_limit=True,scenario=scenario)
                self.assertEqual(run.returncode,1,run.stdout+run.stderr)
                self.assertIn(code.encode(),run.stdout)
                self.assertEqual((root/'work/repo/README').read_text(),'old\n')
                self.assertFalse((root/'output/agent-result.json').exists())
                self.assertEqual(len((root/'output/fixture-observed.jsonl').read_text().splitlines()),1)
                self.assertNotIn(b'model_output_limit_ignored',run.stderr)
