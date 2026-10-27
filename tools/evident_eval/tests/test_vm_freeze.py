"""Synthetic freeze creation. No credentials, Agent execution or live ledger."""
import contextlib
import datetime
import hashlib
import importlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from tools.evident_eval import vm_authority as authority, vm_bridge as bridge


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bridge.request_bytes(value))
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FreezeTests(unittest.TestCase):
    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_freeze'),
                             'a host-only paid freeze builder is required')
        return importlib.import_module('tools.evident_eval.vm_freeze')

    @contextlib.contextmanager
    def fixture(self):
        m = self.module()
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = pathlib.Path(tmp); repo = root/'repo'; repo.mkdir()
            package = root/'agent.zip'; identity = repo/'identity.json'; rows = []
            with zipfile.ZipFile(package, 'w') as z:
                for n in range(18):
                    name = 'src/architecture.py' if n == 0 else 'fixture'+str(n)+'.txt'
                    data = ('synthetic immutable member '+str(n)).encode()
                    path = repo/'agents/evident-buildbench'/name
                    path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
                    z.writestr(name, data)
                    rows.append({'member': name, 'bytes': len(data),
                                 'sha256': hashlib.sha256(data).hexdigest()})
            package_sha = hashlib.sha256(package.read_bytes()).hexdigest()
            write(identity, {'Agent_source_commit': m.AGENT_SOURCE_COMMIT,
                             'production_members': rows})
            (repo/'tools/evident_eval').mkdir(parents=True)
            (repo/'tools/evident_eval/fixture.py').write_text('# synthetic\n')
            archive = root/'source.zip'; archive.write_bytes(b'synthetic source archive')
            archive_sha = hashlib.sha256(archive.read_bytes()).hexdigest()
            cases = root/'cases.json'; proof = root/'proof.json'; case_rows = []; proof_rows = []
            trees = {}
            for cid in (bridge.DIGEST, bridge.CORE):
                inventory = {'file.c': {'sha256': '3'*64, 'executable': False}}
                trees[cid] = m.platform.digest(inventory)
                case_rows.append({'case_id': cid, 'case': {'case_id': cid}, 'log_sha256': '4'*64,
                                  'source_files': [{'path': 'source.dsc', 'sha256': '5'*64}]})
                proof_rows.append({'case_id': cid, 'source_inventory': inventory,
                    'original_tree_hash': trees[cid], 'initial_log_sha256': '4'*64,
                    'dsc_sha256': '5'*64, 'source_only_extracted': True,
                    'original_package_built': False})
            write(cases, {'archive_sha256': archive_sha, 'cases': case_rows})
            write(proof, {'schema': 'evident-two-case-original-tree-proof-v1',
                'cases': proof_rows, 'Agent_started': False, 'model_calls': 0, 'Case_builds': 0})
            route = root/'route.json'; route_config = bridge.template_config()['vm_runner']
            for cid, row in route_config['routes'].items():
                row['frozen_files'] = [{'path': 'run.sh', 'bytes': 1, 'sha256': '6'*64}]
                row['case_inventory'] = [{'path': 'manifest.json', 'bytes': 1, 'sha256': '7'*64}]
                if cid == bridge.CORE:
                    row['native_proof'] = {'status': 'local_native_x86_probe_qualification_accepted',
                        'vm_uuid': bridge.VM_UUID, 'engine_id': bridge.ENGINE,
                        'runtime_id': bridge.CORE_IMAGE, 'boot_id': 'synthetic-boot',
                        'sha256': '8'*64, 'path': bridge.BASE+'/synthetic-proof.json'}
            write(route, {'route_config': route_config})
            ledger = root/'synthetic-ledger.json'
            prefix = [{'id': str(n), 'status': 'unsettled', 'reservation_cny': '0.1'} for n in range(76)]
            prefix.append({'id': 'settled', 'status': 'settled', 'cost_cny': '2.3'})
            write(ledger, {'schema': 'evident.budget.v1', 'limit_cny': 200, 'records': prefix})
            checkpoint = {'schema': 'evident-account-ledger-checkpoint-v1',
                'ledger_path': str(ledger), 'historical_prefix_count': len(prefix),
                'records_count': len(prefix), 'records_prefix_sha256': bridge.request_digest(prefix),
                'settled': {}}
            metadata = {'account_identity_sha256': '1'*64, 'credential_identity_sha256': '2'*64,
                        'account_identity_kind': 'configured_credential_profile'}
            account = root/'account.json'
            stamp = datetime.datetime(2026, 10, 25, 1, tzinfo=datetime.timezone.utc)
            balance = root/'balance.json'; models = root/'models.json'
            balance_sha = write(balance, {'is_available': True, 'balance_infos': [
                {'currency': 'CNY', 'total_balance': '100'}]})
            models_sha = write(models, {'data': [{'id': 'deepseek-flash'}]})
            write(account, {'schema': 'evident-account-model-balance-v1',
                'source': 'authenticated_read_only_provider_api',
                'observed_at': stamp.isoformat(), 'ledger_checkpoint': checkpoint,
                'provider': m.PROVIDER, 'model_id': 'deepseek-flash', 'balance_cny': '100',
                'responses': [{'kind': kind, 'path': str(path), 'sha256': digest, 'status': 200,
                    'method': 'GET', 'redirects': 0, 'retries': 0,
                    'url': 'https://api.deepseek.com/'+suffix}
                    for kind, path, digest, suffix in (
                        ('balance', balance, balance_sha, 'user/balance'),
                        ('models', models, models_sha, 'models'))], **metadata})
            observation = authority.LiveAccountObservation(str(account), hashlib.sha256(account.read_bytes()).hexdigest())
            smoke = root/'smoke.json'; log = root/'log.json'
            write(smoke, {'passed': True}); write(log, {'passed': True})
            for obj, name, value in ((m, 'REPO', repo), (m, 'PACKAGE', package),
                    (m, 'SOURCE_ARCHIVE', archive), (m, 'SOURCE_ARCHIVE_SHA256', archive_sha),
                    (m, 'IDENTITY', identity), (m, 'ROUTE_AUDIT', route),
                    (m, 'SMOKE_RECEIPT', smoke), (m, 'LOG_AUDIT', log),
                    (m, 'ORIGINAL_TREES', trees), (bridge, 'PACKAGE_SHA', package_sha),
                    (authority, 'CANONICAL_LEDGER', ledger),
                    (authority, 'HISTORICAL_PREFIX_COUNT', len(prefix)),
                    (authority, 'HISTORICAL_PREFIX_SHA256', bridge.request_digest(prefix))):
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch.object(m.runner, 'git', side_effect=lambda *args:
                '' if args[0] == 'status' else 'a'*40))
            stack.enter_context(patch.object(authority, '_utcnow', return_value=stamp))
            stack.enter_context(patch.object(m.platform, 'require_smoke', return_value={'passed': True}))
            stack.enter_context(patch.object(m.platform, 'require_log_audit', return_value={'passed': True}))
            yield m, root, ledger, account, dict(case_manifest=cases, source_archive=archive,
                source_tree_proof=proof, credential_metadata=metadata,
                account_observation=observation,
                remote_root=bridge.REMOTE+'/sessions/synthetic-new-paid')

    def test_new_freeze_binds_exact_config_and_keeps_ledger_read_only(self):
        with self.fixture() as (m, root, ledger, account, args):
            before = ledger.read_bytes(); run = root/'new-run'
            result = m.create_run(run, **args)
            self.assertEqual(result['status'], 'frozen')
            raw = (run/'run-config.json').read_bytes()
            self.assertEqual(raw, (run/'freeze.json').read_bytes())
            self.assertFalse(raw.endswith(b'\n'))
            config = json.loads(raw); refreeze = json.loads((run/'paid-refreeze.json').read_bytes())
            self.assertEqual(refreeze['config_sha256'], authority.bound_config_sha256(config))
            self.assertEqual(refreeze['ledger_records_prefix'], json.loads(before)['records'])
            baseline = json.loads((run/'authorization-baseline.json').read_bytes())
            self.assertEqual(authority.D(baseline['additional_limit_cny']), authority.D('190.1'))
            self.assertEqual(ledger.read_bytes(), before)
            self.assertEqual(len(config['vm_runner_inventory']), 2)
            self.assertEqual(config['vm_session_root'], args['remote_root'])
            self.assertEqual(config['vm_runner_inventory_sha256'], bridge.request_digest(config['vm_runner_inventory']))
            self.assertEqual(config['vm_runner_sha256'], bridge.request_digest(config['vm_runner']))
            from tools.evident_eval.controlled_runtime import authorization
            self.assertEqual(authorization(config, run)[2], authority.D('190.1'))
            # Same admission gate used by the real host broker; GET bytes here
            # are synthetic and every canonical ledger path is patched above.
            if authority.os.name == 'nt':
                self.assertEqual(authority.paid_gate(config)['available_balance_cny'], '100')
            self.assertTrue((run/'bootstrap-gates.json').is_file())
            self.assertNotIn('ledger_records_prefix', config)
            with self.assertRaisesRegex(ValueError, 'new'):
                m.create_run(run, **args)
            self.assertEqual((run/'run-config.json').read_bytes(), raw)

    def test_rejects_wrong_case_ids_before_creating_run(self):
        with self.fixture() as (m, root, ledger, account, args):
            write(args['case_manifest'], {'cases': [{'case_id': 'different'}]})
            with self.assertRaisesRegex(ValueError, 'case'):
                m.create_run(root/'new-run', **args)
            self.assertFalse((root/'new-run').exists())

    def test_website_freeze_keeps_budget_ceiling_above_current_balance(self):
        from tools.evident_eval import website_r1_agent as agent,website_r1_vm as website
        with self.fixture() as (m,root,ledger,account,args):
            before=ledger.read_bytes();template=bridge.template_config()
            template.update(case_ids=list(m.ORIGINAL_TREES),vm_original_trees=m.ORIGINAL_TREES,
                experiment_mode='website_r1')
            selected=dict(agent_version='0.1.16',agent_source_commit='4'*40,
                package_sha256=bridge.PACKAGE_SHA,agent_package=str(m.PACKAGE),
                hosted_smoke_receipt=None,hosted_smoke_receipt_sha256=None)
            window=dict(pricing=dict(currency='CNY',uncached_input_cny_per_m=1,
                cached_input_cny_per_m=.02,output_cny_per_m=4),
                valid_from_utc='2026-10-24T16:00:00Z',valid_until_utc='2026-10-26T01:00:00Z')
            with patch.object(agent,'freeze_fields',return_value=selected), \
                 patch.object(website,'execution_template',return_value=template), \
                 patch.object(bridge,'validate_config',return_value=template['vm_runner']), \
                 patch.object(authority,'_account_available',return_value=authority.D(50)):
                m.create_run(root/'website-run',**args,website_r1_template=template,
                    pricing_window=window,catalog_batch_budget=dict(schema='evident-model-batch-budget-v1',id='e'*64,limit_cny=100))
            config=json.loads((root/'website-run/run-config.json').read_bytes())
            self.assertEqual(config['batch_budget_cny'],100)
            self.assertEqual(config['vm_batch_budget']['limit_cny'],100)
            self.assertEqual(authority.D(config['effective_funding_observed_cny']),authority.D(50))
            self.assertEqual(ledger.read_bytes(),before)

    def test_rejects_changed_zip_or_dirty_worktree(self):
        with self.fixture() as (m, root, ledger, account, args):
            m.PACKAGE.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'package'):
                m.create_run(root/'new-run', **args)
            with patch.object(m.runner, 'git', return_value=' M dirty'):
                with self.assertRaisesRegex(ValueError, 'clean'):
                    m.create_run(root/'new-run', **args)
            self.assertFalse((root/'new-run').exists())

    def test_rejects_ledger_changed_since_live_account_checkpoint(self):
        with self.fixture() as (m, root, ledger, account, args):
            value = json.loads(ledger.read_bytes()); value['records'][0]['reservation_cny'] = '0.2'
            write(ledger, value); before = ledger.read_bytes()
            with self.assertRaisesRegex(ValueError, 'ledger|prefix|checkpoint'):
                m.create_run(root/'new-run', **args)
            self.assertEqual(ledger.read_bytes(), before)
            self.assertFalse((root/'new-run').exists())

    def test_rejects_stale_or_untyped_account_evidence(self):
        with self.fixture() as (m, root, ledger, account, args):
            value = json.loads(account.read_bytes())
            value['observed_at'] = '2026-10-24T00:00:00Z'
            digest = write(account, value)
            args['account_observation'] = authority.LiveAccountObservation(str(account), digest)
            with self.assertRaisesRegex(ValueError, 'fresh_account'):
                m.create_run(root/'new-run', **args)
            args['account_observation'] = {'evidence_path': str(account), 'evidence_sha256': digest}
            with self.assertRaisesRegex(ValueError, 'trusted_live'):
                m.create_run(root/'new-run', **args)
            self.assertFalse((root/'new-run').exists())

    def test_resume_manifest_binding_is_inside_paid_config_digest(self):
        with self.fixture() as (m, root, ledger, account, args):
            from tools.evident_eval import vm_resume
            path = root/'resume.json'; write(path, {'synthetic': True})
            frozen_binding = {'schema': 'evident-vm-resume-binding-v1', 'path': str(path),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'source_session_root': bridge.REMOTE+'/sessions/old',
                'rounds_consumed': {bridge.DIGEST: 1, bridge.CORE: 0}}
            with patch.object(vm_resume, 'binding', return_value=frozen_binding):
                m.create_run(root/'new-run', resume_manifest=path, **args)
            config = json.loads((root/'new-run/run-config.json').read_bytes())
            freeze = json.loads((root/'new-run/paid-refreeze.json').read_bytes())
            self.assertEqual(config['vm_resume'], frozen_binding)
            self.assertEqual(freeze['config_sha256'], authority.bound_config_sha256(config))

    def test_archived_core_binding_is_frozen_before_resume_validation(self):
        with self.fixture() as (m, root, ledger, account, args):
            from tools.evident_eval import vm_resume
            path=root/'resume.json';write(path,{'synthetic':True})
            archive={'manifest_sha256':'8'*64,'historical_reuse':True}
            def bind(manifest_path,new_config=None):
                self.assertEqual(new_config.get('archived_core_negative'),archive)
                return {'schema':'evident-vm-resume-binding-v1','path':str(path),'sha256':'9'*64}
            with patch.object(vm_resume,'binding',side_effect=bind):
                m.create_run(root/'new-run',resume_manifest=path,archived_core_negative=archive,**args)
            config=json.loads((root/'new-run/run-config.json').read_bytes())
            frozen=json.loads((root/'new-run/paid-refreeze.json').read_bytes())
            self.assertEqual(config['archived_core_negative'],archive)
            self.assertEqual(frozen['config_sha256'],authority.bound_config_sha256(config))


if __name__ == '__main__': unittest.main()
