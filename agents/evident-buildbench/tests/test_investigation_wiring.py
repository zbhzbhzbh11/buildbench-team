import json,unittest
from unittest.mock import patch
import test_managed_v2 as fixtures
from src.controller import AutoRepairClient

class Wiring(fixtures.ManagedV2):
    def test_stagnant_reads_trigger_bounded_action_guidance(self):
        reads=[('read_log',{'start':1,'end':1})]*7
        c=AutoRepairClient(self.ctx,self.model({1:[*reads,self.finish,self.finish,self.finish]}),feedback_backend=self.backend([]),time_budget=self.budget)
        c.run()
        self.assertTrue(any(e.get('reason')=='investigation_checkpoint' for e in c.events))
        self.assertLessEqual(c.state.investigation.summary()['corrections']['total'],2)
    def test_existing_log_is_indexed_and_read_without_generation(self):
        c=AutoRepairClient(self.ctx,self.model({}),feedback_backend=self.backend([]),time_budget=self.budget)
        r=c.dispatch('read_log','{"start":1,"end":1}')
        self.assertIn('evidence_id',r)
        with patch.object(c.backend,'request',side_effect=AssertionError('must not generate')):
            self.assertIn('text',c.dispatch('read_diagnostics',json.dumps(dict(evidence_id=r['evidence_id'],start=1,count=1))))

for name in fixtures.ManagedV2.__dict__:
    if name.startswith('test_'):setattr(Wiring,name,None)
