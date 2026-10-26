"""Real coordinator with isolated stand-in execution; no Agent or HTTP imports."""
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import case_catalog as c,website_r1 as r1
from tools.evident_eval.tests.test_model_time_gate import config as time_config,stamp


class StandIn:
    simulation=False
    def __init__(self):self.calls=[]
    def perform(self,request,directory):
        self.calls.append(request['case_id'])
        return dict(task_id=request['task_id'],case_id=request['case_id'],round=1,binding=c.digest(request),
                    state='completed',delivery_status='unchanged',model_request_states=[],actual_Agent_executed=False)
    def observe(self,request,directory):
        raise AssertionError('completed requests must not be repeated')


class PrestartGateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.cfg=time_config();self.cfg.update(schema=r1.SCHEMA,mode='website_r1',
            execution_enabled=True,max_rounds=1,agent_total_seconds=1200,automatic_feedback_rounds=False,
            local_build_enabled=False,website_upload_enabled=False,shared_remaining_observed_cny=75,
            case_ids=[f'case-{n:03}' for n in range(200)])
        self.batch=r1.R1Batch.create(Path(self.temp.name)/'batch',self.cfg['case_ids'],config=self.cfg)
        self.runtime=StandIn()

    def auth(self):
        return dict(explicit_human_start=True,config_sha256=c.digest(self.cfg),budget_cny=60)

    def test_unapproved_python_entry_never_reaches_execution(self):
        with self.assertRaisesRegex(ValueError,'not_authorized'):
            self.batch.run(self.runtime)
        self.assertEqual(self.runtime.calls,[])
        self.assertEqual(list(self.batch.root.rglob('intent.json')),[])

    def test_time_wait_creates_no_intent_and_resume_uses_each_r1_once(self):
        with patch('tools.evident_eval.model_time_gate._utcnow',return_value=stamp('2026-10-26T08:50:00')):
            result=self.batch.run(self.runtime,authorization=self.auth())
        self.assertEqual(self.runtime.calls,[])
        self.assertEqual(result['cases'][0]['delivery_status'],'waiting_offpeak')
        self.assertEqual(list(self.batch.root.rglob('intent.json')),[])
        with patch('tools.evident_eval.model_time_gate._utcnow',return_value=stamp('2026-10-26T12:00:00')):
            self.batch.run(self.runtime,authorization=self.auth())
            self.batch.run(self.runtime,authorization=self.auth())
        self.assertEqual(len(self.runtime.calls),200)
        self.assertEqual(len(set(self.runtime.calls)),200)

    def test_manual_stop_survives_a_later_offpeak_run(self):
        stop=self.batch.root/'STOP';stop.write_text('human stop',encoding='utf-8')
        with patch('tools.evident_eval.model_time_gate._utcnow',return_value=stamp('2026-10-26T18:00:00')):
            result=self.batch.run(self.runtime,authorization=self.auth())
        self.assertEqual(self.runtime.calls,[])
        self.assertEqual(stop.read_text(encoding='utf-8'),'human stop')
        self.assertEqual(result['cases'][0]['delivery_status'],'manual_stop')

    def test_budget_mismatch_blocks_before_time_admission_and_execution(self):
        auth=self.auth();auth['budget_cny']=61
        with self.assertRaisesRegex(ValueError,'budget_not_authorized'):
            self.batch.run(self.runtime,authorization=auth)
        self.assertEqual(self.runtime.calls,[])
        self.assertEqual(list(self.batch.root.rglob('intent.json')),[])

    def test_partial_input_coverage_requires_its_own_explicit_start_scope(self):
        self.cfg['input_blocked_case_ids']=self.cfg['case_ids'][:5]
        batch=r1.R1Batch.create(Path(self.temp.name)/'partial',self.cfg['case_ids'],config=self.cfg)
        with self.assertRaisesRegex(ValueError,'partial_input_scope'):
            batch.run(self.runtime,authorization=self.auth())
        self.assertEqual(self.runtime.calls,[])

    def test_missing_or_incorrect_declared_block_list_cannot_hide_frozen_blocks(self):
        self.cfg['website_r1_frozen_inputs']={cid:dict(ready=n>=5) for n,cid in enumerate(self.cfg['case_ids'])}
        for declared in (None,[]):
            cfg=dict(self.cfg)
            if declared is not None:cfg['input_blocked_case_ids']=declared
            authorization=dict(explicit_human_start=True,config_sha256=c.digest(cfg),budget_cny=60)
            with self.subTest(declared=declared),self.assertRaises(ValueError):
                r1.require_start(cfg,authorization)
        auth=self.auth();auth['allow_partial_inputs']=True
        r1.require_start(self.cfg,auth)

    def test_STOP_cannot_change_completed_or_already_started_execution_facts(self):
        from tools.evident_eval.source import save
        first=self.cfg['case_ids'][0]
        for status,actual in [('candidate_saved',True),('running',None)]:
            row=self.batch.state(first);row.update(delivery_status=status,actual_Agent_executed=actual,task='existing-task')
            save(self.batch.path(first)/'state.json',row)
            (self.batch.root/'STOP').write_text('keep human stop',encoding='utf-8')
            self.batch.run(self.runtime,authorization=self.auth())
            self.assertEqual(self.batch.state(first),row)
        self.assertEqual(self.runtime.calls,[])

    def test_wait_and_stop_states_export_without_becoming_repair_failures(self):
        from tools.evident_eval.source import save
        states=['waiting_offpeak','manual_stop','pre_start_blocked']
        for cid,status in zip(self.cfg['case_ids'],states):
            row=self.batch.state(cid);row['delivery_status']=status;save(self.batch.path(cid)/'state.json',row)
        exported=self.batch.compat_export()
        self.assertEqual([row['state'] for row in exported['cases'][:3]],['ready','ready','runner_blocked'])
        self.assertEqual([row['delivery_status'] for row in exported['cases'][:3]],states)
        self.assertFalse(exported['agent_executed'])


if __name__=='__main__':unittest.main()
