"""Portable archive evidence and explicit feedback-dispatch boundaries."""
import hashlib
import json
import pathlib
import tempfile
import types
import unittest
from unittest.mock import Mock,patch
from . import test_vm_experiment as fixtures
from tools.evident_eval import vm_experiment as driver,local_rounds as local


class ArchiveIntegration(unittest.TestCase):
    def test_portable_manifest_and_its_raw_json_remain_byte_identical_for_guest(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory); row,ws,guest,_=fixtures.ExperimentTests().feedback_fixture(root)
            archive=ws/'independent-final-workspace/output/archived-core-original'
            archive.mkdir()
            raw=archive/'calibration.json'
            raw.write_bytes(b'{ "source_path" : '+json.dumps(str(ws/'old-private-build')).encode()+b' }\n')
            manifest=archive/'evidence.json'
            value={'schema':'evident-archived-original-negative-evidence-v1','files':[
                {'path':'calibration.json','bytes':raw.stat().st_size,
                 'sha256':hashlib.sha256(raw.read_bytes()).hexdigest()}]}
            manifest.write_text(json.dumps(value,indent=1),encoding='utf-8')
            originals={p.name:p.read_bytes() for p in (raw,manifest)}
            bundle=driver.guest_feedback_bundle(row,root/'guest-feedback')
            target=pathlib.Path(bundle['stage_dir'])/'independent-final-workspace/output/archived-core-original'
            for name,data in originals.items():self.assertEqual((target/name).read_bytes(),data)

    def test_archived_feedback_requires_frozen_binding_and_explicit_validator(self):
        with tempfile.TemporaryDirectory() as directory:
            row,_,_,_=fixtures.ExperimentTests().feedback_fixture(pathlib.Path(directory))
            delivery={'dsc_sha256':'d'*64,'roundtrip_inventory_sha256':'c'*64}
            value={**row['validation'],'validator':'archived-native-original-negative-v1',
                'schema':'evident-local-feedback-v1','feedback_source':'local_development',
                'case_id':row['case_id'],'round':row['round'],'dsc_sha256':'d'*64,
                'candidate_hash':'c'*64,'official_environment':False,'validation_scope':'controlled_local',
                'status':'build_failed','phase':'build','actionable':True}
            validate=Mock(); module=types.SimpleNamespace(validate_feedback=validate)
            with patch('tools.evident_eval.controlled_runtime.verified_delivery',return_value=delivery),\
                    patch.dict('sys.modules',{'tools.evident_eval.vm_archive':module}):
                with self.assertRaises(ValueError):local.validate_feedback(row,value,{'vm_runner':{}})
                config={'vm_runner':{},'archived_core_negative':{'schema':'fixture-binding'}}
                self.assertIs(local.validate_feedback(row,value,config),value)
                validate.assert_called_once_with(row,value,config)
