from copy import deepcopy
from pathlib import Path
import unittest

from tools.evident_eval import case_catalog as c, hosted_budget_amendment as module
from tools.evident_eval.case_batch import ref
from tools.evident_eval.source import save
from tools.evident_eval.tests import test_hosted_gateway_recovery as fixtures


class ParallelSourceTests(unittest.TestCase):
    setUp=fixtures.GatewayRecoveryTests.setUp
    recovery=fixtures.GatewayRecoveryTests.recovery

    def proof(self):
        _,gateway=self.recovery(runtime_v2=True)
        root=Path(self.authorization['budget_amendment']['path']).parent
        references={}
        for name in ('native_writer','gateway','scheduler_module','worker_module'):
            path=root/('parallel_'+name+'.py');path.write_text('# isolated source fixture '+name);references[name]=ref(path)
        collection=root/'collection.json';save(collection,dict(fixed_denominator=200))
        data=dict(schema='buildbench-runner-parallel-admission-v1',scope='two_case_same_native_authority',
            explicit_human_authorization=True,max_slots=2,effective_combined_cap_cny='200',agent_total_seconds=1200,
            owner_recovery_allowed=True,**references,
            predecessor_native_writer=gateway['native_writer'],predecessor_gateway=gateway['replacement_gateway'],
            budget_amendment=self.authorization['budget_amendment'],model=self.config['model'],
            agent_zip_sha256=self.config['agent']['zip']['sha256'],runner_module=ref(Path(module.__file__).resolve()),
            native_authorization_sha256=self.config['hosted_rounds']['incremental_gateway']['authority_authorization']['sha256'],
            collection=ref(collection),freeze_set=[ref(root/'batch/freeze.json')],
            code_review=gateway['code_review'],authorization_evidence=gateway['authorization_evidence'],
            **{key:self.period[key] for key in ('authority_id','period_id','authority_lock','successor_grant_sha256','account_identity_sha256')})
        path=root/'parallel.json';save(path,data);self.authorization['parallel_admission']=ref(path)
        return path,data

    def test_separately_authorized_parallel_sources_keep_registered_cap_lineage(self):
        _,proof=self.proof()
        result=module.BudgetAmendment(self.config,self.authorization,self.period)
        self.assertEqual(result.native_writer,proof['native_writer'])
        self.assertEqual(result.effective_gateway,proof['gateway'])
        self.assertEqual(result.reference,proof['budget_amendment'])
        self.assertEqual(result.receipt_source_bindings[-1],dict(native_writer=proof['native_writer'],effective_gateway=proof['gateway']))
        self.assertEqual(len(result.receipt_source_bindings),3)

    def test_wrong_authority_agent_model_source_lineage_and_slot_count_are_rejected(self):
        path,proof=self.proof()
        for key,value in [('max_slots',3),('effective_combined_cap_cny','400'),('agent_total_seconds',1201),
                          ('owner_recovery_allowed',False),('model',{}),('agent_zip_sha256','f'*64),
                          ('authority_lock','/unrelated/lock'),('budget_amendment',{}),
                          ('predecessor_native_writer',{}),('predecessor_gateway',{}),('runner_module',{})]:
            with self.subTest(key=key):
                save(path,dict(proof,**{key:value}));self.authorization['parallel_admission']=ref(path)
                with self.assertRaises(ValueError):module.BudgetAmendment(self.config,self.authorization,self.period)

    def test_source_and_proof_are_rechecked_before_accepting_native_snapshot(self):
        _,proof=self.proof();result=module.BudgetAmendment(self.config,self.authorization,self.period)
        Path(proof['native_writer']['path']).write_text('# changed')
        with self.assertRaises(ValueError):
            result.check_snapshot(dict(effective_combined_cap_cny='200',budget_cap_amendment=proof['budget_amendment']))

    def test_historical_isolation_sources_require_a_whole_identical_policy_pair(self):
        path,proof=self.proof();history=deepcopy(proof)
        root=path.parent
        for key in ('native_writer','gateway'):
            old=root/('historical_'+key+'.py');old.write_text('# exact older source '+key)
            history[key]=ref(old)
        historical=root/'historical-parallel.json';save(historical,history)
        proof['historical_parallel_authorizations']=[ref(historical)];save(path,proof)
        self.authorization['parallel_admission']=ref(path)
        policy=module.BudgetAmendment(self.config,self.authorization,self.period)
        pair=dict(native_writer=history['native_writer'],effective_gateway=history['gateway'])
        self.assertIn(pair,policy.receipt_source_bindings)
        self.assertNotIn(dict(native_writer=history['native_writer'],effective_gateway=proof['gateway']),policy.receipt_source_bindings)
        changed=deepcopy(history);changed['max_slots']=3;save(historical,changed)
        proof['historical_parallel_authorizations']=[ref(historical)];save(path,proof)
        self.authorization['parallel_admission']=ref(path)
        with self.assertRaisesRegex(ValueError,'historical_policy_changed'):
            module.BudgetAmendment(self.config,self.authorization,self.period)


if __name__=='__main__':unittest.main()
