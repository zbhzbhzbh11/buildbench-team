"""Offline selected-profile and atomic five-CNY tests. No real ledger/network."""
import concurrent.futures
import copy
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_bridge as bridge, vm_authority as authority
from tools.evident_eval.tests import test_vm_authority as fixtures

E='launchpad-noble-amd64-arm64-ectrans-50e45e72102d'
P='launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce'


class PilotProfiles(unittest.TestCase):
    def config(self):
        self.assertTrue(hasattr(bridge,'template_config_for'), 'explicit selected pilot profile must exist')
        c=bridge.template_config_for([E,P])
        for route in c['vm_runner']['routes'].values():
            route['frozen_files']=[dict(path='run.sh',bytes=1,sha256='a'*64)]
            route['case_inventory']=[dict(path='manifest.json',bytes=1,sha256='b'*64)]
        proof=copy.deepcopy(bridge.template_config()['vm_runner']['routes'][bridge.CORE])
        # Synthetic proof only: no native executable/VM invocation.
        c['vm_runner']['routes'][P]['native_proof']=dict(status='local_native_x86_probe_qualification_accepted',vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,runtime_id=bridge.CORE_IMAGE,boot_id='synthetic-boot',sha256='c'*64,path=bridge.BASE+'/synthetic-proof.json')
        c['vm_runner_sha256']=bridge.request_digest(c['vm_runner'])
        return c

    def test_selected_two_profiles_have_correct_architecture_commands_and_budget(self):
        c=self.config();bridge.validate_config(c)
        e,p=(c['vm_runner']['routes'][x] for x in (E,P))
        self.assertEqual(e['kind'],'ectrans');self.assertEqual(e['script'],e['root']+'/run.sh')
        self.assertEqual(p['kind'],'pybigwig');self.assertEqual(p['script_sha256'],bridge.CORE_SCRIPT_SHA)
        self.assertEqual({x['image_id'] for x in (e,p)},{bridge.CORE_IMAGE})
        self.assertEqual([x['inner_timeout_seconds'] for x in (e,p)],[3600,3600])

    def test_unselected_case_wrong_image_and_missing_native_proof_rejected(self):
        c=self.config()
        for mutate in (lambda x:x.update(case_ids=[E,bridge.CORE]),lambda x:x['vm_runner']['routes'][E].update(image_id=bridge.DIGEST_IMAGE),lambda x:x['vm_runner']['routes'][P].update(native_proof={}),lambda x:x.pop('vm_batch_budget')):
            bad=copy.deepcopy(c);mutate(bad);bad['vm_runner_sha256']=bridge.request_digest(bad['vm_runner'])
            with self.assertRaises(ValueError):bridge.validate_config(bad)


class PilotBudget(unittest.TestCase):
    def fixture(self,root):
        config,path,prefix=fixtures.HostAuthorityTests.fixture(self,authority,root)
        config['vm_batch_budget']=dict(schema='evident-model-batch-budget-v1',id='e'*64,limit_cny=5)
        frozen=pathlib.Path(config['vm_authority']['refreeze_path']);value=json.loads(frozen.read_text())
        value['config_sha256']=authority.bound_config_sha256(config)
        config['vm_authority']['refreeze_sha256']=fixtures.write(frozen,value)
        return config,path,prefix

    def catalog_fixture(self, root, limit=10):
        config,path,prefix=self.fixture(root)
        config['vm_case_catalog']={'schema':'buildbench-vm-catalog-freeze-v1'}
        config['vm_batch_budget']['limit_cny']=limit
        frozen=pathlib.Path(config['vm_authority']['refreeze_path']);value=json.loads(frozen.read_text())
        value['config_sha256']=authority.bound_config_sha256(config)
        config['vm_authority']['refreeze_sha256']=fixtures.write(frozen,value)
        return config,path,prefix

    def test_catalog_ten_cny_concurrent_reservations_share_original_ledger(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            config,path,prefix=self.catalog_fixture(pathlib.Path(tmp))
            with patch.object(authority,'CANONICAL_LEDGER',path):
                ledger=authority.HostLedger(config)
                def reserve(_):
                    try:return ledger.reserve('1','synthetic-http')
                    except ValueError:return None
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:tickets=list(pool.map(reserve,range(15)))
                self.assertEqual(sum(t is not None for t in tickets),10)
                book=ledger.load();self.assertEqual(book['records'][:len(prefix)],prefix)
                before=path.read_bytes()
                with self.assertRaisesRegex(ValueError,'batch.*budget'):ledger.reserve('0.01','synthetic-http')
                self.assertEqual(path.read_bytes(),before)

    def test_catalog_existing_batch_cannot_change_limit_even_with_new_freeze(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            root=pathlib.Path(tmp);config,path,prefix=self.catalog_fixture(root)
            with patch.object(authority,'CANONICAL_LEDGER',path):
                ledger=authority.HostLedger(config);ledger.reserve('1','synthetic-http')
                bad=copy.deepcopy(config);bad['vm_batch_budget']['limit_cny']=11
                frozen=pathlib.Path(bad['vm_authority']['refreeze_path']);value=json.loads(frozen.read_text())
                value['config_sha256']=authority.bound_config_sha256(bad)
                bad['vm_authority']['refreeze_sha256']=fixtures.write(frozen,value)
                with self.assertRaisesRegex(ValueError,'batch.*limit'):authority.HostLedger(bad)

    def test_catalog_budget_cannot_be_zero_negative_or_above_shared_cap(self):
        for limit in [0,-1,201]:
            with self.subTest(limit=limit),tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
                config,path,prefix=self.catalog_fixture(pathlib.Path(tmp),limit)
                with patch.object(authority,'CANONICAL_LEDGER',path):
                    with self.assertRaisesRegex(ValueError,'batch|invalid_money'):authority.HostLedger(config)

    def test_competing_holds_never_exceed_five_and_history_is_unchanged(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            config,path,prefix=self.fixture(pathlib.Path(tmp))
            with patch.object(authority,'CANONICAL_LEDGER',path):
                ledger=authority.HostLedger(config)
                def reserve(_):
                    try:return ledger.reserve('1','synthetic-http')
                    except ValueError:return None
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:tickets=list(pool.map(reserve,range(12)))
                self.assertEqual(sum(t is not None for t in tickets),5,'batch5 must count concurrent unsettled reservations')
                data=ledger.load();self.assertEqual(data['records'][:len(prefix)],prefix)
                self.assertTrue(all(x.get('budget_batch_id')=='e'*64 for x in data['records'][len(prefix):]))

    def test_settlement_releases_only_unused_hold_and_failed_extra_append_is_atomic(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            config,path,prefix=self.fixture(pathlib.Path(tmp))
            with patch.object(authority,'CANONICAL_LEDGER',path):
                ledger=authority.HostLedger(config);first=ledger.reserve('4','synthetic');ledger.settle(first,'1',{'tokens':1})
                last=ledger.reserve('4','synthetic');before=path.read_bytes()
                with self.assertRaisesRegex(ValueError,'batch.*budget'):ledger.reserve('0.01','synthetic')
                self.assertEqual(path.read_bytes(),before)
                self.assertEqual(ledger.reserve('4','synthetic',ticket=last),last)
                ledger.authorize_reserved(last)
                self.assertEqual(ledger.load()['records'][:len(prefix)],prefix)

    def test_batch_cap_cannot_be_raised_and_other_batch_is_not_charged(self):
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            config,path,prefix=self.fixture(pathlib.Path(tmp))
            with patch.object(authority,'CANONICAL_LEDGER',path):
                first=authority.HostLedger(config);first.reserve('5','synthetic')
                other=copy.deepcopy(config);other['vm_batch_budget']['id']='f'*64
                # A second explicitly frozen synthetic group shares the same book/lock.
                frozen=pathlib.Path(other['vm_authority']['refreeze_path']);value=json.loads(frozen.read_text());value['config_sha256']=authority.bound_config_sha256(other);other['vm_authority']['refreeze_sha256']=fixtures.write(frozen,value)
                second=authority.HostLedger(other);second.reserve('1','other-synthetic')
                self.assertEqual(len(second.load()['records']),len(prefix)+2)
                with self.assertRaises(ValueError):first.reserve('0.1','synthetic')
                bad=copy.deepcopy(other);bad['vm_batch_budget']['limit_cny']=6
                frozen=pathlib.Path(bad['vm_authority']['refreeze_path']);value=json.loads(frozen.read_text());value['config_sha256']=authority.bound_config_sha256(bad);bad['vm_authority']['refreeze_sha256']=fixtures.write(frozen,value)
                with self.assertRaisesRegex(ValueError,'batch'):authority.HostLedger(bad)


if __name__=='__main__':unittest.main()
