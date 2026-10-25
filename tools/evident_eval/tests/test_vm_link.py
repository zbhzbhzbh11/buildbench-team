import importlib
import importlib.util
import unittest
import tempfile
import pathlib
import json


class LinkTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_link'))
        return importlib.import_module('tools.evident_eval.vm_link')

    def test_remote_paths_never_escape_new_session(self):
        m=self.module()
        self.assertEqual(m.remote_child('/opt/buildbench-results/runner-vm-v1/sessions/abc','data/a.zip'),
                         '/opt/buildbench-results/runner-vm-v1/sessions/abc/data/a.zip')
        for path in ('../old','/etc/shadow','x/../../old','a\\b'):
            with self.subTest(path=path),self.assertRaises(ValueError):m.remote_child('/opt/buildbench-results/runner-vm-v1/sessions/abc',path)

    def test_archived_mnt_d_evidence_verifies_without_rewriting_receipt(self):
        import os,hashlib
        if os.name!='nt':self.skipTest('native Windows path mapping')
        from tools.evident_eval.platform_rounds import evidence_files
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            p=pathlib.Path(tmp)/'raw.txt';p.write_bytes(b'original evidence')
            original='/mnt/d'+str(p).replace('\\','/')[2:]
            ref={'path':original,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
            evidence_files([ref]);self.assertEqual(ref['path'],original)

    def test_path_rebase_has_component_boundary_and_preserves_nonpaths(self):
        m=self.module()
        value={'dsc':'/opt/job/workspace/output/a.dsc','message':'read /opt/job/workspace/foo',
               'other':'/opt/job/workspace-old/a'}
        got=m.rebase(value,'/opt/job/workspace','D:/mirror/workspace')
        self.assertEqual(got['dsc'],'D:/mirror/workspace/output/a.dsc')
        self.assertEqual(got['message'],value['message']);self.assertEqual(got['other'],value['other'])

    def test_agent_terminal_cannot_be_reused_for_wrong_round_or_request(self):
        m=self.module()
        request={'attempt_id':'a'*32,'case_id':'case','round':1,'config_sha256':'f'*64,
                 'config_binding_sha256':'b'*64,'broker':{'binding':{'session_id':'c'*32}}}
        receipt={'schema':'evident-vm-agent-receipt-v1',**{k:request[k] for k in ('attempt_id','case_id','round','config_sha256','config_binding_sha256')},
            'binding':request['broker']['binding'],'request_sha256':m.digest(request),
            'vm_uuid':m.VM_UUID,'engine_id':m.ENGINE,'agent_process':{'exit_code':0,'cleanup_error':None},
            'final_probe':{'complete':True,'processes':[],'containers':[]}}
        m.verify_agent_receipt(request,receipt)
        receipt['round']=2
        with self.assertRaises(ValueError):m.verify_agent_receipt(request,receipt)

    def test_host_serial_claim_accepts_real_Agent_schema_without_relabeling_build(self):
        from tools.evident_eval.vm_authority import HostSerialGuard,HostProbe
        identity={'attempt_id':'a'*32,'case_id':'case','round':1,'candidate_hash':'b'*64}
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            p=pathlib.Path(tmp);receipt=p/'receipt.json'
            receipt.write_text(json.dumps({'schema':'evident-vm-agent-receipt-v1',
                'attempt_id':identity['attempt_id'],'case_id':'case','round':1,'request_sha256':'b'*64,
                'agent_process':{'exit_code':0,'cleanup_error':None,'watchdog_timeout':False}}),encoding='utf-8')
            guard=HostSerialGuard(p/'lock',p/'state')
            with guard.claim(identity) as lease:
                lease.complete(probe=lambda actual:HostProbe(actual,(),(),True),terminal_evidence=receipt)
            state=json.loads((p/'state').read_text(encoding='utf-8'))
            self.assertEqual(state['completed'][0]['terminal_evidence']['status'],'agent_completed')

    def test_validation_copies_preserve_verified_linux_tree_modes(self):
        from tools.evident_eval.tests.test_vm_mirror import MirrorTests
        from tools.evident_eval.vm_mirror import bind_posix_inventory
        from tools.evident_eval.source import inventory
        from tools.evident_eval import local_rounds
        with tempfile.TemporaryDirectory(dir='D:/竞赛/build-bench/tmp') as tmp:
            ws,raw,ref=MirrorTests().fixture(pathlib.Path(tmp))
            original=ws/'output/agent-delivery/roundtrip'
            bind_posix_inventory(original,raw['roundtrip_inventory'],ref)
            self.assertTrue(hasattr(local_rounds,'copy_final_source'),'post-Agent copy must preserve bound modes')
            final=local_rounds.copy_final_source(ws,{'dsc':str(original.parent/'a.dsc')})
            self.assertEqual(inventory(final/'work/repo'),raw['roundtrip_inventory'])
            self.assertEqual(inventory(final/'original-source'),raw['roundtrip_inventory'])


if __name__=='__main__':unittest.main()
