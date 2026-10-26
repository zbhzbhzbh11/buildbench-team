import hashlib
import json
import unittest

from .helpers import Fixture,write


class FinalMaterialTests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.addCleanup(self.f.close)

    def sample(self):
        source=write(self.f.root,'case.json',{'case_id':'case-a','integrity':{'source_input_aggregate_sha256':'1'*64}})
        inventory=write(self.f.root,'dependencies.json',{'schema':'buildbench.material-dependency-inventory.v1','schema_version':'1.0.0','case_id':'case-a','count':2,'present':2,'missing':0,'files':[{'sha256':'a'*64,'status':'verified_present','hash_verified':True},{'sha256':'b'*64,'status':'verified_present','hash_verified':True}]})
        catalog={'schema':'buildbench.material-case-catalog.v1','schema_version':'1.0.0','publication_state':'final',
                 'baseline':{'manifest':{'sha256':'e'*64},'case_ids':['case-a'],'case_count':1},
                 'cases':[{'schema':'buildbench.material-case.v1','schema_version':'1.0.0','case_id':'case-a','material_status':'official_exact_complete','material_variant':'offline-v1','status_scope':'offline only',
                           'source':{'all_source_bytes_verified':True,'public_case_metadata':source},
                           'dependency_lock':{'inventory':inventory,'physical_online_exact_lock':None},
                           'build_configuration':{'physical_exact_buildconfig':None},
                           'official_online_environment':{'all_required_physical_parts_present':False},
                           'runner_handoff':{'runner_integration':'not_assessed_by_material_task','execution_state':'not_run_this_task','build_result':None,'website_result':None,'automatic_execution_authorized_by_catalog':False},
                           'gaps':[{'code':'online_buildconfig_missing'}]}]}
        cref=write(self.f.root,'catalog.json',catalog)
        verification=write(self.f.root,'verification.json',{'schema':'buildbench.material-catalog-verification.v1','publication_state':'final','success':True,'case_records':1,'errors':[]})
        csvref=write(self.f.root,'materials.csv',b'case_id\ncase-a\n')
        handoff=write(self.f.root,'handoff.json',{'schema':'buildbench.material-handoff.v1','schema_version':'1.0.0','publication_state':'final','catalog':cref,'csv':csvref,'verification':verification})
        return handoff,catalog

    def test_final_sources_and_dependencies_do_not_imply_route_or_build(self):
        from tools.buildbench_results.final_materials import read_final_materials
        from tools.buildbench_results.snapshot import Snapshot
        handoff,_=self.sample()
        s=Snapshot(self.f.root/'store')
        rows=read_final_materials(handoff,'e'*64,{'case-a':'1'*64},s)
        row=rows['case-a']
        self.assertEqual('official_exact_complete',row['material_status'])
        self.assertEqual((2,2,0),(row['dependency_count'],row['dependencies_present'],row['dependencies_missing']))
        self.assertEqual('not_assessed',row['route_integration_status'])
        self.assertEqual('not_run',row['real_build_validation_status'])
        self.assertFalse(row['online_exact_materials_complete'])

    def test_working_or_wrong_catalog_sha_pending(self):
        from tools.buildbench_results.final_materials import read_final_materials
        from tools.buildbench_results.snapshot import Snapshot
        href,_=self.sample()
        for change in [{'publication_state':'working'},{'catalog':{'path':str(self.f.root/'catalog.json'),'sha256':'0'*64}}]:
            h=json.loads(__import__('pathlib').Path(href['path']).read_text(encoding='utf-8'))
            h.update(change)
            altered=write(self.f.root,'altered-handoff.json',h)
            s=Snapshot(self.f.root/'store')
            self.assertEqual({},read_final_materials(altered,'e'*64,{'case-a':'1'*64},s))
            self.assertTrue(s.issues)

    def test_runner_material_reference_checks_are_separate_from_real_execution(self):
        from tools.buildbench_results.runner_exports import read_runner_publication
        from tools.buildbench_results.snapshot import Snapshot
        href,cat=self.sample()
        check=write(self.f.root,'import.json',{'schema':'buildbench-material-import-check-v1','input_sha256':href['sha256'],'publication_state':'final','execution_started':False,'runner_execution_admitted':0,'real_environment_validated':0,'cases':[{'case_id':'case-a','status':'configuration_references_checked_execution_blocked','source_archive_checked':True,'runner_execution_admitted':False,'missing_dependencies':0,'reasons':['trusted_policy_missing']}]})
        publication=write(self.f.root,'publication.json',{'schema':'buildbench-runner-publication-v1','HEAD':'c'*40,'remote_HEAD':'c'*40,'new_real_Case_builds':0})
        handoff=write(self.f.root,'runner-handoff.json',{'schema':'buildbench-runner-handoff-v1','publication':publication['path'],'new_real_Cases_integrated':[],'catalog_execution_admitted':0})
        result=read_runner_publication({'handoff':handoff,'publication':publication,'material_check':check},href['sha256'],Snapshot(self.f.root/'store'))
        self.assertEqual(0,result['new_real_builds'])
        self.assertEqual('configuration_references_checked_execution_blocked',result['cases']['case-a']['configuration_status'])
        self.assertEqual('not_admitted',result['cases']['case-a']['route_integration_status'])


class RunnerExportTests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.addCleanup(self.f.close)

    def record(self,attempts):
        candidate={'tree_sha256':'3'*64,'net_modified':True,'policy_status':'clean','dsc':self.f.proof,'source_files':[self.f.proof]}
        row={'round':1,'agent':{'request':{'round':1,'case_id':'case-a','original_tree_sha256':'2'*64,'input_candidate_sha256':'2'*64},'receipt':self.f.proof},'candidate':candidate,'builds':attempts}
        return {'schema':'buildbench-runner-export-v1','run_id':'new-run','freeze_sha256':'f'*64,'fixed_case_ids':['case-a'],'semantics':'execution_facts_and_diagnostics_only','website_submission':'not_started',
                'cases':[{'schema':'buildbench-case-state-v1','case_id':'case-a','freeze_sha256':'f'*64,'configuration_status':'configuration_checked','state':'passed','rounds':[row]}]}

    def test_infrastructure_retest_does_not_add_agent_round_and_keeps_raw_attempts(self):
        from tools.buildbench_results.runner_exports import inspect_runner_export
        from tools.buildbench_results.snapshot import Snapshot
        builds=[{'attempt':1,'request':{'round':1,'attempt':1,'case_id':'case-a','input_candidate_sha256':'3'*64},'diagnosis':{'schema':'buildbench-build-diagnosis-v1','category':'runner_blocked','trusted_feedback':False,'evidence':[self.f.proof]}},
                {'attempt':2,'request':{'round':1,'attempt':2,'case_id':'case-a','input_candidate_sha256':'3'*64},'diagnosis':{'schema':'buildbench-build-diagnosis-v1','category':'passed','trusted_feedback':False,'evidence':[self.f.proof]}}]
        raw=self.record(builds)
        result=inspect_runner_export(raw,{'path':'source.json','sha256':'e'*64},Snapshot(self.f.root/'store'))
        self.assertEqual(1,result['cases'][0]['agent_rounds'])
        self.assertEqual(2,result['cases'][0]['build_attempt_count'])
        self.assertEqual(['runner_blocked','passed'],[b['diagnosis']['category'] for b in result['cases'][0]['rounds'][0]['builds']])

    def test_example_environment_replay_unknown_or_wrong_candidate_cannot_score(self):
        from tools.buildbench_results.runner_exports import inspect_runner_export
        from tools.buildbench_results.snapshot import Snapshot
        for kind in ['environment_acceptance','historical_candidate_replay','example_only']:
            raw=self.record([]);raw['purpose']=kind
            result=inspect_runner_export(raw,{'path':'source.json','sha256':'e'*64},Snapshot(self.f.root/'store'))
            self.assertFalse(result['agent_score_eligible'])
        raw=self.record([{'attempt':1,'request':{'round':2,'case_id':'case-a','input_candidate_sha256':'9'*64}}])
        result=inspect_runner_export(raw,{'path':'source.json','sha256':'e'*64},Snapshot(self.f.root/'store'))
        self.assertEqual('pending',result['cases'][0]['identity_status'])


class OfficialTerminalTests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.addCleanup(self.f.close)

    def test_embedded_result_is_exact_case_and_does_not_require_complete_log(self):
        from tools.buildbench_results.official_terminal import extract_validator_result
        raw='- term: 任务 ID\n- definition:\n  - code: DV-test\ncase-a 通过 [Build-Bench] Validator build-result.json: '+json.dumps({'case_id':'case-a','status':'succeeded','target_arch':'aarch64'})+' [Build-Bench] Validator build-events.jsonl: Earlier output omitted'
        result=extract_validator_result(raw,'case-a','DV-test')
        self.assertEqual('succeeded',result['status'])
        self.assertIsNone(extract_validator_result(raw,'case-b','DV-test'))
        self.assertIsNone(extract_validator_result(raw,'case-a','DV-other'))
        self.assertIsNone(extract_validator_result('task DV-test case-a passed succeeded','case-a','DV-test'))

    def test_published_dom_diagnostics_with_escaped_quotes_is_supported(self):
        from tools.buildbench_results.official_terminal import extract_validator_result
        value={'schema_version':'1.0','case_id':'case-a','status':'succeeded','target_arch':'aarch64',
               'execution':{'launched':True,'reached_real_build':True,'stage':'completed'}}
        prefix='- term: 任务 ID\n- definition:\n  - code: DV-test\n'
        raw=prefix+'case-a 通过 [Build-Bench] Validator build-diagnostics.json: '+json.dumps(value).replace('"','\\"')+' [Build-Bench] Validator build-events.jsonl: ...'
        self.assertEqual('succeeded',extract_validator_result(raw,'case-a','DV-test')['status'])
        value['execution']['stage']='preparing'
        self.assertIsNone(extract_validator_result(prefix+'case-a [Build-Bench] Validator build-diagnostics.json: '+json.dumps(value),'case-a','DV-test'))

    def test_explicit_official_binding_counts_even_when_local_evidence_is_pending(self):
        from tools.buildbench_results.scoring import summarize
        from tools.buildbench_results.snapshot import Snapshot
        r=self.f.round();r['checks']['recipe']['status']='unknown';r['candidate']['origin']='historical_agent'
        official=self.f.official()
        official['official_binding']={'schema':'buildbench.verified-official-binding.v1','experiment_identity_sha256':official['identity_sha256'],
             'agent_git_sha':'a'*40,'agent_zip_sha256':'b'*64,'case_id':'case-a','source_sha256':'1'*64,
             'selected_round':1,'candidate_sha256':'3'*64,'dsc_sha256':'4'*64,
             'purpose':'agent_repair_evaluation','evidence':[self.f.proof]}
        official['full_log_obtained']=False
        result=summarize(self.f.config,[r,official],Snapshot(self.f.root/'store'))
        self.assertEqual((0,1,1),tuple(result['counts'][k] for k in ['L','S','Q']))
        self.assertFalse(result['cases'][0]['official_latest']['full_log_obtained'])
        bad=self.f.clone(official);bad['official_binding']['agent_zip_sha256']='9'*64
        self.assertEqual(0,summarize(self.f.config,[r,bad],Snapshot(self.f.root/'store'))['counts']['S'])

    def test_terminal_adapter_checks_uploaded_bytes_agent_and_original_source(self):
        from tools.buildbench_results.official_terminal import adapt_official_terminal
        from tools.buildbench_results.snapshot import Snapshot
        from tools.buildbench_results.identity import digest
        import zipfile
        inventory={'original.txt':{'sha256':'a'*64}}
        tree={'repaired.txt':{'sha256':'b'*64}}
        legacy=lambda v:hashlib.sha256(json.dumps(v,sort_keys=True).encode()).hexdigest()
        self.f.config['cases'][0]['original_tree_sha256']=legacy(inventory)
        self.f.config['case_set_sha256']=digest(self.f.config['cases'])
        dsc=write(self.f.root,'candidate/a.dsc',b'dsc');tar=write(self.f.root,'candidate/a.tar',b'tar')
        binding={'case_id':'case-a','round':1,'package_sha256':'b'*64}
        req={'schema':'evident-vm-agent-request-v1','case_id':'case-a','round':1,'broker':{'binding':binding},'agent_package':{'sha256':'b'*64},'case':{'integrity':{'source_input_aggregate_sha256':'1'*64}}}
        reqref=write(self.f.root,'request.json',req)
        delivery={'status':'verified','dsc':dsc['path'],'dsc_sha256':dsc['sha256'],'roundtrip_inventory_sha256':legacy(tree),'source_origin':'agent_budget_delivery','source_files':[{'name':'a.tar','sha256':tar['sha256']}]}
        receipt={'schema':'evident-vm-agent-receipt-v1','case_id':'case-a','round':1,'binding':binding,'request_sha256':digest(req),'delivery':delivery,'original_inventory':inventory,'roundtrip_inventory':tree}
        aref=write(self.f.root,'agent.json',receipt)
        book={'schema':'evident-local-rounds-v1','package_sha256':'b'*64,'cases':{'case-a':[{'case_id':'case-a','round':1,'original_hash':legacy(inventory),'delivery':delivery,'vm_request':reqref,'vm_agent_evidence':aref}]}}
        bref=write(self.f.root,'book.json',book)
        sel={'schema':'evident-local-final-selection-v1','package_sha256':'b'*64,'local_state_sha256':legacy(book),'candidates':{'case-a':{'round':1,'candidate_hash':legacy(tree),'dsc_sha256':dsc['sha256'],'delivery':delivery}}}
        sref=write(self.f.root,'selection.json',sel)
        archive=self.f.root/'bundle.zip'
        with zipfile.ZipFile(archive,'w') as z:
            z.writestr('manifest.json',json.dumps({'cases':[{'case_id':'case-a','worktree':'case-a'}]}));z.writestr('case-a/input/a.dsc',b'dsc');z.writestr('case-a/input/a.tar',b'tar')
        zref={'path':str(archive),'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}
        intent={'schema':'evident-local-final-upload-intent-v1',**zref,'upload_id':'u1','selection_sha256':sref['sha256'],'case_ids':['case-a'],'dsc_sha256':{'case-a':dsc['sha256']}}
        iref=write(self.f.root,'intent.json',intent)
        url='https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-test'
        queued={'schema':'evident-final-official-reconciliation-observation-v1','status':'queued','case_ids':['case-a'],'task_id':'DV-test','source_url':url,'upload_id':'u1','bundle_sha256':zref['sha256'],'evidence':[self.f.proof]}
        qref=write(self.f.root,'queued.json',queued)
        prefix='- term: 任务 ID\n- definition:\n  - code: DV-test\n'
        dom=write(self.f.root,'terminal.dom.txt',(prefix+'case-a 通过 [Build-Bench] Validator build-result.json: '+json.dumps({'case_id':'case-a','status':'succeeded','target_arch':'aarch64'})).encode())
        raw={'schema':'evident-final-official-terminal-observation-v1','case_id':'case-a','selected_round':1,'status':'success','official_status_text':'通过','observed_at_utc':'2026-10-25T14:00:00Z','task_id':'DV-test','source_url':url,'upload_id':'u1','bundle_sha256':zref['sha256'],'dsc_sha256':dsc['sha256'],'full_log_obtained':False,'evidence':[dom]}
        source={**write(self.f.root,'terminal.json',raw),'selection':sref,'local_rounds':bref,'upload_intent':iref,'reconciliation':qref,'freeze':self.f.proof}
        good=adapt_official_terminal(self.f.config,raw,source,Snapshot(self.f.root/'store-good'))
        self.assertEqual(1,len(good));self.assertFalse(good[0]['full_log_obtained'])
        failed_dom=write(self.f.root,'failed.dom.txt',(prefix+'case-a [Build-Bench] Validator build-result.json: '+json.dumps({'case_id':'case-a','status':'failed','target_arch':'aarch64'})).encode())
        conflict_raw={**raw,'evidence':[dom,failed_dom]}
        conflict_source={**source,**write(self.f.root,'conflicting-terminal.json',conflict_raw)}
        self.assertFalse(adapt_official_terminal(self.f.config,conflict_raw,conflict_source,Snapshot(self.f.root/'store-conflict')))
        # Same case/ZIP labels cannot hide a receipt made from another original tree.
        changed={**receipt,'original_inventory':{'wrong.txt':{'sha256':'c'*64}}}
        bad_aref=write(self.f.root,'wrong-agent.json',changed)
        book['cases']['case-a'][0]['vm_agent_evidence']=bad_aref
        bad_book=write(self.f.root,'bad-book.json',book)
        sel['local_state_sha256']=legacy(book)
        bad_sel=write(self.f.root,'bad-selection.json',sel)
        bad_intent=write(self.f.root,'bad-intent.json',{**intent,'selection_sha256':bad_sel['sha256']})
        bad={**source,'local_rounds':bad_book,'selection':bad_sel,'upload_intent':bad_intent}
        self.assertFalse(adapt_official_terminal(self.f.config,raw,bad,Snapshot(self.f.root/'store-bad')))


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.addCleanup(self.f.close)

    def test_mixed_status_maps_render_identically_after_json_roundtrip(self):
        from tools.buildbench_results.tests.test_cli_adapters import CoverageTests
        from tools.buildbench_results.overview import generate_overview,_write_view
        from tools.buildbench_results.reporting import json_bytes
        fixture=CoverageTests();fixture.f=self.f
        cfg=write(self.f.root,'sources.json',{'schema_version':'buildbench.overview-config.v1','statistics_cutoff':'2026-10-26T00:00:00Z',
            'coverage':fixture.catalog(),'experiments':[],'runner_exports':[]})
        result=generate_overview(cfg['path'],self.f.root/'store',self.f.root/'initial')
        value=json.loads((__import__('pathlib').Path(result['output'])/'overview.json').read_bytes())
        for key in ['material_counts','configuration_counts','route_integration_counts','real_build_validation_counts']:
            value['coverage'][key]={'z-state':18,'a-state':182}
        a=_write_view(value,self.f.root/'live')
        b=_write_view(json.loads(json_bytes(value)),self.f.root/'replayed')
        for f in a.rglob('*'):
            if f.is_file():self.assertEqual(f.read_bytes(),(b/f.relative_to(a)).read_bytes(),str(f))

    def test_one_command_is_repeatable_and_keeps_200_coverage_separate(self):
        from tools.buildbench_results.tests.test_cli_adapters import CoverageTests
        from tools.buildbench_results.overview import generate_overview,render_overview
        fixture=CoverageTests();fixture.f=self.f
        coverage=fixture.catalog()
        cfg=write(self.f.root,'sources.json',{'schema_version':'buildbench.overview-config.v1','statistics_cutoff':'2026-10-26T00:00:00Z',
             'coverage':coverage,'experiments':[],'runner_exports':[],
             'pending_deliveries':[{'kind':'small_batch','status':'待导入','reason':'not published'}]})
        first=generate_overview(cfg['path'],self.f.root/'store',self.f.root/'out')
        second=generate_overview(cfg['path'],self.f.root/'store',self.f.root/'out')
        self.assertEqual(first,second)
        target=__import__('pathlib').Path(first['output'])
        report=(target/'总览.md').read_bytes()
        __import__('pathlib').Path(cfg['path']).unlink()
        offline=render_overview(self.f.root/'store',first['snapshot'],self.f.root/'offline')
        self.assertEqual(report,(offline/'总览.md').read_bytes())
        self.assertIn('未形成统一200例实验',report.decode())
        import csv
        with (target/'coverage/coverage.csv').open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(200,len(rows))
        self.assertTrue((target/'pending-imports.json').exists())
