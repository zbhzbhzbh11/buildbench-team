import pathlib
import tempfile
import unittest

from src.evidence import EvidenceState
from src.debian_tools import log_excerpt


class EnvironmentFeedback(unittest.TestCase):
    def test_target_execution_failure_reaches_controller_with_its_real_log(self):
        import json
        from src.case_adapter import CaseContext
        from src.controller import AutoRepairClient
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            for name in ['input','work/repo','output']:(root/name).mkdir(parents=True)
            (root/'input/case.json').write_text(json.dumps({'case_id':'fixture','platform':{'source_arch':'amd64','target_arch':'riscv64'}}))
            (root/'input/initial-build.log').write_text('original error\n')
            client=AutoRepairClient(CaseContext.load(root,'development'),None)
            def backend(candidate):return {'candidate_hash':candidate,'status':'functional_check_failed','failure_stage':'target_execution','log_path':'actual-target.log','valid_repair':False}
            client.backend=backend
            result=client.dispatch('check_build_result','{}')
            self.assertEqual(result.get('status'),'functional_check_failed')
            self.assertEqual(client.current()['current_build_status'],'functional_check_failed')
            self.assertEqual(client.current()['feedback']['log_path'],'actual-target.log')
            self.assertFalse(client.current()['feedback']['valid_repair'])

    def test_other_environment_success_does_not_override_requested_environment(self):
        state=EvidenceState({'candidate_hash':'h','environment_hash':'A','status':'build_failed'})
        state.update_feedback({'candidate_hash':'h','environment_hash':'B','status':'success','artifacts':[{'name':'fixture.deb'}]},'h')
        self.assertEqual(state.current('h',environment_hash='A')['current_build_status'],'build_failed')
        self.assertEqual(state.current('h',environment_hash='B')['current_build_status'],'success')
        self.assertEqual(state.current('h',environment_hash='C')['current_build_status'],'unverified')
        self.assertEqual(state.current('changed',environment_hash='B')['current_build_status'],'unverified')

    def test_earliest_effective_error_is_preserved_before_followup_cleanup_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'log';path.write_text('setup\nfatal error: lfstack.push\n'+'later progress\n'*90+'package .: no Go files\nmake: Error 2\n')
            result=log_excerpt(path)
            self.assertEqual(result['first_error']['line'],2)
            self.assertIn('lfstack',result['first_error']['text'])
            self.assertIn('no Go files',result['excerpt'])
