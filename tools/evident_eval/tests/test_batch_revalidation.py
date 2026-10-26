import copy
import json
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import vm_worker as w
from tools.evident_eval.source import sha


class RevalidationTests(unittest.TestCase):
    def test_only_explicit_terminal_same_candidate_infrastructure_repair_may_repeat_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            job=Path(tmp)
            raw=dict(schema='evident-vm-receipt-v1',attempt_id='1'*32,case_id='case-a',
                candidate_hash='a'*64,status='environment_failure',phase='prepare',
                final_probe=dict(complete=True,processes=[],containers=[]))
            (job/'receipt.json').write_text(json.dumps(raw))
            past=dict(state='completed',attempt_id='1'*32,case_id='case-a',candidate_hash='a'*64,
                      job_dir=str(job),receipt_sha256=sha(job/'receipt.json'))
            request=dict(attempt_id='2'*32,case_id='case-a',candidate_hash='a'*64,catalog_binding={'qualified':True},
                revalidation=dict(infrastructure_restored=True,previous_attempts=[
                    dict(attempt_id='1'*32,receipt_sha256=past['receipt_sha256'])]))
            self.assertTrue(w.revalidation_allowed(request,past))
            for change in ('no_authorization','different_candidate','changed_receipt','source_failure','running'):
                req=copy.deepcopy(request);old=copy.deepcopy(past)
                if change=='no_authorization':req.pop('revalidation')
                if change=='different_candidate':req['candidate_hash']='b'*64
                if change=='changed_receipt':old['receipt_sha256']='f'*64
                if change=='source_failure':
                    raw['status']='source_failure';(job/'receipt.json').write_text(json.dumps(raw))
                    old['receipt_sha256']=sha(job/'receipt.json');req['revalidation']['previous_attempts'][0]['receipt_sha256']=old['receipt_sha256']
                if change=='running':old['state']='running'
                self.assertFalse(w.revalidation_allowed(req,old),change)


if __name__=='__main__':unittest.main()
