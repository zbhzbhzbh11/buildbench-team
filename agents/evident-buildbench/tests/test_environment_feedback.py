import pathlib
import tempfile
import unittest

from src.evidence import EvidenceState
from src.debian_tools import log_excerpt


class EnvironmentFeedback(unittest.TestCase):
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
