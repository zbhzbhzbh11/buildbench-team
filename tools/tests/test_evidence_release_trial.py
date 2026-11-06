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
        release.verify_provider_admission(admission, now)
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
            config.update(python={"path": "/usr/bin/python3", "sha256": "a" * 64},
                          authority_root=Path(directory) / "authority", budget_authorization=Path(directory) / "budget.json")
            guest = SimpleNamespace(_verify_interpreter=lambda config: None)
            legacy = SimpleNamespace(_off_peak=lambda now: True)
            money = SimpleNamespace(locked_file=lambda path: nullcontext())
            auth = {"expires_at": "2099-01-01T00:00:00+00:00"}
            with patch.object(release.prior, "frozen_legacy", return_value=(None, guest, legacy, money)), \
                    patch.object(evidence_release_budget, "ReleaseBudget",
                                 side_effect=evidence_release_budget.ReleaseBudgetBlocked("denied")), \
                    patch.object(release, "run_cases") as dispatch:
                self.assertEqual(release.run(config, "c" * 64, auth, {}), 2)
            dispatch.assert_not_called()
            self.assertEqual(release.prior.read(config["output"] / "STOP")["reason"], "release_budget_infrastructure_stop")


if __name__ == "__main__":
    unittest.main()
