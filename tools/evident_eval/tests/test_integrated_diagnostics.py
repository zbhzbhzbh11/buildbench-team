import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tools.evident_eval import official
from tools.evident_eval.official_feedback_v2 import Backend
from tools.evident_eval.tests import test_official_feedback as fixtures
from tools.evident_eval.official_feedback import candidate_hash

class IntegratedDiagnostics(unittest.TestCase):
    def test_capture_shim_preserves_official_image_and_limits(self):
        env={'EVIDENT_CAPTURE_CODE':'/code','EVIDENT_CAPTURE_TOOLS':'/tools','EVIDENT_CAPTURE_IDENTITY':'{"origin":"baseline"}'}
        with patch.dict('os.environ',env):
            args=official.docker_arguments(['run','--rm',official.IMAGE,'--input','/in'],'job')
        self.assertIn('/evident-code/tools/evident_eval/official_capture_entry.py',args)
        self.assertIn('--network=none',args);self.assertIn('--pull=never',args)
    def test_host_has_diagnostic_operations(self):
        self.assertTrue(hasattr(Backend,'diagnostic_service'),'v2 host does not connect retained diagnosis')
    def test_capture_configuration_requires_complete_pins(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);code=root/'code';tools=root/'tools';code.mkdir();tools.mkdir()
            unrelated=root/'unrelated';unrelated.write_text('x')
            capture=dict(code_root=str(code),tools_root=str(tools),environment='e',pins={str(unrelated):official.sha(unrelated)})
            with self.assertRaisesRegex(ValueError,'capture'):
                official.capture_environment(capture,{'case_id':'c','architecture':'amd64'},root/'out','candidate',False)
    def test_C05_C06_C07_C19_real_host_dispatch_identity_and_replay(self):
        h=fixtures.OfficialFeedback(methodName='runTest');h.setUp();self.addCleanup(h.doCleanups)
        b=Backend(h.run,h.row,h.config,h.ws,h.baseline,{},lambda event:None,lambda *args:None)
        req=dict(protocol='agent-feedback-v2',case_id=h.row['case_id'],round=1,candidate_hash=candidate_hash(h.ws/'work/repo'),
            operation='request_diagnostic',arguments=dict(kind='test_crash',step_id='s',question='stack'),validation_id='a'*32,remaining_seconds=1000)
        unavailable=b.handle(req);self.assertEqual(unavailable['status'],'unavailable');self.assertEqual(unavailable['real_diagnostic_runs'],0)
        class Service:
            runs=0
            def request(self,args,seconds,cancel=None):
                if cancel is None:raise AssertionError('host cancellation not wired')
                self.runs+=1;return dict(status='observed',candidate_hash=req['candidate_hash'],real_diagnostic_runs=1)
        service=Service();req['validation_id']='b'*32
        with patch.object(b,'diagnostic_service',return_value=service):
            first=b.handle(req);self.assertEqual(first,b.handle(req));self.assertEqual(service.runs,1)
            with self.assertRaisesRegex(ValueError,'reused_request_identity'):
                b.handle({**req,'arguments':{**req['arguments'],'question':'different'}})
            (h.ws/'work/repo/code').write_text('new input')
            with self.assertRaisesRegex(ValueError,'stale_candidate'):b.handle(req)
        self.assertEqual(b.builds,0);self.assertEqual(b.excluded,0)

