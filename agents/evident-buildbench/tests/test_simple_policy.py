import json
import pathlib
import tempfile
import unittest
from src.controller import AutoRepairClient
from src.case_adapter import CaseContext
from src.file_tools import Files
from test_investigation_progress import response


class SimplePolicy(unittest.TestCase):
    def test_new_facts_can_reach_edit_without_advisory_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            for part in ('input','work/repo','output'):(root/part).mkdir(parents=True)
            (root/'input/case.json').write_text(json.dumps({'case_id':'synthetic', 'platform':{'source_arch':'amd64','target_arch':'arm64'}}))
            (root/'input/initial-build.log').write_text('error: synthetic\n')
            repo=root/'work/repo'
            for i in range(21):(repo/str(i)).write_text(str(i))
            (repo/'probe').write_text('before\n')
            client=AutoRepairClient(CaseContext.load(root),None)
            class Provider:
                turn=0
                def request(self,items,tools,stage,force=None):
                    self.turn+=1
                    if self.turn<=21:return response('get_file_content_tool',{'file_path':str(self.turn-1)},str(self.turn))
                    if self.turn==22:return response('apply_edits',{'file_path':'probe','expected_hash':client.files.read('probe')['sha256'],'edits':[{'old_text':'before','new_text':'after'}]},'edit')
                    return response('finish',{'summary':'synthetic edit, unverified'},'end')
            client.provider=Provider();result=client.run()
            self.assertEqual((repo/'probe').read_text(),'after\n')
            self.assertFalse(any('checkpoint' in e for e in client.events))
            self.assertEqual(result['stop_reason'],'model_finish')

    def test_symbols_maintenance_is_editable_not_abi_certification(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);(root/'debian').mkdir()
            path=root/'debian/libtoy.symbols';path.write_text('libtoy.so.1 libtoy #MINVER#\n api@Base 1.0\n compiler_template@Base 1.0\n')
            files=Files(root);receipt=files.apply_edits('debian/libtoy.symbols',files.read('debian/libtoy.symbols')['sha256'],[{'old_text':' compiler_template@Base 1.0\n','new_text':''}])
            self.assertTrue(receipt['changed'])
            self.assertIn('api@Base',path.read_text())
