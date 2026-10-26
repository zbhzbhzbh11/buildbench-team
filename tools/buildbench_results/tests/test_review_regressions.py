"""Reproductions from the independent read-only code review."""
import json
import pathlib
import unittest

from .helpers import Fixture, write


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.f=Fixture()
        self.addCleanup(self.f.close)

    def score(self,events):
        from tools.buildbench_results.snapshot import Snapshot
        from tools.buildbench_results.scoring import summarize
        return summarize(self.f.config,events,Snapshot(self.f.root/'store'))

    def run_config(self):
        from tools.buildbench_results.pipeline import import_experiment,render_snapshot
        cfg=write(self.f.root,'config.json',self.f.config)
        sid=import_experiment(cfg['path'],self.f.root/'store')
        out=render_snapshot(self.f.root/'store',sid,self.f.root/'reports')
        return json.loads((out/'summary.json').read_text(encoding='utf-8'))

    def test_imported_round_with_full_checks_cannot_become_current_agent(self):
        from tools.buildbench_results.adapters import adapt_local_rounds
        from tools.buildbench_results.scoring import summarize
        from tools.buildbench_results.snapshot import Snapshot
        dsc=write(self.f.root,'candidate/a.dsc',b'candidate source')
        attach=write(self.f.root,'candidate/a.tar',b'candidate attachment')
        v={'schema':'evident-local-feedback-v1','case_id':'case-a','round':1,'dsc_sha256':dsc['sha256'],'candidate_hash':'3'*64,'scoring_checks':self.f.round()['checks']}
        row={'case_id':'case-a','round':1,'status':'succeeded','original_hash':'2'*64,'imported_agent_from':'different-experiment',
             'delivery':{'status':'verified','dsc':dsc['path'],'dsc_sha256':dsc['sha256'],'roundtrip_inventory_sha256':'3'*64,'source_origin':'agent_budget_delivery','source_files':[{'name':'a.tar','sha256':attach['sha256']}]},
             'replay':{'verified':True,'diff':self.f.proof['path'],'diff_sha256':self.f.proof['sha256'],'net_modified':True},'validation':v}
        raw={'schema':'evident-local-rounds-v1','package_sha256':'b'*64,'cases':{'case-a':[row]}}
        source=write(self.f.root,'legacy.json',raw)
        snapshot=Snapshot(self.f.root/'store')
        events=adapt_local_rounds(self.f.config,raw,source,snapshot)
        self.assertEqual('historical_agent',events[0]['candidate']['origin'])
        self.assertEqual(0,summarize(self.f.config,events,snapshot)['counts']['L'])

    def test_real_inputs_need_a_strict_false_simulation_marker(self):
        self.f.config['simulation']=False
        for marker in ['missing','true',1,None]:
            raw={'schema_version':'buildbench.events.v1','events':[self.f.round()]}
            if marker!='missing':raw['simulation']=marker
            inp=write(self.f.root,'events.json',raw)
            self.f.config['inputs']=[{**inp,'format':'buildbench.events.v1'}]
            result=self.run_config()
            self.assertEqual((0,1),(result['counts']['L'],result['counts']['Q']),marker)

    def test_unknown_first_round_cannot_select_last_failure_for_official_score(self):
        r1=self.f.round()
        r1['checks']['recipe']['status']='unknown'
        r2=self.f.round(2,status='failed',previous_candidate_sha256='3'*64)
        o=self.f.official(candidate='4'*64,dsc_sha256='5'*64)
        result=self.score([r1,r2,o,self.f.ended()])
        self.assertEqual((0,0,1),tuple(result['counts'][k] for k in ['L','S','Q']))

    def test_unmodified_first_pass_is_selected_before_modified_second_pass(self):
        r1=self.f.round()
        r1['candidate']['net_modified']=False
        r2=self.f.round(2,previous_candidate_sha256='3'*64)
        result=self.score([r1,r2,self.f.ended()])
        self.assertEqual(1,result['cases'][0]['selected_round'])
        self.assertEqual(0,result['counts']['L'])
        self.assertEqual(1,result['counts']['unmodified_passed'])

    def test_invalid_corrections_do_not_preserve_old_success(self):
        for field,value in [('schema_version','future-receipt-v99'),('raw_status',[]),('source_url',''),('_source',{'path':str(self.f.root/'gone.json'),'sha256':'e'*64})]:
            o=self.f.official('failed','r2',revision=2,supersedes='r1')
            o[field]=value
            result=self.score([self.f.round(),self.f.official(),o])
            self.assertEqual(0,result['counts']['S'],field)
            self.assertEqual('unknown',result['cases'][0]['official_status'],field)

    def test_half_written_new_official_input_does_not_preserve_old_success(self):
        prior=write(self.f.root,'prior.json',{'schema_version':'buildbench.events.v1','simulation':True,'events':[self.f.round(),self.f.official()]})
        current=write(self.f.root,'correction.json',b'{"schema_version":"buildbench.events.v1","events":[')
        self.f.config['inputs']=[{**prior,'format':'buildbench.events.v1'},{**current,'format':'buildbench.events.v1','kinds':['official'],'case_ids':['case-a']}]
        result=self.run_config()
        self.assertEqual((1,0,0),tuple(result['counts'][k] for k in ['L','S','Q']))
        self.assertEqual('unknown',result['cases'][0]['official_status'])

    def test_unknown_input_scope_conservatively_pending_both_sides(self):
        prior=write(self.f.root,'prior.json',{'schema_version':'buildbench.events.v1','simulation':True,'events':[self.f.round(),self.f.official()]})
        current=write(self.f.root,'unknown.json',{'schema':'future-v99'})
        self.f.config['inputs']=[{**prior,'format':'buildbench.events.v1'},{**current,'format':'future-v99'}]
        result=self.run_config()
        self.assertEqual((0,0,1),tuple(result['counts'][k] for k in ['L','S','Q']))

    def test_store_pointer_cannot_overwrite_referenced_proof(self):
        from tools.buildbench_results.pipeline import import_experiment
        proof=write(self.f.root,'store/latest/synthetic-small.txt',b'original proof, never overwrite')
        self.f.proof=proof
        events=write(self.f.root,'events.json',{'schema_version':'buildbench.events.v1','simulation':True,'events':[self.f.round()]})
        self.f.config['inputs']=[{**events,'format':'buildbench.events.v1'}]
        cfg=write(self.f.root,'config.json',self.f.config)
        with self.assertRaisesRegex(ValueError,'input_overlaps_store'):
            import_experiment(cfg['path'],self.f.root/'store')
        self.assertEqual(b'original proof, never overwrite',pathlib.Path(proof['path']).read_bytes())
