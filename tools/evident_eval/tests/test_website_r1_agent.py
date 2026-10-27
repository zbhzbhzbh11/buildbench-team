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

    def test_registered_015_pair_requires_its_exact_version_commit_and_package(self):
        cfg=dict(agent_version='0.1.15',agent_source_commit='7874977922a3c9d9530d58455438e3bf313360a2',
            package_sha256='2a3a2ac70c8ab5f9ee0613ef46cf253f0652cbbde533c0604142bb990b6f076f')
        self.assertEqual(identity.validate(cfg)['zip_bytes'],2207863)
        for key,value in [('agent_version','0.1.14'),('agent_source_commit',self.selected()['agent_source_commit']),
                          ('package_sha256','bb92943048e15e7272d0eb4b28b8ad43b5622d0851cf100bf9ff3540b815dcd6')]:
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'Agent_identity'):
                identity.validate({**cfg,key:value})

    def test_015_disabled_template_keeps_its_own_missing_smoke_and_log_guard(self):
        from tools.evident_eval import website_r1_vm as vm,vm_bridge as bridge
        cfg=self.selected();cfg['agent_version']='0.1.15'
        cfg['agent_source_commit']='7874977922a3c9d9530d58455438e3bf313360a2'
        entry={**identity.IDENTITIES[self.digest],'version':'0.1.15','source_commit':cfg['agent_source_commit']}
        with patch.dict(identity.IDENTITIES,{self.digest:entry}):
            ids=[f'case-{n:03}' for n in range(200)]
            result=vm.disabled_template(ids,agent_identity=cfg)
            self.assertEqual(result['agent_version'],'0.1.15')
            self.assertIsNone(result['hosted_smoke_receipt'])
            self.assertIsNone(result['hosted_smoke_receipt_sha256'])
            self.assertFalse(result['execution_enabled']);self.assertFalse(result['vm_runner']['paid_enabled'])
            result['vm_runner']['execution_enabled']=True
            result['vm_runner_sha256']=bridge.request_digest(result['vm_runner'])
            result['provider']=dict(name='deepseek',model='deepseek-flash',protocol='responses',endpoint='https://api.deepseek.com/responses')
            result['vm_original_trees']={cid:'a'*64 for cid in ids}
            result['website_agent_environment']=dict(kind='native_linux_VM',python_path='/usr/bin/python3.12',
                python_sha256='e'*64,python_version='3.12.3',machine='x86_64')
            bindings={cid:dict(ready=True,tree_sha256='a'*64,source_archive_sha256='b'*64,
                initial_log_sha256='c'*64,native_proof_sha256='d'*64,initial_log_bytes=10,
                initial_log_delivery='excerpt',agent_log_sha256='f'*64) for cid in ids}
            result['website_r1_frozen_inputs']=bindings
            with self.assertRaisesRegex(ValueError,'original_log_tool_access'):vm.validate_config(result)
            for binding in bindings.values():binding.update(initial_log_delivery='original_bytes',agent_log_sha256='c'*64)
            vm.validate_config(result)

    def test_excerpt_cannot_masquerade_as_exact_original_log_access(self):
        binding=dict(ready=True,initial_log_delivery='excerpt',initial_log_sha256='a'*64,agent_log_sha256='b'*64,initial_log_bytes=10)
        with self.assertRaisesRegex(ValueError,'original_log_tool_access'):
            identity.validate_input_log(binding)
        binding.update(initial_log_delivery='original_bytes',agent_log_sha256='a'*64)
        self.assertTrue(identity.validate_input_log(binding))

    def test_raw_log_limit_is_uniform_and_never_admits_the_giant_log_as_ready(self):
        binding=dict(ready=True,initial_log_delivery='original_bytes',initial_log_sha256='a'*64,
                     agent_log_sha256='a'*64,initial_log_bytes=128*1024*1024)
        self.assertTrue(identity.validate_input_log(binding))
        for size in (128*1024*1024+1,None,True,0):
            with self.subTest(size=size),self.assertRaisesRegex(ValueError,'original_log_size'):
                identity.validate_input_log({**binding,'initial_log_bytes':size})

    def test_known_log_block_is_kept_as_an_unrun_case(self):
        self.assertFalse(identity.validate_input_log(dict(ready=False,blocking_reason='selected_Agent_original_log_tool_access_missing')))

    def test_guest_checks_actual_log_bytes_instead_of_only_declared_original_hash(self):
        from tools.evident_eval import source,website_r1_guest as guest,case_catalog as c
        import json,shutil
        root=self.path.parent/'guest';truth=root/'truth';truth.mkdir(parents=True)
        (truth/'file.c').write_text('source',encoding='utf-8')
        full=b'complete original log\n';expected=hashlib.sha256(full).hexdigest()
        cfg=dict(agent_version='0.1.14',external_max_rounds=1,website_r1_frozen_inputs={
            'fixture':dict(tree_sha256=c.digest(source.inventory(truth)),initial_log_sha256=expected,
                           initial_log_delivery='original_bytes',agent_log_sha256=expected,initial_log_bytes=len(full))})
        request=dict(round=1,previous={'rows':[]},case={'case_id':'fixture'},source_archive={'path':'unused-fixture'})
        active={'log':b'excerpt with a different byte identity\n'}
        def prepare(archive,case,workspace,**kwargs):
            self.assertEqual(kwargs,dict(website_r1=True,max_initial_log_bytes=limit))
            (workspace/'input').mkdir(parents=True)
            shutil.copytree(truth,workspace/'original-source');shutil.copytree(truth,workspace/'work/repo')
            (workspace/'input/initial-build.log').write_bytes(active['log'])
            (workspace/'input/log-input.json').write_text(json.dumps({'original':{'sha256':expected}}),encoding='utf-8')
        for version in ('0.1.14','0.1.15','0.1.16'):
            cfg['agent_version']=version;active['log']=b'excerpt with a different byte identity\n'
            limit=128*1024*1024
            if version=='0.1.16':
                cfg.update(agent_source_commit='4584057342d0ca7840ac5708fd30ce7021db98ae',
                    package_sha256='3017a6cf38ccd37de41de205d1ec167b12bdb9743c29c55521fd9c3ade5896a1')
                limit=3*1024**3
            with self.subTest(version=version),patch.object(source,'prepare_case',side_effect=prepare):
                with self.assertRaisesRegex(guest.w.Refused,'actual_Agent_log_input'):
                    guest.prepare_agent_workspace(request,root/version/'wrong',cfg)
                active['log']=full
                result=guest.prepare_agent_workspace(request,root/version/'correct',cfg)
            self.assertEqual(result['log_sha256'],expected)
            # AutoRepairClient checks the public external-round hash using
            # the unchanged Agent's ordinary JSON serialization. The native
            # proof uses compact JSON and must keep its separate identity.
            agent_hash=hashlib.sha256(json.dumps(source.inventory(truth),sort_keys=True).encode()).hexdigest()
            self.assertEqual(result['round_start_hash'],agent_hash)
            self.assertEqual(result['original_hash'],agent_hash)
            self.assertNotEqual(result['round_start_hash'],cfg['website_r1_frozen_inputs']['fixture']['tree_sha256'])


if __name__=='__main__':unittest.main()
