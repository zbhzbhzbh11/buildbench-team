import json
import pathlib
import unittest

from .helpers import Fixture,write


class SharedHandoffTests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.addCleanup(self.f.close)

    def entry(self,state='final',role='materials'):
        artifact=write(self.f.root,'published/material-handoff.json',{'schema':'buildbench.material-handoff.v1','schema_version':'1.0.0','publication_state':'final'})
        value={'schema':'buildbench.shared-handoff.v1','task':role,'status':state,'version':'1.0.0',
               'updated_at_utc':'2026-10-26T00:00:00Z','code_commit':None,'artifacts':[artifact],
               'completed_scope':['fixture'],'remaining':[]}
        return write(self.f.root,'common/'+role+'.json',value),value

    def test_only_final_and_hash_verified_artifacts_can_be_adopted(self):
        from tools.buildbench_results.handoffs import read_final_entry,find_artifact
        from tools.buildbench_results.snapshot import Snapshot
        ref,_=self.entry()
        snapshot=Snapshot(self.f.root/'store')
        result=read_final_entry(ref,'materials',snapshot)
        self.assertEqual('final',result['status'])
        self.assertEqual('1.0.0',result['version'])
        self.assertTrue(find_artifact(result,'buildbench.material-handoff.v1',snapshot))
        for state in ['working','blocked']:
            r,_=self.entry(state)
            result=read_final_entry(r,'materials',Snapshot(self.f.root/('store-'+state)))
            self.assertEqual(state,result['status'])
            self.assertIsNone(find_artifact(result,'buildbench.material-handoff.v1',Snapshot(self.f.root/('store-'+state))))

    def test_missing_half_written_or_changed_artifact_stays_pending(self):
        from tools.buildbench_results.handoffs import read_final_entry
        from tools.buildbench_results.snapshot import Snapshot
        ref,value=self.entry()
        pathlib.Path(value['artifacts'][0]['path']).write_bytes(b'changed')
        self.assertEqual('pending',read_final_entry(ref,'materials',Snapshot(self.f.root/'store'))['status'])
        half=write(self.f.root,'common/half.json',b'{')
        self.assertEqual('pending',read_final_entry(half,'materials',Snapshot(self.f.root/'store-half'))['status'])

    def test_scoring_publisher_is_atomic_versioned_and_cannot_write_other_entries(self):
        from tools.buildbench_results.handoffs import publish_scoring_entry
        other=write(self.f.root,'common/materials.json',b'keep material owner bytes')
        artifact=write(self.f.root,'scoring/view.json',{'statistics':'immutable'})
        entry={'schema':'buildbench.shared-handoff.v1','task':'scoring','status':'final','version':'1.1.0-r1',
               'updated_at_utc':'2026-10-26T00:00:00Z','code_commit':'a'*40,'artifacts':[artifact],
               'completed_scope':['stats only'],'remaining':[]}
        with self.assertRaisesRegex(ValueError,'scoring_entry_only'):
            publish_scoring_entry(other['path'],entry,self.f.root/'publications')
        target=self.f.root/'common/scoring.json'
        publish_scoring_entry(target,entry,self.f.root/'publications')
        first=target.read_bytes()
        publish_scoring_entry(target,entry,self.f.root/'publications')
        self.assertEqual(first,target.read_bytes())
        self.assertEqual(b'keep material owner bytes',pathlib.Path(other['path']).read_bytes())
        self.assertEqual('final',json.loads(first)['status'])
        self.assertTrue(list((self.f.root/'publications').glob('*.json')))

    def test_gate_removes_direct_fallback_until_shared_final_is_available(self):
        from tools.buildbench_results.handoffs import adopt_shared_inputs
        from tools.buildbench_results.snapshot import Snapshot
        r,_=self.entry('working')
        cfg={'coverage':{'material_handoff':{'path':'direct-final.json','sha256':'a'*64},'runner_publication':{}},
             'shared_handoffs':{'materials':r,'runner':{'path':str(self.f.root/'common/runner.json')}}}
        result,adopted,pending=adopt_shared_inputs(cfg,Snapshot(self.f.root/'store'))
        self.assertNotIn('material_handoff',result['coverage'])
        self.assertNotIn('runner_publication',result['coverage'])
        self.assertEqual('working',adopted['materials']['status'])
        self.assertTrue(pending)

    def test_working_entry_can_only_retain_explicitly_published_final_release(self):
        from tools.buildbench_results.handoffs import read_final_entry
        from tools.buildbench_results.snapshot import Snapshot
        ref,value=self.entry('working')
        final=value['artifacts'][0]
        value['preferred_scoring_material_release']={'release_id':'coverage-v1','artifact':final}
        value['published_final_versions']=[{'release_id':'coverage-v1','status':'final','artifact':final}]
        # A new working artifact must never be read merely because it is present.
        value['artifacts']=[{'path':str(self.f.root/'not-published.json'),'sha256':'f'*64}]
        ref=write(self.f.root,'common/materials.json',value)
        s=Snapshot(self.f.root/'store')
        result=read_final_entry(ref,'materials',s,allow_published_release=True)
        self.assertEqual(('final','working','coverage-v1'),(result['status'],result['entry_status'],result['version']))
        self.assertNotIn(value['artifacts'][0]['path'],s.files)
        self.assertEqual([final],result['artifacts'])

    def test_unknown_entry_types_remain_pending(self):
        from tools.buildbench_results.handoffs import read_final_entry
        from tools.buildbench_results.snapshot import Snapshot
        ref,value=self.entry()
        for key in ['schema','status']:
            d={**value,key:[]};ref=write(self.f.root,'common/materials.json',d)
            self.assertEqual('pending',read_final_entry(ref,'materials',Snapshot(self.f.root/('store-'+key)))['status'])

    def test_publication_after_statistics_cutoff_stays_pending(self):
        from tools.buildbench_results.handoffs import adopt_shared_inputs
        from tools.buildbench_results.snapshot import Snapshot
        ref,value=self.entry();value['updated_at_utc']='2026-10-27T00:00:00Z'
        ref=write(self.f.root,'common/materials.json',value)
        cfg={'statistics_cutoff':'2026-10-26T00:00:00Z','coverage':{},'shared_handoffs':{'materials':ref}}
        result,adopted,pending=adopt_shared_inputs(cfg,Snapshot(self.f.root/'store'))
        self.assertNotIn('material_handoff',result['coverage'])
        self.assertEqual('pending',adopted['materials']['status']);self.assertTrue(pending)

    def test_incremental_final_export_is_imported_once_without_changing_experiment_scores(self):
        from tools.buildbench_results.overview import generate_overview
        from .test_cli_adapters import CoverageTests
        from .test_final_inputs import RunnerExportTests
        fixture=CoverageTests();fixture.f=self.f;coverage=fixture.catalog()
        material,_=self.entry('working');runner,_=self.entry('working','runner')
        cfg=write(self.f.root,'sources.json',{'schema_version':'buildbench.overview-config.v1','statistics_cutoff':'2026-10-26T00:00:00Z',
            'coverage':coverage,'shared_handoffs':{'materials':{'path':material['path']},'runner':{'path':runner['path']}},'experiments':[],'runner_exports':[]})
        first=generate_overview(cfg['path'],self.f.root/'store',self.f.root/'out')
        original=(pathlib.Path(first['output'])/'overview.json').read_bytes()
        v=json.loads(original)
        self.assertEqual({'pending_final_runner_evidence':200},v['coverage']['real_build_validation_counts'])
        exporter=RunnerExportTests();exporter.f=self.f
        export=write(self.f.root,'published/real-shaped-export.json',exporter.record([]))
        entry={'schema':'buildbench.shared-handoff.v1','task':'runner','status':'final','version':'runner-final-v1','updated_at_utc':'2026-10-26T00:00:00Z','artifacts':[export]}
        write(self.f.root,'common/runner.json',entry)
        second=generate_overview(cfg['path'],self.f.root/'store',self.f.root/'out')
        third=generate_overview(cfg['path'],self.f.root/'store',self.f.root/'out')
        self.assertNotEqual(first['snapshot'],second['snapshot']);self.assertEqual(second,third)
        value=json.loads((pathlib.Path(second['output'])/'overview.json').read_bytes())
        self.assertEqual(1,len(value['runner_exports']));self.assertEqual([],value['experiments'])
        self.assertFalse(value['runner_exports'][0]['agent_score_eligible'])
        self.assertEqual(original,(pathlib.Path(first['output'])/'overview.json').read_bytes())

    def test_published_command_freezes_entry_bytes_and_refreshes_only_on_changed_inputs(self):
        from tools.buildbench_results.overview import generate_published_overview
        from .test_cli_adapters import CoverageTests
        fixture=CoverageTests();fixture.f=self.f
        material,_=self.entry('working');runner,value=self.entry('working','runner')
        config=write(self.f.root,'sources.json',{'schema_version':'buildbench.overview-config.v1','statistics_cutoff':'2026-10-26T00:00:00Z',
            'coverage':fixture.catalog(),'shared_handoffs':{'materials':{'path':material['path']},'runner':{'path':runner['path']}},'experiments':[],'runner_exports':[]})
        a=generate_published_overview(config['path'],self.f.root/'store',self.f.root/'out')
        self.assertEqual(a,generate_published_overview(config['path'],self.f.root/'store',self.f.root/'out'))
        saved=json.loads((pathlib.Path(a['output'])/'adopted-inputs.json').read_bytes())
        pinned=pathlib.Path(saved['runner']['entry']['path']);old=pinned.read_bytes()
        self.assertNotEqual(pathlib.Path(runner['path']),pinned)
        self.assertEqual(runner['path'],saved['runner']['origin']['path'])
        value['version']='runner-working-v2';value['updated_at_utc']='2026-10-26T02:00:00Z'
        write(self.f.root,'common/runner.json',value)
        b=generate_published_overview(config['path'],self.f.root/'store',self.f.root/'out')
        self.assertNotEqual(a['snapshot'],b['snapshot'])
        self.assertEqual('2026-10-26T02:00:00Z',b['statistics_cutoff'])
        self.assertEqual(old,pinned.read_bytes())
        self.assertEqual(b,generate_published_overview(config['path'],self.f.root/'store',self.f.root/'out'))

    def test_published_v2_material_release_keeps_layers_separate(self):
        from tools.buildbench_results.handoffs import read_final_entry
        from tools.buildbench_results.final_materials import read_published_materials
        from tools.buildbench_results.snapshot import Snapshot
        from .test_final_inputs import FinalMaterialTests
        fixture=FinalMaterialTests();fixture.f=self.f
        _,v1=fixture.sample();old=v1['cases'][0]
        cfg=write(self.f.root,'exact-buildconfig',b'configuration')
        lock=write(self.f.root,'exact-lock.json',{'lock':'source'})
        row={**old,'schema':'buildbench.runner-material-case.v2','schema_version':'2.0.0','official_200_member':True,
             'material_status_scope':'online/offline explicit','selected_material_variant':'offline-v1',
             'online_configuration':{'manifest':{'status':'missing','file':None},
                                     'buildconfig':{'file':cfg,'official_expected_sha256':cfg['sha256']},
                                     'dependency_lock':{'file':lock,'official_expected_sha256':lock['sha256']}},
             'material_variants':[{'variant_id':'offline-v1','material_complete':True}],
             'measurements':{'materials_complete':True,'online_materials_complete':False,'route_verified_this_round':False,'repair_success_this_round':False,'build_result_this_round':None}}
        catalog={**v1,'schema':'buildbench.material-case-catalog.v2','schema_version':'2.0.0','case_count':1,'release_id':'coverage-v1','cases':[row]}
        cref=write(self.f.root,'published/v2-catalog.json',catalog)
        verification=write(self.f.root,'published/v2-verification.json',{'schema':'buildbench.material-expansion-static-verification.v1','publication_stage':'final','passed':True,'case_count':1,'catalog_sha256':cref['sha256']})
        csvref=write(self.f.root,'published/v2.csv',b'case_id,material_status\ncase-a,official_exact_complete\n')
        entry={'schema':'buildbench.coverage-expansion.materials-entry.v1','task':'materials','status':'final','version':'materials-v2','updated_at':'2026-10-26T00:00:00Z',
               'artifacts':{'full_200_catalog':cref,'verification':verification,'csv':csvref},'completed_scope':['v2'],'remaining':[]}
        eref=write(self.f.root,'common/materials.json',entry)
        s=Snapshot(self.f.root/'store');normalized=read_final_entry(eref,'materials',s)
        rows=read_published_materials(normalized,'e'*64,{'case-a':'1'*64},s)
        self.assertEqual('official_exact_complete',rows['case-a']['material_status'])
        self.assertTrue(rows['case-a']['online_buildconfig_present'])
        self.assertTrue(rows['case-a']['online_dependency_lock_present'])
        self.assertFalse(rows['case-a']['online_exact_materials_complete'])
        self.assertEqual('not_assessed',rows['case-a']['route_integration_status'])
        self.assertEqual('not_run',rows['case-a']['real_build_validation_status'])
        # A configuration-only successor inherits explicitly unchanged source
        # and dependency evidence; ref display metadata is not file identity.
        followup=write(self.f.root,'published/configuration-verification.json',{
            'schema':'buildbench.configuration-only-catalog-verification.v1','publication_state':'final','passed':True,
            'catalog_sha256':cref['sha256'],'case_count':1,'CSV_rows':1,
            'prior_case_ID_package_platform_and_dependency_evidence_unchanged':True})
        entry['artifacts']['verification']=followup
        entry['preferred_scoring_material_release']={'release_id':'coverage-v2','artifact':cref}
        entry['published_final_versions']=[{'release_id':'coverage-v2','status':'final','artifact':{**cref,'format_schema':'buildbench.material-case-catalog.v2'},'verification':followup,'csv':csvref}]
        eref=write(self.f.root,'common/materials.json',entry)
        s2=Snapshot(self.f.root/'store-v2');normalized=read_final_entry(eref,'materials',s2,allow_published_release=True)
        self.assertEqual('coverage-v2',normalized['version'])
        rows=read_published_materials(normalized,'e'*64,{'case-a':'1'*64},s2)
        self.assertEqual('official_exact_complete',rows['case-a']['material_status'])
