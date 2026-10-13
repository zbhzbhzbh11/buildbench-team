"""Real PowerShell AST binding fixtures; never dispatch WSL or clock phases."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from tools.tests import test_threecase_phase_wrapper as phase_fixture
from tools import development_round_contract as contract


@unittest.skipUnless(sys.platform == 'win32' and phase_fixture.PWSH,
                     'Real Windows D-path fixtures require Windows PowerShell')
class DevelopmentWrapperBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='development-wrapper-offline-',
            dir='D:/竞赛/build-bench/tmp')
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        self.loop = self.workspace / 'loop'
        self.round = self.loop / 'rounds/round-0001'
        self.round.mkdir(parents=True)
        self.authority_path = self.loop / 'authorization.json'
        self.contract_path = self.round / 'contract.json'
        native_loop = '/mnt/d' + self.loop.as_posix()[2:]
        native_round = native_loop + '/rounds/round-0001'
        native_root = '/home/han/agent-development-loop-20261013-01/round-0001'
        self.authority = dict(schema_version='agent-development-loop-authority.1',
            loop_id='agent-development-loop-20261013-01', loop_root=native_loop,
            native_loop_root='/home/han/agent-development-loop-20261013-01',
            history=contract.HISTORY, limits=contract.LIMITS, round_limits=contract.ROUND_LIMITS,
            success_gate=contract.SUCCESS_GATE, case_ids=['one', 'two', 'three'],
            provider=dict(identity_sha256='a' * 64, pricing_basis='offline ceiling'),
            history_evidence=dict(path=native_loop + '/history.json', sha256='a' * 64))
        self.write(self.authority_path, self.authority)
        self.data = dict(schema_version='agent-development-round.1', round_id='round-0001',
            root=native_round, native_root=native_root, result_path=native_round + '/round-result.json',
            loop_authority_path=native_loop + '/authorization.json',
            loop_authority_sha256=self.sha(self.authority_path), host_commit='d' * 40,
            agent=dict(version='offline-test', commit='b' * 40, package_path=native_round + '/agent.zip',
                package_sha256='c' * 64, files={'agent.yaml': 'd' * 64, 'src/main.py': 'e' * 64}),
            case_ids=['one', 'two', 'three'], round_limits=deepcopy(contract.ROUND_LIMITS),
            history_source=dict(legacy_prepared_path=native_loop + '/history.json', legacy_prepared_sha256='a' * 64,
                legacy_results_path=native_loop + '/history.json', legacy_results_sha256='a' * 64),
            fix_hypothesis='offline binding', offline_evidence_sha256='e' * 64, prior_round_id=None,
            partitions={})
        for index in range(4):
            label = 'smoke' if index == 0 else f'case{index}'
            home = native_root + ('/smoke' if index == 0 else f'/cases/{index}/workspace')
            self.data['partitions']['round-0001:' + label] = dict(round_id='round-0001',
                kind='smoke' if index == 0 else 'case', case_index=index,
                case_id=None if index == 0 else ['one', 'two', 'three'][index-1],
                local_path=home + '/output/runtime-state/budget-ledger.json',
                max_http=6 if index == 0 else 12, max_cny='3' if index == 0 else '1')
        self.write(self.contract_path, self.data)
        # Compose the existing helper through its module. Importing its TestCase
        # class into these globals would duplicate discovery of unrelated tests.
        self.fixture = phase_fixture.PhaseWrapperFixtures(methodName='runTest')

    @staticmethod
    def write(path, data):
        Path(path).write_text(json.dumps(data), encoding='utf-8')

    @staticmethod
    def sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    @staticmethod
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"

    def bind(self, *, path=None, experiment=None, reserve=False):
        return self.fixture.ps(f"""
$TaskWorkspaceRoot={self.quote(self.workspace)}
$TaskDevelopmentLoopRoot={self.quote(self.loop)}
$script:TaskRoundContractNative=$null
$accepted=$false;$markerReached=$false;$errorText=$null;$binding=$null;$argv=@();$native=$null
try{{
 $binding=Bind-DevelopmentRound {self.quote(path or self.contract_path)} {self.quote(experiment or self.round)}
 $accepted=$true
 $native=ConvertTo-WSLExperimentPath {self.quote(experiment or self.round)}
 $info=Get-ThreeCaseProcessInfo $native 'model' 1;$argv=@($info.ArgumentList)
 if({'$true' if reserve else '$false'}){{
  $paths=Reserve-PhaseFiles (Join-Path {self.quote(experiment or self.round)} 'evidence') 'model' 1 @{{}}
  $markerReached=Test-Path -LiteralPath $paths.marker
  $paths.lock.Dispose();Remove-Item -LiteralPath $paths.lock_path
 }}
}}catch{{$errorText=$_.Exception.Message}}
@{{accepted=$accepted;marker_reached=$markerReached;error=$errorText;binding=$binding;native=$native;argv=$argv}}|ConvertTo-Json -Depth 10 -Compress
""")

    def assert_rejected_before_marker(self, **options):
        value = self.bind(reserve=True, **options)
        self.assertFalse(value['accepted'], value)
        self.assertFalse(value['marker_reached'], value)
        self.assertFalse((self.round / 'evidence/windows-model-case1.attempted.json').exists())

    def test_exact_round_root_adds_one_native_contract_flag(self):
        value = self.bind(reserve=True)
        self.assertTrue(value['accepted'], value)
        self.assertTrue(value['marker_reached'], value)
        self.assertEqual(value['native'], self.data['root'])
        self.assertEqual(value['binding']['path'], self.data['root'] + '/contract.json')
        self.assertEqual(value['binding']['sha256'], self.sha(self.contract_path))
        self.assertEqual(value['argv'][-2:], ['--round-contract', self.data['root'] + '/contract.json'])
        self.assertEqual(value['argv'].count('--round-contract'), 1)

    def test_path_escape_is_rejected_before_phase_marker(self):
        self.assert_rejected_before_marker(experiment=self.loop / 'rounds/../other')

    def test_quota_change_is_rejected_before_phase_marker(self):
        self.data['round_limits']['per_case_http'] = 13
        self.write(self.contract_path, self.data)
        self.assert_rejected_before_marker()

    def test_authority_sha_change_is_rejected_before_phase_marker(self):
        self.authority['extra_after_binding'] = 'changed bytes'
        self.write(self.authority_path, self.authority)
        self.assert_rejected_before_marker()

    def test_root_binding_change_is_rejected_before_phase_marker(self):
        self.data['root'] += '/different'
        self.write(self.contract_path, self.data)
        self.assert_rejected_before_marker()

    def test_ordinary_entry_keeps_the_original_exact_path_and_no_contract_flag(self):
        value = self.fixture.ps(f"""
$good=ConvertTo-WSLExperimentPath 'D:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01'
$rejected=$false
try{{ConvertTo-WSLExperimentPath {self.quote(self.round)}|Out-Null}}catch{{$rejected=$true}}
$info=Get-ThreeCaseProcessInfo $good 'model' 1
@{{good=$good;rejected=$rejected;argv=@($info.ArgumentList)}}|ConvertTo-Json -Compress
""")
        self.assertTrue(value['rejected'])
        self.assertNotIn('--round-contract', value['argv'])
