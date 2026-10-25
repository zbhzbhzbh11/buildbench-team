"""Named observation choices cannot change the owned target contract."""
import hashlib
from pathlib import Path
import tempfile
import types
import unittest
import sys
from unittest.mock import patch
from tools.evident_eval.layered_official import Capture
from tools.evident_eval import official


class CaptureStrategy(unittest.TestCase):
    def test_unknown_strategy_rejected_before_any_launch(self):
        for value in ('all', '', None, 0, {}, 'basic;read'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'invalid_trace_mode'):
                Capture({'trace_mode': value}, ())

    def test_named_strategy_bound_to_frozen_identity(self):
        for mode in ('off', 'basic', 'failure_detail'):
            identity = official.capture_identity({'environment': 'synthetic', 'candidate_hash': 'c', 'trace_mode': mode},
                                                {'case_id': 'toy', 'architecture': 'amd64'}, '/synthetic/out', None, False)
            self.assertEqual(identity.get('trace_mode'), mode)

    def test_failure_detail_default_and_legacy_rejection(self):
        from tools.evident_eval.trace_strategy import capture_policy,syscall_filter,BASIC_FILTER
        self.assertEqual(Capture({},()).trace_mode,'failure_detail')
        for mode in ('basic','failure_detail'):
            self.assertEqual(syscall_filter(mode),BASIC_FILTER)
            self.assertNotIn('%file',syscall_filter(mode))
            self.assertNotIn('%memory',syscall_filter(mode))
        with self.assertRaisesRegex(ValueError,'superseded_continuous_detailed'):
            Capture({'trace_mode':'detailed'},())
        identity=official.capture_identity({'environment':'e','candidate_hash':'c'},
            {'case_id':'toy','architecture':'amd64'},'/synthetic/out',None,False)
        self.assertEqual(identity['capture_policy'],capture_policy('failure_detail'))

    def test_named_diagnostic_policy_blocks_disabled_and_legacy_scenes(self):
        from tools.evident_eval.trace_strategy import capture_policy
        from tools.evident_eval.layered_diagnostics import LayeredDiagnostics
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ('off','basic','failure_detail'):
                service=LayeredDiagnostics(Path(tmp)/mode,'/missing','e',capture_policy=capture_policy(mode))
                service.scenes['s:f']=(Path(tmp)/'receipt',{'identity':{},'failure':{}},'old')
                with patch('tools.evident_eval.layered_replay.execute',side_effect=AssertionError('must not execute')):
                    caps=service.capabilities();result=service.request({'step_id':'s:f','kind':'test_crash'},900)
                self.assertEqual(caps['steps'],[])
                self.assertEqual(result['real_diagnostic_runs'],0)
                reason='post_failure_detail_disabled' if mode!='failure_detail' else 'capture_policy_mismatch'
                self.assertIn(reason,caps['unavailable_steps']['s:f']['missing'])
                self.assertEqual(caps['capture_policy'],capture_policy(mode))
                self.assertEqual(service.state['runs'],0)

    def test_backend_passes_policy_without_enabling_other_entries(self):
        from tools.evident_eval.tests import test_official_feedback as fixtures
        from tools.evident_eval.official_feedback_v2 import Backend
        from tools.evident_eval.trace_strategy import capture_policy
        h=fixtures.OfficialFeedback(methodName='runTest');h.setUp();self.addCleanup(h.doCleanups)
        h.row['profile']['failure_capture']={'tools_root':'/missing','trace_mode':'basic'}
        backend=Backend(h.run,h.row,h.config,h.ws,h.baseline,{},lambda e:None,lambda *a:None)
        self.assertEqual(backend.diagnostic_service().capture_policy,capture_policy('basic'))

    def test_off_executes_once_without_observer_preparation(self):
        fixture = Path(__file__).parent / 'fixtures/official_runtime'
        sys.path.insert(0, str(fixture)); self.addCleanup(sys.path.remove, str(fixture))
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        from tools.evident_eval.trace_capture import TraceSession
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); recipe=root/'x.spec';recipe.write_text('# synthetic')
            build=root/'build'; build.write_text('#!/bin/sh\necho started >> starts\nexit 7\n');build.chmod(0o755)
            identity=dict(build_id='off',case_id='toy',candidate_hash='c',environment='e',origin='baseline',trace_mode='off',
                          build_entry={'path':str(build),'sha256':hashlib.sha256(build.read_bytes()).hexdigest()})
            capture=Capture(identity,('/bin/true',))
            manifest=types.SimpleNamespace(case_id='toy',package_type='rpm',build=BuildSettings(recipe,root/'conf',(),'amd64',5,1,'chroot'))
            with patch.object(TraceSession, 'prepare', side_effect=AssertionError('off must not prepare observer')) as prepared:
                result=capture.run_build(manifest,root,Workspace(root,root/'fs'),root/'build.log',build)
            prepared.assert_not_called()
            self.assertEqual(result.exit_code,7)
            self.assertEqual((root/'starts').read_text().splitlines(),['started'])
            self.assertEqual(capture.outcome['observer']['status'],'observation_disabled')
            from tools.evident_eval.outcome_bridge import Receiver,Sender
            import os
            receiver=Receiver(identity)
            try:
                with patch.dict(os.environ,EVIDENT_OUTCOME_SOCKET=str(receiver.path),EVIDENT_OUTCOME_TOKEN=receiver.token):
                    sender=Sender(identity)
                self.assertTrue(sender.send('terminal',outcome=capture.outcome));sender.close();receiver.close()
                self.assertEqual(receiver.fact,capture.outcome,receiver.errors)
            finally:
                if receiver.thread.is_alive():receiver.close()


if __name__=='__main__': unittest.main()
