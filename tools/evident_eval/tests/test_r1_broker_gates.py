"""Actual host broker with fake transport, fake credentials and a temporary book."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import vm_authority as a,model_time_gate as gate,vm_broker
from tools.evident_eval.tests import test_vm_broker as broker_tests
from tools.evident_eval.tests.test_model_time_gate import config as time_config,stamp

FIXTURE_TIME=stamp('2026-10-26T08:59:50')


class FixtureClock(dt.datetime):
    @classmethod
    def now(cls,tz=None):
        return FIXTURE_TIME.astimezone(tz) if tz else FIXTURE_TIME.replace(tzinfo=None)


class R1BrokerGateTests(unittest.TestCase):
    def fixture(self):
        clock=patch.object(dt,'datetime',FixtureClock);clock.start();self.addCleanup(clock.stop)
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        helper=broker_tests.BrokerTests();self.addCleanup(helper.doCleanups)
        values=helper.fixture(Path(folder.name))
        broker,cfg,binding,kwargs,calls,ledger,response=values
        broker.config.update(experiment_mode='website_r1',**time_config())
        return values

    def test_peak_reservation_never_writes_even_the_temporary_book(self):
        broker,cfg,binding,kwargs,calls,ledger,response=self.fixture()
        before=ledger.read_bytes()
        with patch.object(a,'_utcnow',return_value=stamp('2026-10-26T09:00:00')):
            with self.assertRaises(gate.ModelTimeWait):
                broker.reserve(dict(request_id='1',amount_cny='.2',stage='synthetic-case'))
        self.assertEqual(before,ledger.read_bytes());self.assertEqual(calls,[])

    def test_every_attempt_rechecks_the_time_before_provider_send(self):
        broker,cfg,binding,kwargs,calls,ledger,response=self.fixture()
        reserved=broker.reserve(dict(request_id='1',amount_cny='.2',stage='synthetic-case'))
        with patch.object(a,'_utcnow',return_value=stamp('2026-10-26T09:00:00')):
            with self.assertRaises(gate.ModelTimeWait):
                broker.responses(dict(request_id='1',ticket=reserved['ticket'],raw_b64=broker_tests.BrokerTests.raw(),timeout_seconds=10))
        self.assertEqual(calls,[])
        self.assertEqual(json.loads(Path(kwargs['journal_path']).read_bytes())['requests']['1']['status'],'reserved')

    def test_boundary_recheck_follows_potentially_slow_account_authorization(self):
        broker,cfg,binding,kwargs,calls,ledger,response=self.fixture()
        reserved=broker.reserve(dict(request_id='1',amount_cny='.2',stage='synthetic-case'))
        current={'now':dt.datetime.now(dt.timezone.utc)};original=broker.ledger.authorize_reserved
        def after_account(ticket):
            result=original(ticket);current['now']=stamp('2026-10-26T09:00:00');return result
        with patch.object(a,'_utcnow',side_effect=lambda:current['now']),patch.object(broker.ledger,'authorize_reserved',side_effect=after_account):
            with self.assertRaises(gate.ModelTimeWait):
                broker.responses(dict(request_id='1',ticket=reserved['ticket'],raw_b64=broker_tests.BrokerTests.raw(),timeout_seconds=10))
        self.assertEqual(calls,[])

    def test_cached_completed_response_can_be_read_in_peak_without_resend(self):
        broker,cfg,binding,kwargs,calls,ledger,response=self.fixture()
        reserved=broker.reserve(dict(request_id='1',amount_cny='.2',stage='synthetic-case'))
        request=dict(request_id='1',ticket=reserved['ticket'],raw_b64=broker_tests.BrokerTests.raw(),timeout_seconds=10)
        result=broker.responses(request)
        with patch.object(a,'_utcnow',return_value=stamp('2026-10-26T09:00:00')):
            self.assertEqual(broker.responses(request),result)
        self.assertEqual(len(calls),1)

    def test_new_experiment_can_bind_selected_014_without_swapping_legacy_constant(self):
        broker,cfg,binding,kwargs,calls,ledger,response=self.fixture()
        cfg.update(experiment_mode='website_r1',agent_version='0.1.14',
            package_sha256='bb92943048e15e7272d0eb4b28b8ad43b5622d0851cf100bf9ff3540b815dcd6',
            agent_source_commit='f322049fd49f675daa54794f7e66ec2d339aa0e6')
        binding.update(package_sha256=cfg['package_sha256'],config_sha256=a.bound_config_sha256(cfg))
        freeze_path=Path(cfg['vm_authority']['refreeze_path']);value=json.loads(freeze_path.read_bytes())
        value['config_sha256']=binding['config_sha256'];cfg['vm_authority']['refreeze_sha256']=broker_tests.write(freeze_path,value)
        kwargs['journal_path']=Path(kwargs['journal_path']).with_name('selected-014.json')
        selected=vm_broker.HostBroker(cfg,binding,**kwargs)
        self.assertEqual(selected.binding['package_sha256'],cfg['package_sha256'])
        self.assertEqual(vm_broker.PACKAGE_SHA,'bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769')

    def test_new_experiment_can_bind_selected_015_without_swapping_legacy_constant(self):
        broker,cfg,binding,kwargs,calls,ledger,response=self.fixture()
        cfg.update(experiment_mode='website_r1',agent_version='0.1.15',
            package_sha256='2a3a2ac70c8ab5f9ee0613ef46cf253f0652cbbde533c0604142bb990b6f076f',
            agent_source_commit='7874977922a3c9d9530d58455438e3bf313360a2')
        binding.update(package_sha256=cfg['package_sha256'],config_sha256=a.bound_config_sha256(cfg))
        freeze_path=Path(cfg['vm_authority']['refreeze_path']);value=json.loads(freeze_path.read_bytes())
        value['config_sha256']=binding['config_sha256'];cfg['vm_authority']['refreeze_sha256']=broker_tests.write(freeze_path,value)
        kwargs['journal_path']=Path(kwargs['journal_path']).with_name('selected-015.json')
        selected=vm_broker.HostBroker(cfg,binding,**kwargs)
        self.assertEqual(selected.binding['package_sha256'],cfg['package_sha256'])
        self.assertEqual(vm_broker.PACKAGE_SHA,'bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769')


if __name__=='__main__':unittest.main()
