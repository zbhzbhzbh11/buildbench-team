import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('src.investigation'), 'U3 investigation capability missing')
        from src.investigation import Investigation
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.i = Investigation(self.root, 'demo', 'source')

    def evidence(self, text='call B()'):
        p = self.root/'source.c'
        p.write_text(text)
        return self.i.index_file(p, 'source', 'source')

    def test_I04_I06_event_replay_precedes_revision(self):
        ref = self.evidence()
        h = self.i.create_hypothesis('reason', [ref])
        event = dict(event_id='e1', hypothesis_id=h, expected_revision=0,
                     state='supported', reason='observed', evidence_refs=[ref], source='v1')
        first = self.i.update_hypothesis(event)
        second = dict(event, event_id='e2', expected_revision=1, state='rejected')
        self.assertEqual(self.i.update_hypothesis(second)['applied_revision'], 2)
        self.assertEqual(self.i.update_hypothesis(event), first)
        stale = dict(event, event_id='e3')
        self.assertEqual(self.i.update_hypothesis(stale)['reason'], 'revision_conflict')
        self.assertEqual(self.i.hypothesis(h)['revision'], 2)

    def test_I05_content_conflict_and_restart(self):
        ref = self.evidence()
        h = self.i.create_hypothesis('reason', [ref])
        e = dict(event_id='e1', hypothesis_id=h, expected_revision=0, state='supported',
                 reason='test', evidence_refs=[ref], source='v1')
        r = self.i.update_hypothesis(e)
        from src.investigation import Investigation
        other = Investigation(self.root, 'demo', 'source')
        self.assertEqual(other.update_hypothesis(dict(e, transport_timestamp=9)), r)
        self.assertEqual(other.update_hypothesis(dict(e, reason='different'))['reason'], 'event_id_conflict')

    def test_D05_D21_D25_progress_dedup_and_shared_limits(self):
        a = self.evidence()
        bfile = self.root/'callee.c'; bfile.write_text('B() {}')
        b = self.i.index_file(bfile, 'source', 'source')
        for n in range(6): self.i.read_action()
        self.assertTrue(self.i.checkpoint())
        record = dict(issue_id=self.i.issue_id, question='which call', facts=[],
                      relation={'from':a, 'to':b, 'type':'call', 'from_location':1, 'to_location':1},
                      missing_evidence=[], next_action={'tool':'read'})
        self.assertTrue(self.i.record_progress(record)['progress'])
        self.assertFalse(self.i.record_progress(record)['progress'])
        self.assertTrue(self.i.correct(1, finish=True))
        self.assertFalse(self.i.correct(1, finish=True))
        self.assertTrue(self.i.correct(2))
        self.assertFalse(self.i.correct(3))

    def test_D02_D07_pages_identity_and_line_bounds(self):
        ref = self.evidence('a\nb\n')
        self.assertEqual(self.i.read(ref, 2, 1)['text'], 'b\n')
        with self.assertRaises(ValueError): self.i.read(ref, 9, 1)
        (self.root/'source.c').write_text('changed')
        self.assertEqual(self.i.read(ref, 1, 1)['text'], 'a\n')

    def test_D09_finish_capability_gap_is_allowed(self):
        self.assertTrue(self.i.assess_finish({'stop_reason':'capability_unavailable'}, [], 300, 1)['allow'])

    def test_D08_empty_investigation_still_has_ordinary_reads(self):
        self.assertFalse(self.i.assess_finish({},[],300,1)['allow'])
        self.assertTrue(self.i.assess_finish({},[],300,1)['allow'])

    def test_I07_competing_revision_has_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        ref=self.evidence();h=self.i.create_hypothesis('cause',[ref])
        events=[dict(event_id='e'+str(n),hypothesis_id=h,expected_revision=0,state='supported',
                     reason='observed',evidence_refs=[ref],source='v') for n in range(2)]
        with ThreadPoolExecutor(2) as pool: results=list(pool.map(self.i.update_hypothesis,events))
        self.assertEqual(sum(r.get('status')=='applied' for r in results),1)
        self.assertEqual(self.i.hypothesis(h)['revision'],1)

    def test_D21_D26_unrelated_lines_cannot_claim_progress(self):
        a=self.evidence('unrelated text')
        path=self.root/'other';path.write_text('B() {}')
        b=self.i.index_file(path,'source','source')
        record=dict(issue_id=self.i.issue_id,relation=dict(type='call',**{'from':a,'to':b,'from_location':1,'to_location':1}))
        self.assertFalse(self.i.record_progress(record)['progress'])

    def test_I07_failure_between_state_and_event_rolls_back_both(self):
        import sqlite3
        ref=self.evidence();h=self.i.create_hypothesis('cause',[ref])
        event=dict(event_id='event',hypothesis_id=h,expected_revision=0,state='supported',
                   reason='evidence',evidence_refs=[ref],source='validation')
        with self.i.connect() as db:
            db.execute("CREATE TRIGGER fault BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'injected'):self.i.update_hypothesis(event)
        self.assertEqual(self.i.hypothesis(h)['revision'],0)
        with self.i.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM revisions').fetchone()[0],0)
            db.execute('DROP TRIGGER fault')
        self.assertEqual(self.i.update_hypothesis(event)['applied_revision'],1)


if __name__ == '__main__': unittest.main()
