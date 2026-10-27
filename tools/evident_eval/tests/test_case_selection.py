import json
import tempfile
import unittest
from pathlib import Path
from tools.evident_eval import runner


class CaseSelectionTests(unittest.TestCase):
    def test_frozen_custom_cases_cannot_change_or_remove_manifest_profile_or_archive_identity(self):
        import copy,hashlib
        with tempfile.TemporaryDirectory() as d:
            package=Path(d)/'agent.zip';package.write_bytes(b'package')
            config={'frozen':True,'code_commit':'commit','package_sha256':hashlib.sha256(b'package').hexdigest(),
                'case_ids':['case-a'],'mode':'development','max_tool_rounds_per_attempt':30,
                'max_output_tokens':16000,'timeout_seconds':180,'transport_retries':2,'stagnation_rounds':7,
                'max_build_attempts':3,'ledger_path':'shared-ledger.json','case_manifest':'cases.json',
                'case_manifest_sha256':'1'*64,'build_profiles':{},'build_profiles_sha256':'2'*64,
                'source_archive':'sources.zip','source_archive_sha256':'3'*64,'result_scope':'riscv-directions'}
            frozen=copy.deepcopy(config)
            for key in ('case_manifest','case_manifest_sha256','build_profiles','build_profiles_sha256',
                        'source_archive','source_archive_sha256','result_scope'):
                for remove in (False,True):
                    changed=copy.deepcopy(config)
                    if remove:del changed[key]
                    else:changed[key]={'riscv64':{}} if key=='build_profiles' else 'changed'
                    with self.subTest(key=key,remove=remove),self.assertRaisesRegex(ValueError,'frozen'):
                        runner.require_freeze(changed,package,['case-a'],'commit',frozen)

    def test_custom_manifest_has_separate_scope_and_pinned_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); manifest=root/'riscv.json'
            manifest.write_text(json.dumps({'cases':[{'case_id':'riscv-example', 'platform':{
                'source_arch':'riscv64','target_arch':'arm64'}}]}))
            config={'case_manifest':'riscv.json','result_scope':'riscv-directions'}
            try:
                cases=runner.evaluation_cases(config,root)
            except AttributeError:
                self.fail('custom cross-architecture case selection is missing')
            self.assertEqual(list(cases),['riscv-example'])
            self.assertEqual(runner.evaluation_scope(config,False),'riscv-directions')
            for value in ('fixed24','../escape','a/b'):
                with self.assertRaises(ValueError):runner.evaluation_scope({**config,'result_scope':value},False)
            manifest.write_text('{}')
            with self.assertRaises(ValueError):runner.evaluation_cases({**config,'case_manifest_sha256':'0'*64},root)


    def test_real_dataset_case_id_with_underscore(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'manifest.json';cid='local-noble-x86_64-riscv64-wlrctl-5183d65fdbbc'
            path.write_text(json.dumps({'cases':[{'case_id':cid,'platform':{'source_arch':'x86_64','target_arch':'riscv64'}}]}))
            self.assertEqual(list(runner.evaluation_cases({'case_manifest':'manifest.json'},Path(d))),[cid])