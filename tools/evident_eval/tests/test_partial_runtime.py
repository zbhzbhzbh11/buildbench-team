"""Offline child with a protocol double; no real model, Smoke or build."""
import hashlib
import json
import pathlib
import shutil
import tempfile
import unittest

from tools.evident_eval import controlled_runtime as runtime
from tools.evident_eval.tests import test_controlled_deepseek as fixtures


def offline_partial_http(self, raw):
    ws=self.trace.parent.parent
    marker=ws/'partial-requests'
    count=int(marker.read_text())+1 if marker.exists() else 1
    marker.write_text(str(count))
    if count==1:
        name='replace_text_tool'
        args={'file_path':'probe','expected_hash':hashlib.sha256(b'before\n').hexdigest(),
              'old_text':'before','new_text':'after'}
    else:name,args='finish',{'summary':'offline mechanical edit'}
    return {'status':'completed','output':[{'type':'function_call','call_id':str(count),
        'name':name,'arguments':json.dumps(args)}],'usage':{'input_tokens':10,'output_tokens':10}}


class PartialRuntime(unittest.TestCase):
    def test_partial_edit_updates_existing_first_edit_observation_without_build(self):
        fixture=fixtures.ControlledDeepSeek()
        with tempfile.TemporaryDirectory() as directory:
            ws,run,case,cfg=fixture.make(directory,total=8)
            fixture.qualify_fixture(run,cfg)  # Synthetic gate fixture, never a qualification.
            agent=pathlib.Path(directory)/'offline-agent'
            repo=pathlib.Path(__file__).resolve().parents[3]
            shutil.copytree(repo/'agents/evident-buildbench/src',agent/'src')
            with (agent/'src/provider.py').open('a') as stream:
                stream.write('\nfrom tools.evident_eval.tests.test_partial_runtime import offline_partial_http\nProvider.http = offline_partial_http\n')
            result=runtime.run_episode(ws,agent,case,run,cfg,secret='offline-placeholder',cleanup=lambda:[])
            self.assertEqual(result['model_status'],'completed',result)
            self.assertEqual((ws/'work/repo/probe').read_bytes(),b'after\n')
            self.assertIsNotNone(result['first_edit_seconds'])
            self.assertEqual(result['model_rounds'],2)
            self.assertEqual(result['build_attempts'],0)
            self.assertEqual(result['synchronous_build_feedback_seconds'],0)
