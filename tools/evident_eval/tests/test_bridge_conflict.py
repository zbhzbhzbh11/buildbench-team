"""Real target, persisted conflicting receipt, and owned Sender/Receiver chain."""
import copy,hashlib,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tools.evident_eval.tests import test_build_outcome_channel as outcomes
from tools.evident_eval.outcome_bridge import Receiver,Sender,validate_fact


class BridgeConflict(unittest.TestCase):
    def conflict(self,root,actual):
        helper=outcomes.OutcomeContract();helper.run_target(root,'raise SystemExit('+str(actual)+')')
        path=helper.raw(root);doc=json.loads(path.read_bytes());payload=doc['payload']
        payload['exit_code']=7 if actual==0 else 0
        doc['sha256']=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        path.write_text(json.dumps(doc))
        fact=helper.run_target(root,'raise SystemExit('+str(actual)+')')
        identity=helper.identity()
        launcher=dict(case_id=identity['case_id'],build_id=identity['build_request_id'],round=1,
            origin=identity['origin'],candidate_hash=identity['candidate_hash'],environment=identity['environment_id'],
            image=identity['image_digest'],build_entry=dict(path=identity['entry_path'],sha256=identity['entry_sha256']))
        return fact,launcher

    def test_real_conflicts_cross_sender_receiver_in_both_orders(self):
        for actual in (0,7):
            with self.subTest(actual=actual),tempfile.TemporaryDirectory() as tmp:
                fact,identity=self.conflict(Path(tmp),actual);receiver=Receiver(identity)
                try:
                    with patch.dict(os.environ,EVIDENT_OUTCOME_SOCKET=str(receiver.path),EVIDENT_OUTCOME_TOKEN=receiver.token):sender=Sender(identity)
                    self.assertTrue(sender.send('terminal',outcome=fact));sender.close();receiver.close()
                    self.assertEqual(receiver.fact,fact,receiver.errors)
                finally:
                    if receiver.thread.is_alive():receiver.close()

    def test_invalid_conflict_cannot_become_named_blocker(self):
        with tempfile.TemporaryDirectory() as tmp:
            fact,identity=self.conflict(Path(tmp),0)
            cases=[]
            for field,value in [('exit_code',0),('signal',11),('result_known',True),('launch_state','unknown'),
                                ('outcome_observed_by_supervisor',False),('rule_hash','0'*64),('evidence',[]),
                                ('difference_fields',['exit_code'])]:
                cases.append({**fact,field:value})
            for change in ('hash','identity','binding','identical','source'):
                bad=copy.deepcopy(fact)
                if change=='hash':bad['evidence'][0]['sha256']='0'*64
                elif change=='source':bad['evidence'][0]['extra']='unvalidated'
                else:
                    payload=bad['evidence'][1]['payload']
                    if change=='identity':payload['identity']['case_id']='other'
                    elif change=='binding':payload['target_pid']+=1
                    else:
                        for item in bad['evidence']:
                            item['payload']['exit_code']=0
                            item['sha256']=hashlib.sha256(json.dumps(item['payload'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
                    bad['evidence'][1]['sha256']=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                cases.append(bad)
            cases.append({**fact,'evidence':fact['evidence'][:1]})
            for index,bad in enumerate(cases):
                with self.subTest(index=index),self.assertRaises(ValueError):validate_fact(bad,identity)
