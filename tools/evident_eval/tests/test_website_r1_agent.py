"""The R1 Runner binds the explicit ZIP instead of adopting its checkout's Agent."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import website_r1_agent as identity


class WebsiteR1AgentTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'selected.zip';self.path.write_bytes(b'isolated package fixture')
        self.digest=hashlib.sha256(self.path.read_bytes()).hexdigest()
        registry=patch.dict(identity.IDENTITIES,{self.digest:dict(version='0.1.14',
            source_commit='f322049fd49f675daa54794f7e66ec2d339aa0e6',zip_bytes=24,
            publication_status='local_only_license_review_pending')})
        registry.start();self.addCleanup(registry.stop)

    def selected(self):
        return dict(agent_version='0.1.14',agent_source_commit='f322049fd49f675daa54794f7e66ec2d339aa0e6',
            package_sha256=self.digest,agent_package=str(self.path),
            hosted_smoke_receipt=None,hosted_smoke_receipt_sha256=None)

    def test_selected_package_identity_can_be_checked_without_running_agent(self):
        result=identity.validate(self.selected(),check_package=True)
        self.assertEqual(result['version'],'0.1.14')
        self.assertEqual(result['zip_bytes'],24)
        self.assertEqual(result['publication_status'],'local_only_license_review_pending')

    def test_same_version_with_wrong_zip_or_commit_is_not_an_identity(self):
        for key,value in [('package_sha256','a'*64),('agent_source_commit','a'*40),('agent_version','0.1.13')]:
            cfg=self.selected();cfg[key]=value
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'website_R1_Agent_identity'):
                identity.validate(cfg)

    def test_package_path_cannot_substitute_a_different_same_named_archive(self):
        cfg=self.selected();other=self.path.parent/'other.zip';other.write_bytes(b'different same version')
        cfg['agent_package']=str(other)
        with self.assertRaisesRegex(ValueError,'website_R1_Agent_package'):
            identity.validate(cfg,check_package=True)

    def test_freeze_fields_keep_missing_smoke_missing(self):
        result=identity.freeze_fields(self.selected())
        self.assertIsNone(result['hosted_smoke_receipt'])
        self.assertIsNone(result['hosted_smoke_receipt_sha256'])
        self.assertEqual(result['package_sha256'],self.selected()['package_sha256'])

    def test_registered_production_pair_is_exact_and_does_not_supply_smoke(self):
        cfg=self.selected();cfg['package_sha256']='bb92943048e15e7272d0eb4b28b8ad43b5622d0851cf100bf9ff3540b815dcd6'
        self.assertEqual(identity.validate(cfg)['zip_bytes'],2203232)

    def test_excerpt_cannot_masquerade_as_exact_original_log_access(self):
        binding=dict(ready=True,initial_log_delivery='excerpt',initial_log_sha256='a'*64,agent_log_sha256='b'*64)
        with self.assertRaisesRegex(ValueError,'original_log_tool_access'):
            identity.validate_input_log(binding)
        binding.update(initial_log_delivery='original_bytes',agent_log_sha256='a'*64)
        self.assertTrue(identity.validate_input_log(binding))

    def test_known_log_block_is_kept_as_an_unrun_case(self):
        self.assertFalse(identity.validate_input_log(dict(ready=False,blocking_reason='selected_Agent_original_log_tool_access_missing')))


if __name__=='__main__':unittest.main()
