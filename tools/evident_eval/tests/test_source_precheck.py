import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_authority as auth,vm_worker as w,case_catalog as c,case_batch as b
from tools.evident_eval.vm_bridge import VM_UUID,ENGINE


class SourcePrecheckTests(unittest.TestCase):
    def test_future_precheck_refusal_has_receipt_without_extracting_or_building(self):
        from tools.evident_eval import case_prepare_guest as guest
        from tools.evident_eval.tests.test_vm_worker import FakeExecutor
        with tempfile.TemporaryDirectory() as tmp:
            parent=Path(tmp);root=parent/'job';root.mkdir()
            request=dict(attempt_id='a'*32,case_id='fixture',round=1,candidate_hash='b'*64,
                serial_root=str(parent/'serial'),route=dict(global_lock=str(parent/'global.lock')),
                expected_vm_uuid=VM_UUID,expected_engine_id=ENGINE,source_preparation_only=True,
                Agent_executed=False,model_permission=False)
            b.once(root/'request.json',request)
            with patch.object(guest,'prepare',side_effect=w.Refused('precheck refused')), \
                 patch.object(guest,'helper',return_value=w):
                raw=guest.execute(request,root,executor=FakeExecutor())
            self.assertFalse(raw['native_extraction_started'])
            self.assertIsNone(raw['extraction_returncode'])
            self.assertEqual(raw['Case_builds'],0)
            self.assertEqual(raw['phase'],'source_preflight')
            self.assertTrue((root/'receipt.json').is_file())
    def test_only_frozen_original_auxiliary_files_are_preserved_and_Agent_check_stays_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source.tar.xz';source.write_bytes(b'source')
            dsc=root/'package.dsc';dsc.write_text('Checksums-Sha256:\n '+w.sha(source)+' 6 source.tar.xz\n')
            (root/'historical.diff.gz').write_bytes(b'history')
            rows=w.inventory(root)
            with self.assertRaises(w.Refused):w.verify_dsc(dsc,rows)
            extras=w.verify_original_dsc(dsc,rows,copy.deepcopy(rows))
            self.assertEqual([r['path'] for r in extras],['historical.diff.gz'])
            changed=copy.deepcopy(rows);changed[0]['sha256']='f'*64
            with self.assertRaisesRegex(w.Refused,'frozen original'):w.verify_original_dsc(dsc,rows,changed)

    def make_audit(self,root):
        spec=dict(case_id='fixture',inputs='known')
        request=dict(schema='buildbench-native-source-request-v1',attempt_id='a'*32,case_id='fixture',round=1,
            candidate_hash=c.digest(spec),source_spec=spec,source_preparation_only=True,
            Agent_executed=False,model_permission=False,expected_vm_uuid=VM_UUID,expected_engine_id=ENGINE,
            helper_bindings={name:'b'*64 for name in ('worker.py','prepare.py','vm_posix_archive.py')})
        b.once(root/'request.json',request)
        identity={k:request[k] for k in auth.IDENTITY_FIELDS}
        log='Traceback\nworker.Refused: DSC declared attachments differ from complete upload\n'
        files=[dict(path='request.json',bytes=(root/'request.json').stat().st_size,sha256=c.sha(root/'request.json')),
            *[dict(path=name,bytes=10,sha256=digest) for name,digest in request['helper_bindings'].items()],
            dict(path='transport.log',bytes=len(log),sha256=hashlib.sha256(log.encode()).hexdigest())]
        audit=dict(schema='buildbench-source-precheck-audit-v1',identity=identity,request_sha256=c.sha(root/'request.json'),
            job_files=files,transport_log=log,source_tree_exists=False,preparation_claim_exists=False,
            Agent_executed=False,Case_builds=0,phase='before_native_extraction',exit_code=None,reason='strict_DSC_attachment_set_refused')
        b.once(root/'audit.json',audit)
        probe=auth.SourcePrecheckProbe(identity=identity,processes=(),containers=(),complete=True,
            vm_uuid=VM_UUID,engine_id=ENGINE,request_sha256=audit['request_sha256'],
            source_tree_exists=False,preparation_claim_exists=False,job_file_records=tuple(files))
        guard=auth.HostSerialGuard(root/'lock',root/'serial.json')
        with guard.claim(identity):pass
        return guard,identity,probe

    def test_exact_refusal_can_close_only_its_own_preparation_without_inventing_exit_or_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);guard,identity,probe=self.make_audit(root)
            for _ in range(2):guard.recover_source_precheck(identity,request_evidence=root/'request.json',
                audit_evidence=root/'audit.json',probe=lambda _:probe)
            value=guard._state()
            self.assertIsNone(value['active']);self.assertEqual(len(value['completed']),1)
            self.assertIsNone(value['completed'][0]['terminal_evidence']['returncode'])
            self.assertFalse(value['completed'][0]['native_preparation_started'])

    def test_a_tree_or_nonmatching_fresh_audit_keeps_claim_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);guard,identity,probe=self.make_audit(root)
            altered=auth.dataclasses.replace(probe,source_tree_exists=True)
            with self.assertRaises(ValueError):guard.recover_source_precheck(identity,request_evidence=root/'request.json',
                audit_evidence=root/'audit.json',probe=lambda _:altered)
            self.assertIsNotNone(guard._state()['active'])
            altered=auth.dataclasses.replace(probe,job_file_records=())
            with self.assertRaises(ValueError):guard.recover_source_precheck(identity,request_evidence=root/'request.json',
                audit_evidence=root/'audit.json',probe=lambda _:altered)
            self.assertIsNotNone(guard._state()['active'])


if __name__=='__main__':unittest.main()
