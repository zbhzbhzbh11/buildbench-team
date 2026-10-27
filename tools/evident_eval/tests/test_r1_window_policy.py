"""Pure authorization checks for the new window workflow; no batches or I/O."""
import copy
import unittest
from tools.evident_eval import website_r1 as r1,case_catalog as c


class WindowPolicyTests(unittest.TestCase):
    def config(self):
        return dict(schema=r1.SCHEMA,experiment_mode='website_r1',execution_enabled=True,
            batch_budget_cny=60,shared_remaining_observed_cny=75,max_rounds=1,agent_total_seconds=1200,
            automatic_feedback_rounds=False,local_build_enabled=False,website_upload_enabled=False,
            case_ids=[f'case-{n:03}' for n in range(200)],
            website_submission_policy=dict(schema='buildbench-r1-window-submission-v1',
                mode='offpeak_R1_peak_website_batches',requires_all_R1_complete=False))

    def authorization(self,cfg):
        return dict(explicit_human_start=True,config_sha256=c.digest(cfg),budget_cny=cfg['batch_budget_cny'])

    def test_window_workflow_needs_final_website_submission_permission(self):
        cfg=self.config();auth=self.authorization(cfg)
        with self.assertRaisesRegex(ValueError,'website_submission_not_authorized'):r1.require_start(cfg,auth)
        auth['website_development_validation_submission']=True
        r1.require_start(cfg,auth)
        # The same hash-bound whole-workflow approval covers later normal batches.
        r1.require_start(cfg,auth)

    def test_malformed_policy_cannot_silently_restore_wait_for_all(self):
        for change in ({'schema':'unknown'},{'mode':'wait_for_all'},{'requires_all_R1_complete':True}):
            cfg=self.config();cfg['website_submission_policy'].update(change)
            auth=self.authorization(cfg);auth['website_development_validation_submission']=True
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'window_policy_changed'):
                r1.require_start(cfg,auth)

    def test_budget100_does_not_raise_or_reset_shared_remaining(self):
        cfg=self.config();cfg.update(batch_budget_cny=100,shared_remaining_observed_cny='75.78084724')
        before=copy.deepcopy(cfg);auth=self.authorization(cfg)
        auth['website_development_validation_submission']=True
        # 100 is a batch ceiling, not a requirement to pre-fund100. Actual
        # request reservations still face the ledger and live-account limits.
        r1.require_start(cfg,auth)
        self.assertEqual(cfg,before)
        cfg['shared_remaining_observed_cny']=0;auth=self.authorization(cfg)
        auth['website_development_validation_submission']=True
        with self.assertRaisesRegex(ValueError,'budget_not_authorized'):r1.require_start(cfg,auth)
