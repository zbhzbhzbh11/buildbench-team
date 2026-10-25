"""No-execution claim recovery fixtures; no VM/model/production ledger."""
import copy
import hashlib
import json
import pathlib
import tempfile
import unittest
from .test_vm_authority import IDENTITY
from tools.evident_eval import vm_authority as authority
from tools.evident_eval.vm_bridge import VM_UUID, ENGINE


def encoded(value):
    return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


class PrecheckRecovery(unittest.TestCase):
    def fixture(self,root):
        request={'schema':'evident-vm-request-v1',**IDENTITY,
                 'expected_vm_uuid':VM_UUID,'expected_engine_id':ENGINE}
        payload=encoded(request); request_path=root/'request.json'; request_path.write_bytes(payload)
        (root/'request-frozen.json').write_bytes(payload); (root/'worker.py').write_bytes(b'synthetic worker')
        rows=[{'path':name,'bytes':(root/name).stat().st_size,
               'sha256':hashlib.sha256((root/name).read_bytes()).hexdigest()}
              for name in ('request.json','request-frozen.json','worker.py')]
        receipt={'schema':'evident-vm-receipt-v1',**IDENTITY,'status':'environment_failure',
                 'phase':'unknown','actionable':False,'input_verified':False,
                 'immutable_case_verified':False,'check_returncode':None,'check_exit_code':None,
                 'build_exit_code':None,'returncode':None,'files':rows,'artifacts':[],
                 'request_sha256':hashlib.sha256(payload).hexdigest()}
        path=root/'receipt.json'; path.write_bytes(encoded(receipt))
        guard=authority.HostSerialGuard(root/'lock',root/'state.json')
        with guard.claim(IDENTITY):pass
        return guard,path,request_path,receipt

    def probe(self,receipt_path,request_path,**changes):
        values={'identity':IDENTITY,'processes':(),'containers':(),'complete':True,
            'source':'host_transport','vm_uuid':VM_UUID,'engine_id':ENGINE,
            'request_sha256':hashlib.sha256(request_path.read_bytes()).hexdigest(),
            'receipt_sha256':hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
            'case_exists':False,'output_exists':False,
            'job_files':('request.json','request-frozen.json','worker.py','receipt.json','transport.log','input/a.dsc')}
        values.update(changes)
        return lambda identity:authority.PrecheckProbe(**values)

    def test_explicit_not_started_receipt_closes_claim_without_fabricating_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory); guard,path,request,_=self.fixture(root)
            guard.recover_precheck(IDENTITY,probe=self.probe(path,request),
                terminal_evidence=path,request_evidence=request)
            state=json.loads((root/'state.json').read_text())
            self.assertIsNone(state['active']); terminal=state['completed'][-1]['terminal_evidence']
            self.assertEqual(terminal['status'],'precheck_refused_no_execution')
            self.assertIsNone(terminal['returncode'])

    def test_execution_marks_or_incomplete_raw_inventory_cannot_be_cleared(self):
        variants=[{'input_verified':True},{'check_argv':['real check']},{'build_exit_code':1},
                  {'returncode':1},{'log':'x.log'},{'files':[]},{'artifacts':[{'path':'a.deb'}]}]
        for change in variants:
            with self.subTest(change=change),tempfile.TemporaryDirectory() as directory:
                root=pathlib.Path(directory); guard,path,request,receipt=self.fixture(root)
                receipt.update(change); path.write_bytes(encoded(receipt))
                with self.assertRaises(ValueError):guard.recover_precheck(IDENTITY,
                    probe=self.probe(path,request),terminal_evidence=path,request_evidence=request)
                self.assertIsNotNone(json.loads((root/'state.json').read_text())['active'])

    def test_fresh_typed_transport_proof_must_bind_idle_and_no_case_or_output(self):
        changes=[{'case_exists':True},{'output_exists':True},{'complete':False},
                 {'processes':({'pid':123},)},{'containers':('active',)},
                 {'vm_uuid':'wrong'},{'receipt_sha256':'0'*64},
                 {'job_files':('request.json','case/manifest.json')}, {'source':'caller_dictionary'}]
        for change in changes:
            with self.subTest(change=change),tempfile.TemporaryDirectory() as directory:
                root=pathlib.Path(directory); guard,path,request,_=self.fixture(root)
                with self.assertRaises(ValueError):guard.recover_precheck(IDENTITY,
                    probe=self.probe(path,request,**change),terminal_evidence=path,request_evidence=request)

    def test_normal_host_probe_or_changed_evidence_does_not_qualify(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory); guard,path,request,_=self.fixture(root)
            callback=lambda _:authority.HostProbe(IDENTITY,(),(),True)
            with self.assertRaises(ValueError):guard.recover_precheck(IDENTITY,
                probe=callback,terminal_evidence=path,request_evidence=request)
            (root/'worker.py').write_bytes(b'changed')
            with self.assertRaises(ValueError):guard.recover_precheck(IDENTITY,
                probe=self.probe(path,request),terminal_evidence=path,request_evidence=request)
