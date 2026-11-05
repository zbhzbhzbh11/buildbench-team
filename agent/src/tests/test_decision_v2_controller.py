"""Scripted controller routing and checkpoint identity, with no real requests."""
from copy import deepcopy
import json
import tempfile
import unittest
from unittest.mock import patch

from src.common import AgentError
from src.evidence_context import EvidenceContext
from src.providers import TransportError
from src.tests import test_direct_controller as fixture


class DecisionV2ControllerTests(unittest.TestCase):
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def setUp(self):
        with patch.object(tempfile, 'tempdir', 'D:/竞赛/build-bench/tmp'):
            fixture.DirectTests.setUp(self)

    def checkpoint(self):
        return self.root / 'output/runtime/checkpoint.json'

    def test_project_receives_observed_probe_origins_in_local_and_direct_delivery(self):
        original = EvidenceContext.project
        for direct_delivery in (False, True):
            with self.subTest(direct_delivery=direct_delivery):
                routed = []

                def capture(context, *args, **kwargs):
                    routed.append(deepcopy(kwargs.get('decision_state', {})))
                    return original(context, *args, **kwargs)

                first = {'action': 'read_file', 'path': 'input/value.c'}
                if not direct_delivery:
                    first['inquiry'] = {'issue_id': 'Q1', 'purpose': 'Explain the observed invalid constant.'}
                with patch.object(EvidenceContext, 'project', capture):
                    report, _, _ = self.run_script([first,
                        {'action': 'read_file', 'path': 'input/value.c'}, {'action': 'finish'}],
                        direct_delivery=direct_delivery, decision_evidence_selection=True,
                        context_bytes=16000, tokens=480000)
                self.assertEqual(report['termination']['kind'], 'model_finished')
                self.assertTrue(routed)
                self.assertTrue(all('probe_history' in state for state in routed),
                                'Actual projection state must carry probe provenance, including empty history.')
                latest = [row for row in routed[-1]['probe_history'] if row['tool'] == 'read_file']
                self.assertEqual([row['association'] for row in latest],
                                 ['inherited_focus', 'inherited_focus'] if direct_delivery else
                                 ['explicit', 'inherited_focus'])
                self.assertTrue(all(row['issue_id'] == 'Q1' and row['evidence_ids'] for row in latest))

    def test_enabled_resume_once_preserves_candidate_and_v1_identity_rejects_before_dispatch(self):
        options = {'decision_evidence_selection': True, 'context_bytes': 16000, 'tokens': 480000}
        first, _, _ = self.run_script([{'action': 'read_file', 'path': 'input/value.c'}, self.edit(),
            TransportError('model_http_401', 'authentication', False)], **options)
        before = first['candidate']['candidate_sha256']
        resumed, provider, _ = self.run_script([{'action': 'finish'}], resume=True, **options)
        self.assertTrue(resumed['recovery']['resumed'])
        self.assertEqual(resumed['candidate']['candidate_sha256'], before)
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')
        self.assertEqual(len(provider.bodies), 1)
        self.assertEqual([row['tool'] for row in resumed['tool_results']], ['finish'])

        saved = json.loads(self.checkpoint().read_text(encoding='utf-8'))
        self.assertEqual(saved['decision_selection_version'], 'decision-evidence.2')
        state_hash = saved['state_sha256']
        saved['decision_selection_version'] = 'decision-evidence.1'
        self.checkpoint().write_text(json.dumps(saved), encoding='utf-8')
        self.assertEqual(json.loads(self.checkpoint().read_text(encoding='utf-8'))['state_sha256'], state_hash)

        def forbidden_dispatch(_):
            self.fail('An incompatible selector checkpoint must be rejected before any scripted dispatch.')

        with self.assertRaisesRegex(AgentError, 'invalid_or_stale_checkpoint'):
            self.run_script([forbidden_dispatch], resume=True, **options)

    def test_disabled_checkpoint_identity_has_no_strategy_fields(self):
        self.run_script([{'action': 'finish'}], decision_evidence_selection=False)
        saved = json.loads(self.checkpoint().read_text(encoding='utf-8'))
        for key in ('decision_evidence_selection', 'decision_selection_version', 'decision_context_bytes'):
            self.assertNotIn(key, saved)
