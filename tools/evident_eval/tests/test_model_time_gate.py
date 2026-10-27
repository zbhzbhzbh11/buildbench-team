"""Literal billing-boundary fixtures; no credentials, network or production ledger."""
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import model_time_gate as gate

TZ=dt.timezone(dt.timedelta(hours=8))


def stamp(value):
    return dt.datetime.fromisoformat(value).replace(tzinfo=TZ)


def config():
    return dict(experiment_id='formal200',batch_budget_cny=60,model_time_gate=dict(
        timezone='Asia/Shanghai',case_margin_seconds=120,
        calendar=dict(ordinary_weekday_ranges=[['2026-10-26','2026-11-13']],
                      statutory_holidays=['2026-10-01'],uncertain_dates=['2026-11-02'],
                      source_url='https://www.gov.cn/zhengce/content/202511/content_7047090.htm'),
        peak_authorization=None))


class ModelTimeGateTests(unittest.TestCase):
    def test_case_start_reserves_agent_limit_and_margin_at_boundaries(self):
        for time,allowed in [('08:37:59',True),('08:38:00',True),('08:38:01',False),
                             ('08:50:00',False),('09:00:00',False),('11:59:59',False),
                             ('12:00:00',True),('13:38:00',True),('13:50:00',False),
                             ('14:00:00',False),('17:59:59',False),('18:00:00',True)]:
            with self.subTest(time=time):
                result=gate.case_start(config(),now=stamp('2026-10-26T'+time))
                self.assertEqual(result['allowed'],allowed)

    def test_midnight_weekend_holiday_and_uncertain_calendar(self):
        for time,allowed in [('2026-10-26T23:55:00',True),('2026-10-31T10:00:00',True),
                             ('2026-10-01T10:00:00',True),('2026-11-02T18:01:00',False),
                             ('2027-01-04T20:00:00',False)]:
            with self.subTest(time=time):
                self.assertEqual(gate.case_start(config(),now=stamp(time))['allowed'],allowed)

    def test_request_retry_rechecks_time_without_resetting_deadline(self):
        cfg=config()
        self.assertTrue(gate.request_start(cfg,now=stamp('2026-10-26T08:59:59'))['allowed'])
        self.assertFalse(gate.request_start(cfg,now=stamp('2026-10-26T09:00:00'))['allowed'])
        self.assertTrue(gate.request_start(cfg,now=stamp('2026-10-26T12:00:00'))['allowed'])

    def test_missing_calendar_or_invalid_margin_fails_closed(self):
        for key in ['calendar','timezone','case_margin_seconds']:
            cfg=config();del cfg['model_time_gate'][key]
            with self.subTest(key=key):
                self.assertFalse(gate.case_start(cfg,now=stamp('2026-10-26T20:00:00'))['allowed'])
        cfg=config();cfg['model_time_gate']['case_margin_seconds']=0
        self.assertFalse(gate.case_start(cfg,now=stamp('2026-10-26T20:00:00'))['allowed'])

    def test_naive_clock_is_rejected_instead_of_using_host_timezone(self):
        self.assertFalse(gate.case_start(config(),now=dt.datetime(2026,10,26,20))['allowed'])

    def test_peak_permission_is_bounded_by_experiment_budget_time_and_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg=config();path=Path(folder)/'human-peak-permission.json'
            cfg['pricing']=dict(uncached_input_cny_per_m=2,cached_input_cny_per_m=0.04,output_cny_per_m=8)
            receipt=dict(schema='buildbench-model-peak-authorization-v1',experiment_id='formal200',
                explicit_human_authorization=True,scope='R1_model_requests',
                valid_from='2026-10-26T09:00:00+08:00',valid_until='2026-10-26T12:00:00+08:00',
                max_additional_cny=60,authorization_text='User explicitly approved this experiment, interval and cap.')
            def save(value):
                path.write_text(json.dumps(value),encoding='utf-8')
                cfg['model_time_gate']['peak_authorization']=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            save(receipt)
            self.assertTrue(gate.case_start(cfg,now=stamp('2026-10-26T09:30:00'))['allowed'])
            self.assertFalse(gate.case_start(cfg,now=stamp('2026-10-26T11:50:00'))['allowed'])
            self.assertFalse(gate.request_start(cfg,now=stamp('2026-10-27T10:00:00'))['allowed'])
            for key,value in [('experiment_id','other'),('max_additional_cny',59),
                              ('explicit_human_authorization',False),('scope','all_future_experiments')]:
                bad=copy.deepcopy(receipt);bad[key]=value;save(bad)
                self.assertFalse(gate.case_start(cfg,now=stamp('2026-10-26T10:00:00'))['allowed'])
            save(receipt);path.write_text('{}',encoding='utf-8')
            self.assertFalse(gate.request_start(cfg,now=stamp('2026-10-26T10:00:00'))['allowed'])

    def test_peak_permission_cannot_keep_lower_offpeak_reservation_rates(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg=config();path=Path(folder)/'permission.json'
            value=dict(schema='buildbench-model-peak-authorization-v1',experiment_id='formal200',
                explicit_human_authorization=True,scope='R1_model_requests',
                valid_from='2026-10-26T09:00:00+08:00',valid_until='2026-10-26T12:00:00+08:00',
                max_additional_cny=60,authorization_text='Specific peak permission.')
            path.write_text(json.dumps(value),encoding='utf-8')
            cfg['model_time_gate']['peak_authorization']=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            cfg['pricing']=dict(uncached_input_cny_per_m=1,cached_input_cny_per_m=0.02,output_cny_per_m=4)
            self.assertFalse(gate.request_start(cfg,now=stamp('2026-10-26T10:00:00'))['allowed'])

    def test_require_functions_raise_a_distinct_nonfailure_wait(self):
        with self.assertRaises(gate.ModelTimeWait):
            gate.require_case_start(config(),now=stamp('2026-10-26T08:50:00'))
        with self.assertRaises(gate.ModelTimeWait):
            gate.require_request_start(config(),now=stamp('2026-10-26T09:00:00'))


if __name__=='__main__':unittest.main()
