import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.evident_eval.delivery import DeliveryBuilder
from tools.evident_eval.environment_contract import digest
from tools.evident_eval.runner import record_source_export
from tools.evident_eval.source import make_bundle,save


@unittest.skipUnless(os.environ.get('EVIDENT_TEST_CACHE_IMAGE') and shutil.which('docker'),'real tiny Docker delivery loop')
class FullDelivery(unittest.TestCase):
    def test_offline_provider_edit_export_build_and_bundle_share_the_exact_source(self):
        from test_validator import toy_source
        sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[3]/'agents/evident-buildbench'))
        from src.case_adapter import CaseContext
        from src.controller import AutoRepairClient
        from src.provider import Provider
        from src.budget import Ledger
        from src.file_tools import digest as file_digest
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);ws=root/'ws';repo=ws/'work/repo';repo.mkdir(parents=True);toy_source(repo,'bad\n')
            shutil.copytree(repo,ws/'original-source');(ws/'input/source').mkdir(parents=True);(ws/'output').mkdir()
            save(ws/'input/case.json',{'case_id':'toy-delivery','package':{'name':'toy','version':'1.0'},'platform':{'source_arch':'aarch64','target_arch':'x86_64'}})
            (ws/'input/initial-build.log').write_text('error: payload must be good, not bad\n')
            image=json.loads(subprocess.check_output(['docker','image','inspect',os.environ['EVIDENT_TEST_CACHE_IMAGE']]))[0]['Id']
            text=subprocess.check_output(['docker','run','--rm','--network','none',image,'dpkg-query','-W','-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\n'],text=True)
            installed=[]
            for line in text.splitlines():
                package,version,arch,status=line.split('\t')
                if status=='installed':installed.append({'package':package,'version':version,'arch':arch})
            contract={'case_id':'toy-delivery','package':{'name':'toy','version':'1.0'},'target_arch':'amd64','coverage':'local_smoke','dependencies':[],
                      'build':{'effective_timeout_seconds':180}}
            contract['contract_sha256']=digest(contract)
            builder=DeliveryBuilder(ws,contract,root/'run',execution_template={'image_id':image,'installed_sha256':digest(installed)},allowed_case_ids=['toy-delivery'])
            responses=iter([('modify_file_tool',{'file_path':'payload','expected_hash':file_digest(b'bad\n'),'new_content':'good\n'}),('check_build_result',{})])
            def transport(raw):
                name,args=next(responses)
                return {'status':'completed','output':[{'type':'function_call','name':name,'arguments':json.dumps(args),'call_id':name}],
                        'usage':{'input_tokens':20,'output_tokens':10}}
            provider=Provider('offline-fixture',Ledger(root/'fixture-ledger.json',1),root/'wire',transport=transport,retries=0)
            client=AutoRepairClient(CaseContext.load(ws,'development'),provider,max_rounds=4,feedback_backend=builder)
            result=client.run()
            self.assertEqual(result['model_status'],'build_verified',result)
            result={**result,**client.state.feedback}
            self.assertEqual(result['status'],'success')
            source_path=result['source_export']['dsc']
            record_source_export(result,ws,root/'native','fixed24','toy-delivery')
            self.assertEqual(result['bundle_export']['dsc'],source_path)
            bundle=make_bundle([('toy-delivery',result['bundle_export'])],root/'bundle.zip')
            self.assertEqual(bundle['case_ids'],['toy-delivery'])
            artifact=next((ws/'output/delivery-001/build').glob('*.deb'))
            changed=artifact.read_bytes()+b'changed-after-build'
            artifact.unlink();artifact.write_bytes(changed)
            with self.assertRaisesRegex(ValueError,'cached_evidence_changed'):
                builder(result['candidate_hash'])
