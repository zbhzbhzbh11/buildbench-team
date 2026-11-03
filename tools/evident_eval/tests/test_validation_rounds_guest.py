"""Checks native-input metadata without extracting source on Windows."""
import copy
import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import platform_rounds as platform
from tools.evident_eval.source import save,sha
from tools.evident_eval.tests.test_validation_rounds_vm import request


def module(test):
    test.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.validation_rounds_guest'),
                         'new rounds need a dedicated guest feedback bridge')
    return importlib.import_module('tools.evident_eval.validation_rounds_guest')


class GuestInputs(unittest.TestCase):
    def test_R1_uses_existing_streaming_input_preparer_and_frozen_original_log(self):
        guest=module(self)
        from tools.evident_eval import source
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);ws=root/'workspace';cid='fixture'
            def prepare(archive,case,destination,**options):
                self.assertTrue(options['website_r1']);self.assertEqual(options['max_initial_log_bytes'],3000000000)
                (destination/'input').mkdir(parents=True);(destination/'original-source').mkdir();(destination/'work/repo').mkdir(parents=True)
                (destination/'original-source/file').write_bytes(b'original');(destination/'work/repo/file').write_bytes(b'original')
                (destination/'input/initial-build.log').write_bytes(b'bounded excerpt')
                save(destination/'input/log-input.json',dict(original=dict(sha256='a'*64)))
            config=dict(validation_initial_log_sha256s={cid:'a'*64},validation_max_initial_log_bytes=3000000000)
            with patch.object(source,'prepare_case',side_effect=prepare):
                value=guest.prepare_initial_input(dict(source_archive=dict(path='unused'),case=dict(case_id=cid)),ws,config)
            self.assertEqual(value['history'],[]);self.assertEqual(value['number'],1)
            self.assertEqual(value['log_sha256'],sha(ws/'input/initial-build.log'))
            with self.assertRaises(ValueError):guest.prepare_initial_input(dict(source_archive=dict(path='unused'),case=dict(case_id=cid)),root/'other',{})

    def test_continuation_uses_extracted_applied_quilt_state_without_reapplying_patch(self):
        import shutil
        from tools.evident_eval.source import inventory
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);prior=root/'prior';original=prior/'original-source';original.mkdir(parents=True)
            (original/'file.c').write_text('baseline')
            delivery_root=root/'delivery';tree=delivery_root/'roundtrip';tree.mkdir(parents=True)
            (tree/'file.c').write_text('already patched exactly once')
            (tree/'.pc').mkdir();(tree/'.pc/applied-patches').write_text('fix.patch\n')
            (tree/'debian/patches').mkdir(parents=True);(tree/'debian/patches/series').write_text('fix.patch\n')
            dsc=delivery_root/'fixture.dsc';dsc.write_bytes(b'ISOLATED DSC')
            source=delivery_root/'fixture.tar.xz';source.write_bytes(b'ISOLATED SOURCE')
            (prior/'output').mkdir();save(prior/'output/trajectory.json',[])
            log=root/'latest.log';log.write_text('latest official error')
            delivery=dict(dsc=str(dsc),source_files=[dict(name=source.name)],roundtrip_inventory_sha256=platform.digest(inventory(tree)))
            row=dict(case_id='fixture',round=1,workspace=str(prior),original_hash=platform.digest(inventory(original)),
                delivery=delivery,validation=dict(log_path=str(log)),quality={})
            calls=[]
            def extract(argv,cwd,output):
                calls.append(argv);shutil.copytree(tree,Path(argv[-1]));Path(output).write_text('synthetic extraction only')
            with patch('tools.evident_eval.controlled_runtime.verified_delivery',return_value=delivery),patch.object(platform,'command',side_effect=extract):
                platform.prepare_round(None,dict(case_id='fixture'),root/'next',prior,[row],
                    feedback_source='validation_rounds',feedback_validator=lambda *_:None,round_selector=lambda *_:2)
            self.assertEqual(len(calls),1);self.assertEqual(calls[0][:2],['dpkg-source','-x'])
            self.assertEqual((root/'next/work/repo/.pc/applied-patches').read_text(),'fix.patch\n')
            self.assertEqual((root/'next/work/repo/file.c').read_text(),'already patched exactly once')
            self.assertEqual((root/'next/input/initial-build.log').read_text(),'latest official error')

    def test_public_excerpt_previous_input_uses_normalized_official_contract(self):
        guest=module(self)
        from tools.evident_eval import validation_feedback as fb,vm_posix_rounds
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);ws=root/'workspace';(ws/'output').mkdir(parents=True)
            save(ws/'output/trajectory.json',[dict(round=1)])
            log=root/'public.log';log.write_bytes(b'src/a.c:7: error: undeclared value\n')
            vr=dict(experiment_id='new-experiment',case_id='toy',round=1,original_sha256='a'*64,
                    candidate_sha256='b'*64,task_id='official-r1',route='official',bundle_sha256='c'*64)
            raw=dict(raw_status='build_failed',category='source_failure',phase='compile',
                log=dict(path=str(log),bytes=log.stat().st_size,sha256=sha(log),completeness='public_excerpt'),
                evidence_context=dict(excerpt='src/a.c:7: error: undeclared value',reason='actual compiler diagnostic'),
                structured_evidence=dict(kind='compiler_diagnostic',source='official',location='src/a.c:7',phase='compile'))
            feedback=fb.validate_feedback(vr,fb.normalize_feedback(vr,raw),[root])
            row=dict(case_id='toy',round=1,workspace=str(ws),vm_guest_workspace='/session/jobs/one/workspace',
                original_hash='d'*64,delivery=dict(roundtrip_inventory_sha256='b'*64),quality={},validation=feedback)
            candidate=dict(tree_sha256='b'*64);r=request()
            r.update(round=2,input_candidate_sha256='b'*64,previous_candidate=candidate,feedback=feedback,
                history=[dict(case_id='toy',round=1,original_sha256='a'*64,candidate=candidate,feedback=feedback)])
            from tools.evident_eval.validation_rounds_vm import bind_guest_request
            mapped=guest.feedback_bundle(row,root/'map')['row']
            native=bind_guest_request(r,dict(case_id='toy',round=2,previous=dict(rows=[mapped],workspace=mapped['workspace'])))
            config=dict(experiment_mode='validation_rounds',validation_allowed_roots=[str(root)],
                validation_scratch_root=str(root),validation_rounds_binding=dict(experiment_id='new-experiment',
                    freeze_sha256='f'*64,original_sha256s={'toy':'a'*64}))
            history,latest=vm_posix_rounds._previous_input(native,[row],config,2)
            self.assertEqual(latest,log.read_bytes())
            self.assertEqual(history[0]['feedback']['log']['completeness'],'public_excerpt')
            self.assertEqual(history[0]['candidate_hash'],'b'*64)
            changed=copy.deepcopy(native);changed['validation_rounds_request']['original_sha256']='e'*64
            with self.assertRaises(ValueError):vm_posix_rounds._previous_input(changed,[row],config,2)

    def test_vm_supervisor_dispatches_new_mode_without_using_legacy_preparer(self):
        guest=module(self)
        from tools.evident_eval.vm_agent import Executor
        with patch.object(guest,'prepare_agent_workspace',return_value={'number':2}) as prepare:
            result=Executor().prepare({'round':2},Path('isolated'),{'experiment_mode':'validation_rounds'})
        self.assertEqual(result,{'number':2})

    def test_feedback_bundle_preserves_public_excerpt_and_original_bytes(self):
        guest=module(self)
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);ws=root/'workspace';(ws/'output').mkdir(parents=True)
            save(ws/'output/trajectory.json',[dict(round=1)])
            log=root/'public.log';log.write_bytes(b'compiler: unresolved symbol\n')
            feedback=dict(experiment_id='new-experiment',case_id='toy',round=1,
                original_sha256='a'*64,candidate_sha256='b'*64,route='official',status='source_failure',
                actionable=True,log=dict(path=str(log),bytes=log.stat().st_size,sha256=sha(log),completeness='public_excerpt'))
            row=dict(case_id='toy',round=1,workspace=str(ws),vm_guest_workspace='/session/jobs/one/workspace',
                original_hash='a'*64,delivery=dict(roundtrip_inventory_sha256='b'*64),quality={},validation=feedback)
            bundle=guest.feedback_bundle(row,root/'stage')
            mapped=bundle['row']['validation']
            self.assertEqual(mapped['log']['completeness'],'public_excerpt')
            self.assertEqual(mapped['log']['path'],'/session/jobs/one/workspace/output/validation-feedback.log')
            self.assertEqual((root/'stage/output/validation-feedback.log').read_bytes(),log.read_bytes())
            self.assertEqual(feedback['log']['path'],str(log))

    def test_feedback_bundle_refuses_changed_log_or_existing_destination(self):
        guest=module(self)
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);log=root/'log';log.write_bytes(b'actual error')
            row=dict(workspace=str(root),vm_guest_workspace='/s/jobs/a/workspace',
                     validation=dict(log=dict(path=str(log),bytes=12,sha256='a'*64,completeness='public_excerpt')))
            with self.assertRaises(ValueError):guest.feedback_bundle(row,root/'stage')
            (root/'stage').mkdir(exist_ok=True)
            with self.assertRaises(ValueError):guest.feedback_bundle(row,root/'stage')

    def test_input_identity_uses_latest_feedback_and_complete_history(self):
        guest=module(self);r=request();candidate=dict(tree_sha256='b'*64)
        feedback=dict(case_id='toy',round=1,candidate_sha256='b'*64,original_sha256='a'*64)
        r.update(round=2,input_candidate_sha256='b'*64,previous_candidate=candidate,feedback=feedback,
                 history=[dict(case_id='toy',round=1,original_sha256='a'*64,candidate=candidate,feedback=feedback)])
        with tempfile.TemporaryDirectory() as root:
            ws=Path(root);(ws/'input').mkdir();(ws/'input/initial-build.log').write_bytes(b'latest official error')
            external=dict(number=2,max_rounds=3,case_id='toy',original_hash='a'*64,
                round_start_hash='b'*64,history=[dict(round=1)],log_sha256=sha(ws/'input/initial-build.log'))
            guest.bind_external_history(ws,external,r)
            saved=platform.read(ws/'input/validation-rounds-history.json')
            self.assertEqual(saved['history'],r['history'])
            self.assertEqual(saved['feedback'],feedback)
            self.assertEqual(external['validation_rounds_input_sha256'],platform.digest(saved))
            self.assertEqual(external['feedback_source'],'validation_rounds')


if __name__=='__main__':unittest.main()
