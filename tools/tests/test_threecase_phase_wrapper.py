"""Offline PowerShell fixtures; no WSL, Docker, model or real clock phase."""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "run_formal_threecase_phase.ps1"
AUTHORIZED = "D:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell is unavailable; offline PS fixtures require pwsh")
class PhaseWrapperFixtures(unittest.TestCase):
    def ps(self, body):
        # Load only AST function definitions. Main dispatch can never execute.
        self.assertTrue(SCRIPT.is_file(), "parent-observed production wrapper is absent")
        with tempfile.TemporaryDirectory(prefix="threecase-wrapper-offline-") as tmp:
            bootstrap = pathlib.Path(tmp) / "fixture.ps1"
            bootstrap.write_text(
                "$ErrorActionPreference='Stop'\n"
                "$tokens=$null;$parseErrors=$null\n"
                "$ast=[System.Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$tokens,[ref]$parseErrors)\n"
                "if($parseErrors.Count){throw ($parseErrors|Out-String)}\n"
                "$defs=$ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]},$false)\n"
                "foreach($definition in $defs){Invoke-Expression $definition.Extent.Text}\n"
                "$TaskWorkspaceRoot='D:/竞赛/build-bench'\n"
                "$TaskAuthorizedExperimentRoot='D:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01'\n"
                "$TaskHelper='D:/竞赛/build-bench/buildbench-team/tools/formal_threecase_evaluation.py'\n"
                "$TaskProofDirectory='D:/竞赛/build-bench/tmp/fullfile-startup-loop-20261012T134244Z/case-preflight'\n"
                "$TaskProofSHA='bd86e104b72401f2d8d0747175a9f6bb85cdb41b350b97a12111ac70f2cc9c74'\n"
                "$TaskProofHelperSHA='8b45702f1ceed4b27da70a8a9b10ba1c18a1e5ed4264b8fe983afaa23145c6a5'\n"
                "$FixtureDirectory=Split-Path -Parent $PSCommandPath\n"
                + body,
                encoding="utf-8",
            )
            result = subprocess.run(
                [PWSH, "-NoProfile", "-NonInteractive", "-File", str(bootstrap), str(SCRIPT)],
                capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            return json.loads(result.stdout)

    @unittest.skipUnless(sys.platform == "win32", "canonical Windows-path checks run on Windows")
    def test_exact_experiment_translates_utf8_and_rejects_escape(self):
        value = self.ps("""
$good=ConvertTo-WSLExperimentPath 'D:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01'
$bad=@();foreach($value in @('D:/竞赛/build-bench/tmp/formal-threecase-eval-20261013-6bbfc5d0','D:/other/task','D:/竞赛/build-bench/tmp/../other','relative/path','C:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01','D:/竞赛/build-bench/tmp/formal-threecase-eval-20261013-00000000')){
 try{ConvertTo-WSLExperimentPath $value|Out-Null;$bad+=$value}catch{}
}
@{good=$good;accepted_bad=$bad}|ConvertTo-Json -Compress
""")
        self.assertEqual("/mnt/d/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01", value["good"])
        self.assertEqual([], value["accepted_bad"])

    def test_fixed_deadlines_and_case_scopes(self):
        value = self.ps("""
$deadlines=@{};foreach($phase in @('prepare','pre-freeze','freeze','post-freeze','startup','smoke','deps','model','candidate','close','report')){$deadlines[$phase]=Get-PhaseDeadlineSeconds $phase}
$accepted=@();foreach($pair in @(@('smoke',1),@('model',0),@('deps',0),@('candidate',0),@('prepare',1),@('close',0))){
 try{Assert-PhaseCase $pair[0] ([int]$pair[1]);$accepted+=($pair -join ':')}catch{}
}
Assert-PhaseCase 'model' 1;Assert-PhaseCase 'candidate' 3;Assert-PhaseCase 'report' 0
@{deadlines=$deadlines;accepted_bad=$accepted}|ConvertTo-Json -Compress
""")
        self.assertEqual([], value["accepted_bad"])
        self.assertEqual(3000, value["deadlines"]["candidate"])
        self.assertEqual(2280, value["deadlines"]["deps"])
        self.assertEqual(660, value["deadlines"]["model"])
        self.assertEqual(660, value["deadlines"]["smoke"])
        self.assertEqual(480, value["deadlines"]["pre-freeze"])
        self.assertEqual(480, value["deadlines"]["post-freeze"])
        self.assertEqual(1080, value["deadlines"]["report"])

    def test_wire_argv_keeps_unicode_single_argument_and_no_shell(self):
        value = self.ps("""
$p=Get-ThreeCaseProcessInfo '/mnt/d/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01' 'model' 2
@{file=$p.FileName;argv=@($p.ArgumentList);shell=$p.UseShellExecute;hidden=$p.CreateNoWindow;out_encoding=$p.StandardOutputEncoding.WebName;err_encoding=$p.StandardErrorEncoding.WebName}|ConvertTo-Json -Compress
""")
        self.assertEqual("wsl.exe", value["file"])
        self.assertFalse(value["shell"])
        self.assertTrue(value["hidden"])
        self.assertEqual("utf-8", value["out_encoding"])
        self.assertEqual("utf-8", value["err_encoding"])
        self.assertEqual([
            "-d", "Ubuntu-24.04", "-u", "han", "--exec", "python3", "-B",
            "/mnt/d/竞赛/build-bench/buildbench-team/tools/formal_threecase_evaluation.py",
            "--experiment", "/mnt/d/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01",
            "model", "--case", "2",
        ], value["argv"])

    def test_all_intervals_reject_first_last_and_nonfinite(self):
        value = self.ps("""
$normal=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall=10.05;mono=1.05},@{wall=10.10;mono=1.10})
$first=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall=10.785;mono=1.05},@{wall=10.835;mono=1.10})
$last=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall=10.05;mono=1.05},@{wall=10.835;mono=1.10})
$nan=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall=[double]::NaN;mono=1.05})
$back=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall=10.05;mono=.95})
@{normal=$normal;first=$first;last=$last;nan=$nan;back=$back}|ConvertTo-Json -Compress
""")
        self.assertTrue(value["normal"]["passed"])
        for name in ("first", "last", "nan", "back"):
            self.assertFalse(value[name]["passed"], name)
        self.assertAlmostEqual(.735, value["first"]["max_wall_monotonic_step_seconds"], places=8)
        self.assertEqual(2, value["first"]["interval_count"])

    def test_malformed_samples_close_as_failed_without_throwing(self):
        value = self.ps("""
$missing=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{mono=1.05})
$string=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall='bad';mono=1.05})
$boolean=Measure-CompleteClock @(@{wall=10.0;mono=1.0},@{wall=$true;mono=1.05})
@{missing=$missing;string=$string;boolean=$boolean}|ConvertTo-Json -Compress
""")
        for score in value.values():
            self.assertFalse(score["passed"])
            self.assertTrue(score["invalid_values"])
            self.assertEqual(1, score["interval_count"])

    def fake_lifecycle(self, setup="", deadline=10):
        return self.ps("""
$script:fakeMode='normal';$script:fakeExit=0;$script:fakeClosed=$true;$script:fakeTick=0;$script:fakeProofError=$false;$script:fakeElapsed=0.0;$script:fakeDisposeError=$false
function New-PhaseTimer{
 $timer=[pscustomobject]@{};$elapsed=[pscustomobject]@{}
 $elapsed|Add-Member ScriptProperty TotalSeconds {return $script:fakeElapsed}
 $timer|Add-Member NoteProperty Elapsed $elapsed
 return $timer
}
function Get-WindowsClockSample{$script:fakeTick++;return @{wall=10+$script:fakeTick/20.0;mono=1+$script:fakeTick/20.0}}
function Get-ActualWindowsClockInfo{return @{is_high_resolution=$true;selected='fixture-qpc';scope='offline injected samples'}}
function Invoke-ReadonlyClockProof{param($Samples,$Timer,$PhaseDeadline);$Samples.Add((Get-WindowsClockSample));if($script:fakeProofError){throw 'fixture proof failure'};return @{passed=$true;scope='fixture-only'}}
$script:fakeProcess=[pscustomobject]@{StartInfo=$null;Started=$false;Killed=$false;Disposed=$false;ExitCode=0;StandardOutput=$null;StandardError=$null}
$script:fakeProcess|Add-Member ScriptMethod Start {$this.Started=$true;if($script:fakeMode -eq 'timeout'){$script:fakeElapsed=1000.0};return $true}
$script:fakeProcess|Add-Member ScriptMethod WaitForExit {param($timeout);$script:observedWait=$timeout;return $script:fakeClosed}
$script:fakeProcess|Add-Member ScriptMethod Kill {param($tree);$this.Killed=$true;$script:killTree=$tree}
$script:fakeProcess|Add-Member ScriptMethod Dispose {$this.Disposed=$true;if($script:fakeDisposeError){throw 'fixture disposal failed'}}
$script:fakeProcess|Add-Member ScriptProperty HasExited {return $script:fakeMode -eq 'normal' -or $this.Killed}
$script:fakeProcess.StandardOutput=[pscustomobject]@{}
$script:fakeProcess.StandardOutput|Add-Member ScriptMethod ReadToEndAsync {return [System.Threading.Tasks.Task]::FromResult([string]'fixture 中文输出')}
$script:fakeProcess.StandardError=[pscustomobject]@{}
$script:fakeProcess.StandardError|Add-Member ScriptMethod ReadToEndAsync {return [System.Threading.Tasks.Task]::FromResult([string]'')}
function New-PhaseProcess{return $script:fakeProcess}
""" + setup + "\n" + f"$script:fakeProcess.ExitCode=$script:fakeExit\n$taskDeadline={deadline}\n" + """
$tmp=Join-Path $FixtureDirectory 'phase-fixture';[IO.Directory]::CreateDirectory($tmp)|Out-Null
$paths=Reserve-PhaseFiles $tmp 'model' 1 @{}
$processInfo=[Diagnostics.ProcessStartInfo]::new();$processInfo.FileName='offline-fixture-no-launch'
$record=Invoke-BoundedClockChild $processInfo $taskDeadline $paths @{phase='model';case_index=1} $null
$saved=Get-Content -LiteralPath $paths.record -Raw -Encoding utf8|ConvertFrom-Json
@{record=$record;saved=$saved;started=$script:fakeProcess.Started;killed=$script:fakeProcess.Killed;disposed=$script:fakeProcess.Disposed;wait=$script:observedWait;
 lock_remaining=(Test-Path -LiteralPath $paths.lock_path);stdout=[IO.File]::ReadAllText($paths.output,[Text.Encoding]::UTF8)}|ConvertTo-Json -Depth 18 -Compress
""")

    def test_lifecycle_fixture_closes_utf8_logs_and_success_receipt(self):
        value = self.fake_lifecycle()
        self.assertTrue(value["record"]["passed"])
        self.assertTrue(value["saved"]["passed"])
        self.assertTrue(value["disposed"])
        self.assertFalse(value["killed"])
        self.assertFalse(value["lock_remaining"])
        self.assertEqual(5000, value["wait"])
        self.assertEqual("fixture 中文输出", value["stdout"])
        self.assertEqual(len(value["record"]["samples"]) - 1, value["record"]["interval_count"])

    def test_child_nonzero_remains_host_failure_without_retry(self):
        value = self.fake_lifecycle("$script:fakeExit=2")
        self.assertFalse(value["record"]["passed"])
        self.assertEqual(2, value["record"]["exit_code"])
        self.assertTrue(value["record"]["cleanup"]["windows_proxy_exit_confirmed"])

    def test_outer_timeout_kills_tree_saves_failure_and_closes_lock(self):
        value = self.fake_lifecycle("$script:fakeMode='timeout'", deadline=.02)
        self.assertFalse(value["record"]["passed"])
        self.assertTrue(value["record"]["timed_out"])
        self.assertTrue(value["killed"])
        self.assertFalse(value["lock_remaining"])
        self.assertTrue(value["saved"]["verdict_saved"])

    def test_unresolved_proxy_exit_is_not_accepted(self):
        value = self.fake_lifecycle("$script:fakeClosed=$false")
        self.assertFalse(value["record"]["passed"])
        self.assertFalse(value["record"]["cleanup"]["windows_proxy_exit_confirmed"])
        self.assertTrue(value["record"]["errors"])

    def test_proof_failure_does_not_launch_child_but_preserves_receipt(self):
        value = self.fake_lifecycle("$script:fakeProofError=$true")
        self.assertFalse(value["record"]["passed"])
        self.assertFalse(value["started"])
        self.assertTrue(value["saved"]["verdict_saved"])
        self.assertFalse(value["lock_remaining"])

    def test_prelaunch_clock_jump_stops_before_child(self):
        value = self.fake_lifecycle("""
function Get-WindowsClockSample{
 $script:fakeTick++;$jump=if($script:fakeTick -ge 2){.735}else{0.0}
 return @{wall=10+$script:fakeTick/20.0+$jump;mono=1+$script:fakeTick/20.0}
}
""")
        self.assertFalse(value["record"]["passed"])
        self.assertFalse(value["started"])
        self.assertAlmostEqual(.735, value["record"]["max_wall_monotonic_step_seconds"], places=8)
        self.assertTrue(value["saved"]["verdict_saved"])

    def test_last_cleanup_clock_jump_is_retained_and_rejected(self):
        value = self.fake_lifecycle("""
function Get-WindowsClockSample{
 $script:fakeTick++;$jump=if($script:fakeTick -ge 4){.735}else{0.0}
 return @{wall=10+$script:fakeTick/20.0+$jump;mono=1+$script:fakeTick/20.0}
}
""")
        self.assertFalse(value["record"]["passed"])
        self.assertTrue(value["started"])
        self.assertAlmostEqual(.735, value["record"]["max_wall_monotonic_step_seconds"], places=8)
        self.assertEqual(4, value["record"]["sample_count"])

    def test_process_disposal_error_still_saves_receipt_and_releases_lock(self):
        value = self.fake_lifecycle("$script:fakeDisposeError=$true")
        self.assertFalse(value["record"]["passed"])
        self.assertTrue(value["saved"]["verdict_saved"])
        self.assertFalse(value["lock_remaining"])
        self.assertIn("dispose", " ".join(value["record"]["errors"]).lower())

    def test_exclusive_attempt_and_global_serial_lock_do_not_overwrite(self):
        value = self.ps("""
$tmp=Join-Path $FixtureDirectory 'exclusive-fixture';[IO.Directory]::CreateDirectory($tmp)|Out-Null
$first=Reserve-PhaseFiles $tmp 'model' 1 @{}
$duplicate=$false;$concurrent=$false
try{Reserve-PhaseFiles $tmp 'model' 1 @{}|Out-Null}catch{$duplicate=$true}
try{Reserve-PhaseFiles $tmp 'model' 2 @{}|Out-Null}catch{$concurrent=$true}
$marker=[IO.File]::ReadAllText($first.marker,[Text.Encoding]::UTF8)
$first.lock.Dispose();Remove-Item -LiteralPath $first.lock_path
$after=$false;try{Reserve-PhaseFiles $tmp 'model' 1 @{}|Out-Null}catch{$after=$true}
@{duplicate=$duplicate;concurrent=$concurrent;after=$after;marker=$marker}|ConvertTo-Json -Compress
""")
        self.assertTrue(value["duplicate"])
        self.assertTrue(value["concurrent"])
        self.assertTrue(value["after"])
        self.assertTrue(json.loads(value["marker"])["once"])

    def test_script_contains_pinned_readonly_proof_and_bounded_cleanup(self):
        self.assertTrue(SCRIPT.is_file(), "parent-observed production wrapper is absent")
        source = SCRIPT.read_text(encoding="utf-8-sig")
        self.assertIn("bd86e104b72401f2d8d0747175a9f6bb85cdb41b350b97a12111ac70f2cc9c74", source)
        self.assertIn("8b45702f1ceed4b27da70a8a9b10ba1c18a1e5ed4264b8fe983afaa23145c6a5", source)
        self.assertIn("$taskProcess.Kill($true)", source)
        self.assertIn("WaitForExit(5000)", source)
        self.assertIn("FileMode]::CreateNew", source)
        self.assertNotIn("systemctl", source)
        self.assertNotIn("Restart-Service", source)
        self.assertNotIn("cmd /c", source)

    def test_proof_identity_reader_and_material_drift_are_rejected(self):
        value = self.ps("""
$TaskProofDirectory=Join-Path $FixtureDirectory 'proof-fixture';[IO.Directory]::CreateDirectory($TaskProofDirectory)|Out-Null
$material=Join-Path $TaskProofDirectory 'clock-stability-proof.json';$reader=Join-Path $TaskProofDirectory 'clock_stability_proof.py'
[IO.File]::WriteAllText($material,'fixture material',[Text.Encoding]::UTF8)
[IO.File]::WriteAllText($reader,'fixture reader',[Text.Encoding]::UTF8)
$TaskProofSHA=(Get-FileHash -LiteralPath $material -Algorithm SHA256).Hash.ToLowerInvariant()
$TaskProofHelperSHA=(Get-FileHash -LiteralPath $reader -Algorithm SHA256).Hash.ToLowerInvariant()
$good=Get-ClockProofBinding
[IO.File]::WriteAllText($material,'drift',[Text.Encoding]::UTF8)
$materialRejected=$false;try{Get-ClockProofBinding|Out-Null}catch{$materialRejected=$true}
[IO.File]::WriteAllText($material,'fixture material',[Text.Encoding]::UTF8)
[IO.File]::WriteAllText($reader,'drift',[Text.Encoding]::UTF8)
$readerRejected=$false;try{Get-ClockProofBinding|Out-Null}catch{$readerRejected=$true}
@{good=$good;material_rejected=$materialRejected;reader_rejected=$readerRejected}|ConvertTo-Json -Compress
""")
        self.assertTrue(value["good"]["identity_checked"])
        self.assertTrue(value["material_rejected"])
        self.assertTrue(value["reader_rejected"])


class PhaseWrapperStaticContract(unittest.TestCase):
    def test_fixed_production_dispatch_excludes_arbitrary_executable(self):
        source = SCRIPT.read_text(encoding="utf-8-sig")
        self.assertIn("formal_threecase_evaluation.py", source)
        self.assertIn("$TaskAuthorizedExperimentRoot='" + AUTHORIZED + "'", source)
        self.assertIn("$taskInfo.FileName='wsl.exe'", source)
        parameters = source.split("$ErrorActionPreference", 1)[0]
        self.assertNotIn("Executable", parameters)
        self.assertNotIn("ProofPath", parameters)
        self.assertNotIn("Deadline", parameters)

    def test_wrapper_has_no_model_or_build_implementation(self):
        source = SCRIPT.read_text(encoding="utf-8-sig")
        for forbidden in ("DEEPSEEK_API_KEY", "api.deepseek", "dpkg-buildpackage", "docker run", "src.main", "Start-Process"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
