import copy
import hashlib
import pathlib
import tempfile
import unittest

from tools.evident_eval.runner import require_freeze,validation_builder
from tools.evident_eval.delivery import verify_evidence_files


class ScopedFreeze(unittest.TestCase):
    def test_unknown_validation_mode_cannot_silently_select_rolling_apt(self):
        with self.assertRaisesRegex(ValueError,'validation_mode'):
            validation_builder(pathlib.Path('.'),{},pathlib.Path('.'),{'validation_mode':'locked-lcoal'},'development')

    def test_changed_environment_or_budget_profile_invalidates_frozen_run(self):
        with tempfile.TemporaryDirectory() as directory:
            package=pathlib.Path(directory)/'agent.zip';package.write_bytes(b'fixture')
            original={'frozen':True,'code_commit':'commit','package_sha256':hashlib.sha256(b'fixture').hexdigest(),
                      'case_ids':['a'],'mode':'development','max_tool_rounds_per_attempt':30,'max_output_tokens':16000,
                      'timeout_seconds':180,'transport_retries':2,'stagnation_rounds':7,'max_build_attempts':3,
                      'validation_mode':'locked-local','environment_handoff':'handoff','environment_handoff_sha256':'a'*64,
                      'environment_catalog':'catalog','environment_catalog_sha256':'b'*64,'execution_templates':{'a':{'memory':'8g'}},
                      'budget':{'limit_cny':100},'pricing':{},'provider':{'name':'deepseek'},'ledger_path':'shared'}
            require_freeze(original,package,['a'],'commit',original)
            for key,value in [('execution_templates',{'a':{'memory':'4g'}}),('validation_mode','exploratory'),('budget',{'limit_cny':200}),
                              ('local_profiles',{'a':{'sha256':'changed'}}),('selection_sha256','changed')]:
                changed=copy.deepcopy(original);changed[key]=value
                with self.assertRaisesRegex(ValueError,'frozen_environment'):require_freeze(changed,package,['a'],'commit',original)

    def test_changed_cached_artifact_bytes_cannot_reuse_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'toy.deb';path.write_bytes(b'verified')
            record={'path':str(path),'sha256':hashlib.sha256(b'verified').hexdigest(),'bytes':8}
            verify_evidence_files([record]);path.write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError,'cached_evidence_changed'):verify_evidence_files([record])
