import json
import copy
import unittest
import test_controller as fixtures
from src.controller import AutoRepairClient

class RecordArguments(unittest.TestCase):
    setUp = fixtures.Controller.setUp

    def snapshot(self, client):
        with client.state.investigation.connect() as db:
            database=list(db.iterdump())
        files={p.relative_to(self.ctx.output).as_posix():p.read_bytes()
               for p in self.ctx.output.rglob('*') if p.is_file() and '.sqlite3' not in p.name}
        return copy.deepcopy((client.state.history,client.state.feedback,client.repair_records,
                              client.investigation_record,database,files))

    def test_boolean_fields_strict_and_invalid_records_atomic(self):
        client=AutoRepairClient(self.ctx,fixtures.Sequence([]))
        client.dispatch('record_repair',json.dumps({'record_json':json.dumps({'expected_observation':[{'observation_id':'a'}]})}))
        fields=('stage_executed','claimed_exists','confirmed','change_effective',
                'trial_prerequisites_checked','falsification_condition_met')
        for field in fields:
            for value in ('false',0,1,{},[],None):
                record={'issue_id':client.state.investigation.issue_id,
                        'feedback_analysis':{'candidate_hash':client.state.feedback.get('candidate_hash'),
                        'validation_id':client.state.feedback.get('validation_id'),
                        'observations':{'a':{'stage_executed':True,'status':'observed','evidence_refs':[]},
                                        'later':{field:value}}}}
                before=self.snapshot(client)
                result=client.dispatch('record_investigation',json.dumps({'record_json':json.dumps(record)}))
                self.assertEqual(result.get('error'),'invalid_record_arguments',(field,value,result))
                self.assertEqual(before,self.snapshot(client))

    def test_false_and_missing_stage_never_confirm_observation(self):
        from src.record_schema import parse_record
        from src.repair_plan import reconcile_observations
        for flags in ({},{'stage_executed':False}):
            observation={'status':'observed','evidence_refs':['e'],**flags}
            record={'feedback_analysis':{'observations':{'a':observation}}}
            self.assertEqual(parse_record(json.dumps(record),'record_investigation'),record)
            result=reconcile_observations({'candidate_hash':'c','expected_observation':[{'observation_id':'a'}]},
                {'candidate_hash':'c','observations':{'a':observation}},lambda ref:True)
            self.assertEqual(result[0]['status'],'unknown')

    def test_late_invalid_relation_does_not_write_observation_history(self):
        client=AutoRepairClient(self.ctx,fixtures.Sequence([]))
        client.dispatch('record_repair',json.dumps({'record_json':json.dumps({'expected_observation':[{'observation_id':'a'}]})}))
        client.state.feedback.update(candidate_hash=client.initial_hash,validation_id='v')
        record={'issue_id':client.state.investigation.issue_id,
                'relation':{'from':'missing','to':'missing','type':'call','from_location':'1','to_location':'1'},
                'feedback_analysis':{'candidate_hash':client.initial_hash,'validation_id':'v','observations':{}}}
        before=self.snapshot(client)
        result=client.dispatch('record_investigation',json.dumps({'record_json':json.dumps(record)}))
        self.assertFalse(result.get('success',True))
        self.assertEqual(before,self.snapshot(client))

    def test_invalid_records_do_not_crash_or_mutate(self):
        client=AutoRepairClient(self.ctx,fixtures.Sequence([]))
        bad=[('record_repair',{'hypothesis':'new','prerequisites':['fiat exists']}),
             ('record_repair',{'hypothesis':{'id':'bad'}}),
             ('record_repair',{'expected_observation':['bad']}),
             ('record_repair',{'hypothesis_id':'invented'}),
             ('record_repair',{'evidence_refs':[{}]}),
             ('record_investigation',{'relation':[]}),
             ('record_investigation',{'feedback_analysis':{'observations':[]}}),
             ('record_investigation',{'feedback_analysis':{'transition_checks':{'coverage_incomplete':[]}}}),
             ('update_hypothesis',{'expected_revision':True})]
        for name in ('record_repair','record_investigation','update_hypothesis'):
            bad.extend((name,value) for value in (None,[],1,'text'))
        for name,value in bad:
            with self.subTest(name=name,value=value):
                field='event_json' if name=='update_hypothesis' else 'record_json'
                try: result=client.dispatch(name,json.dumps({field:json.dumps(value)}))
                except Exception as exc: self.fail('unhandled input: '+repr(exc))
                self.assertEqual(result.get('error'),'invalid_record_arguments')
                self.assertIn('field',result)
        self.assertEqual(client.repair_records,[])
        with client.state.investigation.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM hypotheses').fetchone()[0],0)
        result=client.dispatch('record_repair',json.dumps({'record_json':'{"repair_id":"ok"}'}))
        self.assertEqual(result['disposition'],'advise')

    def test_model_can_correct_record_in_same_run(self):
        good={'hypothesis':'fiat path needs investigation',
              'prerequisites':[{'name':'fiat module','state':'unknown','claimed_exists':False}],
              'expected_observation':[{'observation_id':'configure','stage':'configure'}]}
        provider=fixtures.Sequence([
            fixtures.response(fixtures.call('record_repair',{'record_json':json.dumps({'prerequisites':['bad']})})),
            fixtures.response(fixtures.call('record_repair',{'record_json':json.dumps(good)})),
            fixtures.response(fixtures.call('finish',{'summary':'No candidate; offline input correction verified.'}))])
        client=AutoRepairClient(self.ctx,provider)
        result=client.run()
        self.assertEqual(len(client.repair_records),1)
        self.assertIn('invalid_record_arguments',json.dumps(provider.requests[1]))
        self.assertEqual(result['candidate_status'],'unchanged')
        self.assertEqual(result['model_status'],'completed')
