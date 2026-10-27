"""Selected-case freeze using synthetic account, source and ledger fixtures."""
import json
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_authority as authority, vm_bridge as bridge
from tools.evident_eval.tests import test_vm_freeze as fixtures

write=fixtures.write


class PilotFreeze(unittest.TestCase):
    def configure(self, m, root, args):
        manifest=json.loads(args['case_manifest'].read_bytes())
        proof=json.loads(args['source_tree_proof'].read_bytes())
        trees={}
        for metadata,row,cid in zip(manifest['cases'],proof['cases'],bridge.PILOT_CASES):
            metadata['case_id']=cid;metadata['case']['case_id']=cid
            row['case_id']=cid;trees[cid]=row['original_tree_hash']
        write(args['case_manifest'],manifest);write(args['source_tree_proof'],proof)
        route=bridge.template_config_for(bridge.PILOT_CASES)['vm_runner']
        for cid,row in route['routes'].items():
            row['frozen_files']=[dict(path='run.sh',bytes=1,sha256='6'*64)]
            row['case_inventory']=[dict(path='manifest.json',bytes=1,sha256='7'*64)]
            if cid==bridge.PYBIGWIG:
                row['native_proof']=dict(status='local_native_x86_probe_qualification_accepted',
                    vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,runtime_id=bridge.CORE_IMAGE,
                    boot_id='synthetic-boot',sha256='8'*64,path=bridge.BASE+'/synthetic-proof.json')
        write(m.REPO/'docs/evident-buildbench/vm-pilot-route-audit.json',dict(route_config=route))
        return trees

    def test_selected_two_freeze_binds_batch_cap_and_only_selected_source_trees(self):
        with fixtures.FreezeTests.fixture(self) as (m,root,ledger,account,args):
            trees=self.configure(m,root,args);before=ledger.read_bytes()
            with patch.object(m,'ORIGINAL_TREES',trees):
                m.create_run(root/'pilot',**args)
            config=json.loads((root/'pilot/run-config.json').read_bytes())
            self.assertEqual(config['case_ids'],bridge.PILOT_CASES)
            self.assertEqual(config['vm_original_trees'],trees)
            self.assertEqual(config['result_scope'],'seven-pilot-vm-local')
            self.assertEqual(config['vm_batch_budget']['limit_cny'],5)
            self.assertEqual(ledger.read_bytes(),before)
            refreeze=json.loads((root/'pilot/paid-refreeze.json').read_bytes())
            self.assertEqual(refreeze['config_sha256'],authority.bound_config_sha256(config))

    def test_proof_from_other_case_cannot_be_relabelled_by_manifest(self):
        with fixtures.FreezeTests.fixture(self) as (m,root,ledger,account,args):
            trees=self.configure(m,root,args)
            value=json.loads(args['source_tree_proof'].read_bytes())
            value['cases'][1]['case_id']=bridge.CORE
            write(args['source_tree_proof'],value)
            with patch.object(m,'ORIGINAL_TREES',trees),self.assertRaisesRegex(ValueError,'source_proof'):
                m.create_run(root/'pilot',**args)
            self.assertFalse((root/'pilot').exists())

    def module(self):return fixtures.FreezeTests.module(self)


if __name__=='__main__':unittest.main()
