"""Adversarial examples reproduced by the one independent final-input review."""
import json
import os
import pathlib
import unittest

from .helpers import Fixture,write


class FinalInputReviewTests(unittest.TestCase):
    def setUp(self):
        self.f=Fixture();self.addCleanup(self.f.close)

    def binding(self,event):
        return {'schema':'buildbench.verified-official-binding.v1','experiment_identity_sha256':event['identity_sha256'],
                'agent_git_sha':'a'*40,'agent_zip_sha256':'b'*64,'case_id':'case-a','source_sha256':'1'*64,
                'selected_round':1,'candidate_sha256':'3'*64,'dsc_sha256':'4'*64,'purpose':'agent_repair_evaluation','evidence':[self.f.proof]}

    def score(self,events):
        from tools.buildbench_results.scoring import summarize
        from tools.buildbench_results.snapshot import Snapshot
        return summarize(self.f.config,events,Snapshot(self.f.root/'store'))

    def test_rejected_old_observation_cannot_supply_independent_binding(self):
        r=self.f.round();r['candidate']['origin']='historical_agent'
        earlier=self.f.official('succeeded','untrusted',schema_version='future-v99',observed_at='2026-10-24T00:00:00Z')
        earlier['official_binding']=self.binding(earlier)
        report=self.score([r,self.f.official(),earlier])
        self.assertEqual(0,report['counts']['S'])

    def test_bad_binding_correction_must_not_fall_back_to_ordinary_receipt(self):
        correction=self.f.official('succeeded','r2',revision=2,supersedes='r1',observed_at='2026-10-25T13:00:00Z')
        correction['official_binding']={**self.binding(correction),'agent_zip_sha256':'9'*64}
        report=self.score([self.f.round(),self.f.official(),correction])
        self.assertEqual(0,report['counts']['S'])
        self.assertEqual('unknown',report['cases'][0]['official_status'])

    def test_task_prefix_and_unrelated_task_link_are_not_page_identity(self):
        from tools.buildbench_results.official_terminal import extract_validator_result
        body=' [Build-Bench] Validator build-result.json: '+json.dumps({'case_id':'case-a','status':'succeeded','target_arch':'aarch64'})
        for page in ['- term: 任务 ID\n- definition:\n  - code: DV-test-other\n',
                     '- term: 任务 ID\n- definition:\n  - code: DV-other\n- /url: page?run=DV-test\n']:
            self.assertIsNone(extract_validator_result(page+body,'case-a','DV-test'))

    def test_unknown_nested_runner_fields_are_pending_not_fatal(self):
        from tools.buildbench_results.runner_exports import inspect_runner_export
        from tools.buildbench_results.snapshot import Snapshot
        from .test_final_inputs import RunnerExportTests
        fixture=RunnerExportTests();fixture.f=self.f
        attempt={'attempt':1,'request':{'round':1,'attempt':1,'case_id':'case-a','input_candidate_sha256':'3'*64},
                 'diagnosis':{'schema':'buildbench-build-diagnosis-v1','category':'passed'}}
        for field in ['agent_request','candidate','build_request','diagnosis']:
            raw=fixture.record([self.f.clone(attempt)]);row=raw['cases'][0]['rounds'][0]
            if field=='agent_request':row['agent']['request']=None
            elif field=='candidate':row['candidate']=None
            elif field=='build_request':row['builds'][0]['request']=None
            else:row['builds'][0]['diagnosis']=None
            result=inspect_runner_export(raw,{'path':'synthetic.json','sha256':'e'*64},Snapshot(self.f.root/'store'))
            self.assertEqual('pending',result['cases'][0]['identity_status'],field)
            self.assertEqual(raw,result['raw_export'])
        raw=fixture.record([]);raw['cases'][0]['state']=['future-state']
        result=inspect_runner_export(raw,{'path':'synthetic.json','sha256':'e'*64},Snapshot(self.f.root/'store-state'))
        self.assertEqual('pending',result['cases'][0]['identity_status'])

    @unittest.skipUnless(os.name=='nt','Windows case-insensitive path alias')
    def test_latest_pointer_case_alias_cannot_overwrite_catalog(self):
        from tools.buildbench_results.overview import generate_overview
        from .test_cli_adapters import CoverageTests
        fixture=CoverageTests();fixture.f=self.f
        coverage=fixture.catalog()
        original=pathlib.Path(coverage['catalog']['path']).read_bytes()
        alias=write(self.f.root,'out/LATEST.JSON',original)
        coverage['catalog']=alias
        cfg=write(self.f.root,'sources.json',{'schema_version':'buildbench.overview-config.v1','statistics_cutoff':'2026-10-26T00:00:00Z','coverage':coverage,'experiments':[],'runner_exports':[]})
        with self.assertRaisesRegex(ValueError,'(output_overlaps_input|input_overlaps_output)'):
            generate_overview(cfg['path'],self.f.root/'store',self.f.root/'out')
        self.assertEqual(original,pathlib.Path(alias['path']).read_bytes())

    def test_source_digest_absence_is_reported_instead_of_assumed(self):
        from tools.buildbench_results.final_materials import read_final_materials
        from tools.buildbench_results.snapshot import Snapshot
        from .test_final_inputs import FinalMaterialTests
        fixture=FinalMaterialTests();fixture.f=self.f
        href,catalog=fixture.sample()
        catalog['cases'][0]['source']['public_case_metadata']=write(self.f.root,'missing-digest-case.json',{'case_id':'case-a'})
        new_catalog=write(self.f.root,'missing-digest-catalog.json',catalog)
        handoff=json.loads(pathlib.Path(href['path']).read_text(encoding='utf-8'))
        handoff['catalog']=new_catalog
        new_handoff=write(self.f.root,'missing-digest-handoff.json',handoff)
        result=read_final_materials(new_handoff,'e'*64,{'case-a':'1'*64},Snapshot(self.f.root/'store'))
        self.assertEqual('pending',result['case-a']['source_identity_status'])
        self.assertEqual('unknown',result['case-a']['material_status'])
