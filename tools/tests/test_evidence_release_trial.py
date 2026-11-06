import hashlib
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import evidence_release_budget, evidence_release_trial as release


class ReleaseTrialTests(unittest.TestCase):
    @staticmethod
    def official_candidate(folder, *, version="0.6.1+diag.1", module="src.release_061"):
        path = folder / "candidate.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr("agent.yaml", 'agent:\n  version: "' + version + '"\nentrypoint:\n'
                             '  - "python"\n  - "-m"\n  - "' + module + '"\nprotocol:\n  version: "0.1"\n')
            archive.writestr("src/main.py", "pass\n")
            archive.writestr(module.replace(".", "/") + ".py", "pass\n")
        return {**release.prior.ref(path), "commit": "a" * 40, "version": version,
                "entrypoint": ["python", "-m", module]}

    @staticmethod
    def own_smoke(folder, package, *, terminal_result="已通过", last_stage="已通过", log_same=True):
        submission = "20261106T131548Z-d933fc5f"
        raw_page = folder / "official-page.txt"
        raw_page.write_text(
            f'  - row "{terminal_result} {submission} my-agent v{package["version"]} 2026 '
            f'SHA {package["sha256"][:12]}… 新版冒烟通过 1/1 冒烟测试阶段":\n'
            '    - term: 模型接入\n    - definition:\n      - generic: 已通过\n'
            '    - term: Agent 执行\n    - definition:\n      - generic: 已通过\n'
            f'    - term: 最终构建验证\n    - definition:\n      - generic: {last_stage}\n',
            encoding="utf-8",
        )
        raw_log = folder / "official-summary.log"
        log_id = submission if log_same else "20261106T101002Z-9c0f96ec"
        raw_log.write_text(f'Final validation succeeded\nResult: /hosted-{log_id}-abc/cases/hello/build-result.json\n'
                           '[1/1] hello succeeded\nPassed: 1/1\n', encoding="utf-8")
        upload = folder / "official-upload.json"
        release.prior.write(upload, {"schema": "buildbench-diagnostic-official-upload-receipt-v1",
                            "submission_id": submission, "official_static": "valid",
                            "version": package["version"], "source_commit": package["commit"],
                            "zip_sha256": package["sha256"], "zip_bytes": package["bytes"],
                            "observed_prefix": package["sha256"][:12]})
        receipt = folder / "own-smoke.json"
        release.prior.write(receipt, {"schema": "evidence-release-own-smoke-v1", "scope": release.SCOPE,
                            "submission_id": submission, "completed_at_utc": "2026-11-06T14:00:00+00:00",
                            "version": package["version"], "commit": package["commit"],
                            "zip_sha256": package["sha256"], "zip_bytes": package["bytes"],
                            "entrypoint": package["entrypoint"], "case_id": "hello", "passed": 1, "total": 1,
                            "model_integration": "passed", "agent_execution": "passed",
                            "independent_validation": "passed", "upload_receipt": release.prior.ref(upload),
                            "terminal_page": release.prior.ref(raw_page),
                            "terminal_log": release.prior.ref(raw_log)})
        return release.prior.ref(receipt), submission

    def test_later_exact_package_and_own_pass_can_be_rebound(self):
        now = datetime(2026, 11, 6, 15, tzinfo=timezone.utc)
        for version, module in (("0.6.1+diag.1", "src.release_061"), ("0.6.2", "src.release_062")):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                package = self.official_candidate(folder, version=version, module=module)
                self.assertEqual(release.verify_package(package, live=True), folder / "candidate.zip")
                receipt, submission = self.own_smoke(folder, package)
                self.assertEqual(release.verify_official_own_smoke(package, receipt, now), submission)
                for change in ({"version": "0.6.1"}, {"entrypoint": ["python", "-m", "src.release_wrong"]},
                               {"sha256": release.OFFICIAL_ZIP_SHA}):
                    with self.assertRaises(release.prior.StageUncertain):
                        release.verify_package({**package, **change}, live=True)

    def test_own_smoke_rejects_failed_stage_and_other_submission_log(self):
        now = datetime(2026, 11, 6, 15, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            package = self.official_candidate(folder)
            for change in ({"terminal_result": "失败"}, {"last_stage": "失败"}, {"log_same": False}):
                receipt, _ = self.own_smoke(folder, package, **change)
                with self.assertRaisesRegex(release.prior.StageUncertain, "official_own_smoke"):
                    release.verify_official_own_smoke(package, receipt, now)

    def test_live_execution_auth_binds_candidate_official_pass_and_budget_v2(self):
        now = datetime(2026, 11, 6, 15, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            package = self.official_candidate(folder)
            receipt, submission = self.own_smoke(folder, package)
            budget = folder / "budget.json"
            release.prior.write(budget, {"schema": "evidence-release-budget-authorization-v2"})
            budget_ref = release.prior.ref(budget)
            config = {"schema": "evidence-release-trial-config-v2", "execution_enabled": True,
                      "official_package": package, "official_own_smoke": receipt,
                      "official_submission_id": submission, "budget_authorization_ref": budget_ref}
            freeze = "d" * 64
            auth = {"schema": "evidence-release-trial-execution-authorization-v2",
                    "scope": release.SCOPE, "config_sha256": freeze, "explicit_human_start": True,
                    "website_write": False, "peak_allowed": False, "max_new_cny": 5, "max_combined_cny": 120,
                    "max_cases": 5, "max_new_builds": 5, "official_package_sha256": package["sha256"],
                    "official_own_smoke_sha256": receipt["sha256"], "official_submission_id": submission,
                    "budget_authorization_sha256": budget_ref["sha256"], "issued_at": "2026-11-06T14:30:00+00:00",
                    "expires_at": "2026-11-06T16:00:00+00:00"}
            path = folder / "authorized.json"
            release.prior.write(path, auth)
            self.assertEqual(release.authorize(config, freeze, path, now), auth)
            for override in ({"schema": None}, {"execution_enabled": False}):
                with self.assertRaisesRegex(release.prior.StageUncertain, "authorization_not_bound"):
                    release.authorize({**config, **override}, freeze, path, now)
            for field in ("official_package_sha256", "official_own_smoke_sha256", "official_submission_id",
                          "budget_authorization_sha256"):
                release.prior.write(path, {**auth, field: "another identity"})
                with self.assertRaisesRegex(release.prior.StageUncertain, "authorization_not_bound"):
                    release.authorize(config, freeze, path, now)
            release.prior.write(budget, {"schema": "evidence-release-budget-authorization-v1"})
            budget_ref = release.prior.ref(budget)
            release.prior.write(path, {**auth, "budget_authorization_sha256": budget_ref["sha256"]})
            with self.assertRaisesRegex(release.prior.StageUncertain, "release_budget_authorization_v2_required"):
                release.authorize({**config, "budget_authorization_ref": budget_ref}, freeze, path, now)

    def test_frozen_cohort_fields_cannot_be_replaced_by_release_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            release.prior.write(path, {"schema": "evidence-release-trial-config-v2", "scope": release.SCOPE,
                                      "execution_enabled": True, "cases": [], "limits": {}})
            with self.assertRaisesRegex(release.prior.StageUncertain, "release_config_fields_changed"):
                release.load_config(path)

    def test_stop_distinguishes_regression_infrastructure_and_known_failure(self):
        successful = release.CASES[2]
        mechanism = release.CASES[0]
        self.assertEqual(release.stop_reason(successful, "no_fix"), "historical_success_regression")
        self.assertEqual(release.stop_reason(successful, "failed"), "historical_success_regression")
        self.assertEqual(release.stop_reason(mechanism, "blocked"), "blocked")
        self.assertEqual(release.stop_reason(successful, "unverified"), "unverified")
        self.assertIsNone(release.stop_reason(mechanism, "failed"))
        self.assertIsNone(release.stop_reason(successful, "success"))

    def test_manifest_requires_exact_release_entrypoint(self):
        self.assertEqual(release.manifest_entrypoint(
            b'agent:\n  version: "0.6.1"\nentrypoint:\n  - "python"\n  - "-m"\n'
            b'  - "src.release_061"\nprotocol:\n  version: "0.1"\n'), release.ENTRYPOINT)
        for manifest in (b'entrypoint:\n  - "python"\n  - "-m"\n  - "src.main"\n',
                         b'entrypoint:\n  - "python"\n  - "-m"\n  - "src.release_061"\n  - "--other"\n'):
            with self.assertRaises(release.prior.StageUncertain):
                release.manifest_entrypoint(manifest)

    def test_release_zip_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "agent.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("../escape.py", "pass\n")
            with self.assertRaisesRegex(release.prior.StageUncertain, "unsafe_release_zip_member"):
                release.verify_package(release.prior.ref(path))

    def test_source_identity_includes_dsc_and_every_source_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "source.dsc"
            path.write_bytes(b"dsc")
            companion = path.with_name("source.tar.xz")
            companion.write_bytes(b"tar")
            digest = lambda data: hashlib.sha256(data).hexdigest()
            export = {
                "source_tree_sha256": "a" * 64,
                "source_package": {"delivery": {
                    "dsc": str(path), "dsc_sha256": digest(b"dsc"), "candidate_hash": "a" * 64,
                    "source_files": [{"name": companion.name, "bytes": 3, "sha256": digest(b"tar")}],
                }},
            }
            self.assertEqual(len(release.source_identity(export, Path(folder))), 2)
            companion.write_bytes(b"bad")
            with self.assertRaisesRegex(release.prior.StageUncertain, "source_file_identity_changed"):
                release.source_identity(export, Path(folder))

    def test_provider_admission_must_be_recent_and_cover_one_reservation(self):
        now = datetime(2026, 11, 6, 16, tzinfo=timezone.utc)
        admission = {"schema": "evidence-release-provider-admission-v1", "scope": release.SCOPE,
                     "provider": "deepseek", "observed_at_utc": "2026-11-06T15:59:00+00:00",
                     "models_http_status": 200, "balance_http_status": 200, "model_requests": 0,
                     "model": release.prior.MODEL, "model_version": release.prior.BACKEND,
                     "exact_alias_listed": True, "account_available": True, "currency": "CNY",
                     "balance_cny": "3.0", "offpeak_only": True}
        with tempfile.TemporaryDirectory() as directory:
            origin = Path(directory) / "provider-readback.json"
            rates = ["0.02", "1", "4"]
            url = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
            account = "b" * 64
            expiry = "2026-11-06T17:00:00+00:00"
            release.prior.write(origin, {**admission, "schema": "evidence-release-provider-readback-v2",
                                         "methods": ["GET"], "account_identity_sha256": account,
                                         "published_model_version": release.prior.BACKEND, "pricing_url": url,
                                         "pricing_valid_until": expiry, "valley_rates_per_million_cny": rates})
            admission.update(origin=release.prior.ref(origin), pricing_url=url,
                             valley_rates_per_million_cny=rates, account_identity_sha256=account)
            self.assertEqual(release.verify_provider_admission(admission, now), datetime.fromisoformat(expiry))
            with self.assertRaisesRegex(release.prior.StageUncertain, "readback_changed"):
                release.verify_provider_admission({**admission, "account_identity_sha256": "c" * 64}, now)
        with self.assertRaisesRegex(release.prior.StageUncertain, "admission_stale"):
            release.verify_provider_admission({**admission, "observed_at_utc": "2026-11-06T13:00:00+00:00"}, now)
        with self.assertRaisesRegex(release.prior.StageUncertain, "balance_insufficient"):
            release.verify_provider_admission({**admission, "balance_cny": "2.0"}, now)

    @staticmethod
    def cohort(output):
        return {"output": Path(output), "official_package": {"sha256": "a" * 64},
                "cases": [{"case_id": cid, "validation": {"profile": cid},
                           **{key: {"sha256": "b" * 64} for key in ("source", "log", "metadata")}}
                          for cid in release.CASES]}

    def test_regression_stops_before_later_cases_or_a_build(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.cohort(directory)
            proxy = SimpleNamespace(summary=lambda: {"halted": False})
            generated = [{"outcome": outcome, "evidence": []} for outcome in ("failed", "no_fix", "no_fix")]
            with patch.object(release, "run_agent", side_effect=generated) as launch, \
                    patch.object(release.prior, "validate_candidate") as build:
                code = release.run_cases(config, "c" * 64, {}, None, None, proxy, lambda: None)
            self.assertEqual(code, 2)
            self.assertEqual(launch.call_count, 3)
            build.assert_not_called()
            stop = release.prior.read(config["output"] / "STOP")
            self.assertEqual(stop["case_id"], release.CASES[2])
            self.assertEqual(stop["reason"], "historical_success_regression")

    def test_stage_bindings_prevent_a_second_launch_or_build(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.cohort(directory)
            proxy = SimpleNamespace(summary=lambda: {"halted": False})
            candidate = {"outcome": "candidate", "export": {"source_tree_sha256": "a" * 64}, "evidence": []}
            with patch.object(release, "run_agent", return_value=candidate) as launch, \
                    patch.object(release.prior, "validate_candidate",
                                 return_value={"outcome": "success", "evidence": []}) as build:
                for _ in range(2):
                    self.assertEqual(release.run_cases(config, "c" * 64, {}, None, None, proxy, lambda: None), 0)
            self.assertEqual(launch.call_count, 5)
            self.assertEqual(build.call_count, 5)

    def test_budget_rejection_records_stop_before_any_case(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.cohort(directory)
            provider = Path(directory) / "provider.json"
            release.prior.write(provider, {})
            config.update(python={"path": "/usr/bin/python3", "sha256": "a" * 64},
                          authority_root=Path(directory) / "authority", budget_authorization=Path(directory) / "budget.json",
                          provider_admission=release.prior.ref(provider))
            guest = SimpleNamespace(_verify_interpreter=lambda config: None)
            legacy = SimpleNamespace(_off_peak=lambda now: True)
            money = SimpleNamespace(locked_file=lambda path: nullcontext())
            auth = {"expires_at": "2099-01-01T00:00:00+00:00"}
            with patch.object(release.prior, "frozen_legacy", return_value=(None, guest, legacy, money)), \
                    patch.object(release, "verify_provider_admission", return_value=datetime(2099, 1, 1, tzinfo=timezone.utc)), \
                    patch.object(evidence_release_budget, "ReleaseBudget",
                                 side_effect=evidence_release_budget.ReleaseBudgetBlocked("denied")), \
                    patch.object(release, "run_cases") as dispatch:
                self.assertEqual(release.run(config, "c" * 64, auth, {}), 2)
            dispatch.assert_not_called()
            self.assertEqual(release.prior.read(config["output"] / "STOP")["reason"], "release_budget_infrastructure_stop")


if __name__ == "__main__":
    unittest.main()
