"""Immutable development round identity, without network or target builds."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import zipfile
from copy import deepcopy


class DevelopmentContractTests(unittest.TestCase):
    def setUp(self):
        from tools import development_round_contract as contracts
        self.c = contracts
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        history = self.root / 'history.json'
        history.write_text('{"sealed":true}', encoding='utf-8')
        self.authority = dict(schema_version='agent-development-loop-authority.1',
            loop_id='offline-loop', loop_root=str(self.root), native_loop_root=str(self.root / 'native'),
            history=deepcopy(contracts.HISTORY), history_evidence=dict(path=str(history), sha256=contracts.sha(history)),
            provider=dict(identity_sha256='a' * 64, pricing_basis='frozen estimate'),
            limits=deepcopy(contracts.LIMITS), round_limits=deepcopy(contracts.ROUND_LIMITS),
            case_ids=['one', 'two', 'three'], success_gate=deepcopy(contracts.SUCCESS_GATE))
        self.authority_path = self.root / 'authorization.json'
        self.write(self.authority_path, self.authority)
        root = self.root / 'rounds/round-0001'
        native = self.root / 'native/round-0001'
        self.path = root / 'contract.json'
        self.contract = dict(schema_version='agent-development-round.1', round_id='round-0001',
            root=str(root), native_root=str(native), result_path=str(root / 'round-result.json'),
            loop_authority_path=str(self.authority_path), loop_authority_sha256=contracts.sha(self.authority_path),
            agent=dict(version='0.4.13', commit='b' * 40, package_path=str(root / 'agent.zip'),
                       package_sha256='c' * 64, files={'agent.yaml': 'd' * 64, 'src/main.py': 'e' * 64}),
            host_commit='f' * 40, case_ids=self.authority['case_ids'], round_limits=deepcopy(contracts.ROUND_LIMITS),
            history_source=dict(legacy_prepared_path=str(history), legacy_prepared_sha256=contracts.sha(history),
                                legacy_results_path=str(history), legacy_results_sha256=contracts.sha(history)),
            prior_round_id=None, fix_hypothesis='Preserve real evidence', offline_evidence_sha256='a' * 64,
            partitions={})
        for i in range(4):
            label = 'smoke' if i == 0 else f'case{i}'
            local = native / ('smoke' if i == 0 else f'cases/{i}/workspace') / 'output/runtime-state/budget-ledger.json'
            self.contract['partitions']['round-0001:' + label] = dict(round_id='round-0001',
                kind='smoke' if i == 0 else 'case', case_index=i,
                case_id=None if i == 0 else self.authority['case_ids'][i-1],
                local_path=str(local), max_http=6 if i == 0 else 12, max_cny='3' if i == 0 else '1')
        self.write(self.path, self.contract)

    @staticmethod
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')

    def test_exact_contract_loads_and_does_not_create_budget_or_workspace(self):
        self.assertEqual(self.c.load_contract(self.path), self.contract)
        self.assertFalse((self.root / 'total-budget.json').exists())
        self.assertFalse((self.root / 'native').exists())

    def test_environment_resume_is_never_an_unvalidated_contract_extension(self):
        for value in (True, {}, {'path':str(self.root/'missing.json'), 'sha256':'a'*64},
                      {'path':'relative.json', 'sha256':'a'*64}):
            with self.subTest(value=value):
                data = deepcopy(self.contract)
                data['environment_resume'] = value
                self.write(self.path, data)
                with self.assertRaises(ValueError):
                    self.c.load_contract(self.path)

    def test_namespace_cache_and_rebound_partition_fail(self):
        for field, change in (
            ('files', lambda d: d['agent']['files'].update({'agent/src/main.py': 'e' * 64})),
            ('cache', lambda d: d['agent']['files'].update({'src/__pycache__/x.pyc': 'e' * 64})),
            ('ledger', lambda d: d['partitions']['round-0001:case1'].update(local_path=str(self.root / 'other.json'))),
            ('limits', lambda d: d['round_limits'].update(per_case_http=13)),
            ('boolean', lambda d: d['partitions']['round-0001:case1'].update(case_index=True)),
        ):
            with self.subTest(field=field):
                data = json.loads(json.dumps(self.contract))
                change(data)
                self.write(self.path, data)
                with self.assertRaises(ValueError): self.c.load_contract(self.path)

    def test_modified_history_authority_and_round_identity_fail(self):
        self.authority['history']['http'] = 117
        self.write(self.authority_path, self.authority)
        with self.assertRaises(ValueError): self.c.load_contract(self.path)

    def test_success_requires_two_verified_fixes_in_one_complete_round(self):
        rows = [dict(case_index=i, case_id=self.authority['case_ids'][i-1], closed=True,
                     verified_fix=i < 3) for i in (1,2,3)]
        self.assertEqual(self.c.expansion_decision(rows), 'go_24')
        rows[1]['verified_fix'] = False
        self.assertEqual(self.c.expansion_decision(rows), 'no_go_24')
        rows[2]['closed'] = False
        self.assertEqual(self.c.expansion_decision(rows), 'blocked')
        rows[2]['closed'] = True
        rows[0]['systemic_blocker'] = True
        self.assertEqual(self.c.expansion_decision(rows), 'no_go_24')

    def agent_repository(self):
        repo = self.root / 'repo'
        (repo / 'agent/src').mkdir(parents=True)
        for name, text in {'agent.yaml':'schema_version: "0.1"\nagent:\n  name: "my-agent"\n  version: "0.4.13"\nruntime:\n  type: "managed"\nprotocol:\n  version: "0.1"\n',
                           'src/__init__.py':'__version__ = "0.4.13"\n',
                           'src/main.py':'print("offline")\n'}.items():
            (repo / 'agent' / name).write_text(text, encoding='utf-8')
        def git(*args): return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()
        git('init', '-b', 'feature/fullfile-evident-success-first')
        git('add', 'agent')
        git('-c','user.name=Offline Fixture','-c','user.email=offline@example.invalid','commit','-qm','fixture')
        agent = self.contract['agent']
        agent['commit'] = git('rev-parse', 'HEAD')
        agent['files'] = self.c.file_map(repo / 'agent')
        package = Path(agent['package_path'])
        with zipfile.ZipFile(package, 'w') as archive:
            for name in agent['files']: archive.write(repo / 'agent' / name, name)
        agent['package_sha256'] = self.c.sha(package)
        return repo

    def test_real_git_archive_zip_manifest_source_and_snapshot_match(self):
        repo = self.agent_repository()
        identity = self.c.verify_agent_identity(self.contract, repo / 'agent', repo=repo)
        self.assertEqual(identity['agent_version'], '0.4.13')
        (repo / 'agent/src/main.py').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'agent_commit_or_source_changed'):
            self.c.verify_agent_identity(self.contract, repo=repo)

    def test_zip_namespace_extra_file_and_manifest_version_are_rejected(self):
        repo = self.agent_repository()
        with zipfile.ZipFile(self.contract['agent']['package_path'], 'a') as archive:
            archive.writestr('agent/src/main.py', b'wrong namespace')
        self.contract['agent']['package_sha256'] = self.c.sha(self.contract['agent']['package_path'])
        with self.assertRaises(ValueError): self.c.verify_agent_identity(self.contract, repo=repo)
