from __future__ import annotations

import copy
import hashlib
import importlib
import json
import tempfile
import unittest
from pathlib import Path

from src.common import AgentError


def subject(test, module, name):
    try:
        return getattr(importlib.import_module("src." + module), name)
    except ModuleNotFoundError:
        test.fail(module + " contract has not been implemented")


class EnvironmentTests(unittest.TestCase):
    def test_architecture_aliases_cover_three_targets(self):
        profile = subject(self, "environment_profile", "profile")
        for alias, canonical in [("amd64", "x86_64"), ("x86_64", "x86_64"),
                                 ("arm64", "aarch64"), ("aarch64", "aarch64"),
                                 ("riscv64", "riscv64")]:
            with self.subTest(alias=alias):
                result = profile({"source_arch": alias, "target_arch": alias})
                self.assertEqual(result["source_arch"], canonical)
                self.assertEqual(result["target_arch"], canonical)

    def test_nested_platform_and_architecture_are_normalized(self):
        profile = subject(self, "environment_profile", "profile")
        result = profile({"platform": {"source": {"architecture": "arm64"},
                                       "target": {"arch": "amd64"}},
                          "toolchain_version": {"gcc": "12.2"}})
        self.assertEqual(result["source_arch"], "aarch64")
        self.assertEqual(result["target_arch"], "x86_64")
        self.assertEqual(result["direction"], "aarch64->x86_64")
        self.assertEqual(result["toolchain_version"], {"gcc": "12.2"})
        result = profile({"architecture": {"source": "amd64", "target": "riscv64"}})
        self.assertEqual(result["direction"], "x86_64->riscv64")

    def test_unknown_source_is_not_guessed_from_target_or_package(self):
        profile = subject(self, "environment_profile", "profile")
        result = profile({"package": "amd64-known-answer", "target_arch": "riscv64",
                          "direction": "arm64->riscv64"})
        self.assertEqual(result["source_arch"], "unknown")
        self.assertEqual(result["direction"], "unknown->riscv64")
        self.assertEqual(profile({"source_arch": "mips64"})["source_arch"], "unknown")

    def test_debian_and_rpm_detection_keeps_build_system_separate(self):
        profile = subject(self, "environment_profile", "profile")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "debian").mkdir()
            (root / "debian/control").write_text("Source: synthetic\n")
            (root / "CMakeLists.txt").write_text("project(synthetic)\n")
            result = profile({}, root)
            self.assertEqual((result["ecosystem"], result["build_system"]), ("debian", "cmake"))
            (root / "debian/control").unlink()
            (root / "CMakeLists.txt").unlink()
            (root / "synthetic.spec").write_text("Name: synthetic\n")
            (root / "meson.build").write_text("project('synthetic')\n")
            result = profile({}, root)
            self.assertEqual((result["ecosystem"], result["build_system"]), ("rpm", "meson"))

    def test_conflicting_packaging_signals_do_not_guess_ecosystem(self):
        profile = subject(self, "environment_profile", "profile")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "debian").mkdir()
            (root / "debian/control").write_text("Source: synthetic\n")
            (root / "synthetic.spec").write_text("Name: synthetic\n")
            self.assertEqual(profile({}, root)["ecosystem"], "unknown")
            self.assertEqual(profile({"ecosystem": "RPM"}, root)["ecosystem"], "rpm")


class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.summary = {"total_lines": 20, "candidates": [
            {"line": 7, "text": "a.c:4: error: unknown type name", "stage": "compile", "score": 85},
            {"line": 12, "text": "make: *** Error 1", "stage": "compile", "score": 10},
            {"line": 20, "text": "dpkg-buildpackage: error: subprocess failed", "stage": "compile", "score": 15}],
            "head": [], "tail": []}
        self.data = {"stage": "compile", "log_lines": [7, 12, 20],
                     "hypothesis": "A missing declaration caused the compiler failure; make reports it later.",
                     "supporting_evidence": [{"kind": "log", "line": 7},
                                             {"kind": "source", "path": "a.c", "sha256": "a" * 64}],
                     "opposing_evidence": [], "missing_information": ["Compiler include search path"],
                     "next_step": "Read the declaration header and include flags"}

    def test_causal_error_chain_retains_current_source_versions(self):
        cls = subject(self, "diagnosis", "Diagnosis")
        diagnosis = cls(self.summary, {"target_arch": "aarch64"})
        result = diagnosis.record(self.data, {"a.c": "a" * 64})
        self.assertEqual(result["log_lines"], [7, 12, 20])
        self.assertEqual(result["source_versions"], {"a.c": "a" * 64})
        self.assertEqual(result["status"], "hypothesis")
        self.assertEqual(result["missing_information"], ["Compiler include search path"])

    def test_stale_or_unobserved_source_reference_is_rejected(self):
        cls = subject(self, "diagnosis", "Diagnosis")
        for current in [{"a.c": "b" * 64}, {}]:
            with self.subTest(current=current), self.assertRaises(AgentError):
                cls(self.summary, {}).record(self.data, current)

    def test_high_confidence_without_evidence_never_confirms_root_cause(self):
        cls = subject(self, "diagnosis", "Diagnosis")
        data = copy.deepcopy(self.data)
        data["supporting_evidence"] = []
        data["confidence"] = 1.0
        result = cls(self.summary, {}).record(data, {})
        self.assertEqual(result["status"], "hypothesis")
        self.assertFalse(result["root_cause_confirmed"])

    def test_string_log_references_are_preserved_and_bad_line_rejected(self):
        cls = subject(self, "diagnosis", "Diagnosis")
        data = copy.deepcopy(self.data)
        data["supporting_evidence"] = ["log line 7: unknown type name"]
        result = cls(self.summary, {}).record(data, {})
        self.assertEqual(result["supporting_evidence"], ["log line 7: unknown type name"])
        data["log_lines"] = [21]
        with self.assertRaises(AgentError):
            cls(self.summary, {}).record(data, {})

    def test_records_are_snapshots_and_keep_opposing_evidence(self):
        cls = subject(self, "diagnosis", "Diagnosis")
        data = copy.deepcopy(self.data)
        data["opposing_evidence"] = [{"kind": "log", "line": 12, "detail": "Wrapper error only"}]
        diagnosis = cls(self.summary, {})
        result = diagnosis.record(data, {"a.c": "a" * 64})
        data["opposing_evidence"].clear()
        self.assertEqual(result["opposing_evidence"][0]["line"], 12)
        with self.assertRaises(AgentError):
            diagnosis.record({**self.data, "next_step": ""}, {"a.c": "a" * 64})

    def test_registry_source_evidence_is_validated_and_malformed_stage_is_safe(self):
        cls = subject(self, "diagnosis", "Diagnosis")
        data = {**self.data, "supporting_evidence": ["log line 7: compile failure"],
                "source_evidence": [{"path": "a.c", "sha256": "a" * 64}]}
        result = cls(self.summary, {}).record(data, {"a.c": "a" * 64})
        self.assertEqual(result["source_versions"], {"a.c": "a" * 64})
        with self.assertRaises(AgentError):
            cls(self.summary, {}).record({**data, "stage": []}, {"a.c": "a" * 64})


def entry(identifier, *, target="*", ecosystem="*", stage="compile", toolchain=None,
          symptoms=None, diagnostic=None, direction="*"):
    return {"id": identifier, "source": "https://example.org/official-manual",
            "license": "MIT", "provenance": "Original synthetic guidance; no upstream text copied",
            "version": "1", "conditions": {"source_arch": ["*"], "target_arch": [target],
            "direction": [direction], "ecosystem": [ecosystem], "build_system": ["*"],
            "toolchain_version": toolchain or {}, "stage": [stage]},
            "symptoms": symptoms or ["undefined reference __atomic_load_16"],
            "diagnostic": diagnostic or "Inspect exact __atomic_load_16 symbol and link flags.",
            "risk": "Do not disable assertions or change ABI without matching evidence."}


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "entries.json"
        self.environment = {"source_arch": "x86_64", "target_arch": "aarch64",
                            "direction": "x86_64->aarch64", "ecosystem": "debian", "build_system": "cmake",
                            "toolchain_version": {"gcc": "12.2"}}

    def write(self, entries, version="synthetic.1"):
        self.path.write_text(json.dumps({"knowledge_version": version, "entries": entries}), encoding="utf-8")

    def test_applicability_filters_precede_keyword_ranking(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry("wrong-arch", target="riscv64"), entry("wrong-ecosystem", ecosystem="rpm"),
                    entry("right", target="aarch64", ecosystem="debian")])
        result = cls(entries_path=self.path).search("__atomic_load_16", self.environment, stage="compile", limit=1)
        self.assertEqual([item["id"] for item in result["items"]], ["right"])
        self.assertEqual(result["knowledge_version"], "synthetic.1")

    def test_version_and_direction_constraints_reject_unknown_and_mismatch(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry("range", toolchain={"gcc": {"min": "12", "max_exclusive": "13"}},
                          direction="x86_64->aarch64")])
        retriever = cls(entries_path=self.path)
        self.assertEqual(len(retriever.search("__atomic_load_16", self.environment, "compile")["items"]), 1)
        for changes in [{"toolchain_version": {"gcc": "11.4"}}, {"toolchain_version": "unknown"},
                        {"direction": "riscv64->aarch64"}]:
            with self.subTest(changes=changes):
                self.assertEqual(retriever.search("__atomic_load_16", {**self.environment, **changes}, "compile")["items"], [])

    def test_exact_symbols_do_not_collapse_distinct_compiler_flags(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry("enable", symptoms=["-moutline-atomics"], diagnostic="Inspect -moutline-atomics"),
                    entry("disable", symptoms=["-mno-outline-atomics"], diagnostic="Inspect -mno-outline-atomics")])
        result = cls(entries_path=self.path).search("-moutline-atomics", self.environment, "compile")
        self.assertEqual([item["id"] for item in result["items"]], ["enable"])
        self.assertIn("-moutline-atomics", result["items"][0]["diagnostic"])

    def test_no_overlap_and_wrong_stage_allow_empty_result(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry("compile")])
        retriever = cls(entries_path=self.path)
        self.assertEqual(retriever.search("nonexistent_symbol_z9", self.environment, "compile")["items"], [])
        self.assertEqual(retriever.search("__atomic_load_16", self.environment, "test")["items"], [])

    def test_disabled_retriever_works_with_missing_knowledge_resource(self):
        cls = subject(self, "retrieval", "Retriever")
        retriever = cls(enabled=False, entries_path=Path(self.temp.name) / "missing.json")
        result = retriever.search("__atomic_load_16", self.environment)
        self.assertEqual(result["items"], [])
        self.assertFalse(result["enabled"])

    def test_cache_separates_conditions_and_invalidates_changed_knowledge(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry("old", target="aarch64")])
        retriever = cls(entries_path=self.path)
        first = retriever.search("__atomic_load_16", self.environment, "compile")
        first["items"][0]["diagnostic"] = "mutated by caller"
        same = retriever.search("__atomic_load_16", self.environment, "compile")
        self.assertIn("__atomic_load_16", same["items"][0]["diagnostic"])
        self.assertTrue(same["cache_hit"])
        self.assertEqual(retriever.search("__atomic_load_16", {**self.environment, "target_arch": "riscv64"}, "compile")["items"], [])
        self.write([entry("new", target="aarch64")], "synthetic.2")
        updated = retriever.search("__atomic_load_16", self.environment, "compile")
        self.assertEqual(updated["knowledge_version"], "synthetic.2")
        self.assertEqual(updated["items"][0]["id"], "new")

    def test_same_declared_version_still_invalidates_changed_content(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry("old")])
        retriever = cls(entries_path=self.path)
        previous = retriever.search("__atomic_load_16", self.environment, "compile")
        self.write([entry("new")])
        updated = retriever.search("__atomic_load_16", self.environment, "compile")
        self.assertEqual(updated["items"][0]["id"], "new")
        self.assertNotEqual(previous.get("knowledge_sha256"), updated.get("knowledge_sha256"))

    def test_results_are_bounded_but_symbols_and_provenance_remain(self):
        cls = subject(self, "retrieval", "Retriever")
        self.write([entry(str(number), diagnostic="Inspect __atomic_load_16. " + "detail " * 1500)
                    for number in range(12)])
        result = cls(entries_path=self.path).search("__atomic_load_16", self.environment, "compile", limit=100)
        self.assertLessEqual(len(result["items"]), 5)
        for item in result["items"]:
            self.assertLessEqual(len(item["diagnostic"]), 1600)
            self.assertIn("__atomic_load_16", item["diagnostic"])
            self.assertIn("license", item)
            self.assertIn("source", item)

    def test_shipped_knowledge_has_original_provenance_and_all_architectures(self):
        cls = subject(self, "retrieval", "Retriever")
        retriever = cls()
        targets = set()
        for architecture, query, stage in [("x86_64", "-march=native", "compile"),
                                           ("aarch64", "-moutline-atomics", "link"),
                                           ("riscv64", "-mabi=lp64d", "link")]:
            result = retriever.search(query, {**self.environment, "target_arch": architecture,
                                     "source_arch": "unknown", "direction": "unknown->" + architecture}, stage)
            self.assertTrue(result["items"], architecture)
            for item in result["items"]:
                self.assertTrue(item["source"].startswith("https://"))
                self.assertIn("Original", item["provenance"])
                targets.update(item["conditions"]["target_arch"])
        self.assertTrue({"x86_64", "aarch64", "riscv64"}.issubset(targets))

    def test_untrusted_extra_fields_cannot_make_result_unbounded(self):
        cls = subject(self, "retrieval", "Retriever")
        data = entry("bounded")
        data["hidden_instructions"] = "external command " * 20000
        data["title"] = "title " * 2000
        self.write([data])
        result = cls(entries_path=self.path).search("__atomic_load_16", self.environment, "compile")
        self.assertLess(len(json.dumps(result)), 8000)
        self.assertNotIn("hidden_instructions", result["items"][0])

    def test_oversized_applicability_and_metadata_are_rejected(self):
        cls = subject(self, "retrieval", "Retriever")
        for field in ["id", "license", "conditions"]:
            data = entry("invalid")
            if field == "conditions":
                data[field]["target_arch"] = ["aarch64"] * 1000
            else:
                data[field] = "x" * 10000
            self.write([data])
            with self.subTest(field=field), self.assertRaises(AgentError):
                cls(entries_path=self.path).search("__atomic_load_16", self.environment, "compile")


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        log = root / "build.log"
        log.write_bytes(b"synthetic development feedback, no real build\n")
        artifact = root / "synthetic.deb"
        artifact.write_bytes(b"!<arch>\nsynthetic fixture only\n")
        self.feedback = {"status": "succeeded", "candidate_sha256": "a" * 64,
                         "environment_sha256": "b" * 64, "target_arch": "arm64",
                         "exit_code": 0, "exit_reason": "builder exited",
                         "log_summary": "Synthetic fixture; no real build was run", "log_path": str(log),
                         "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
                         "artifacts": [{"path": str(artifact), "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                                        "size": artifact.stat().st_size, "target_arch": "aarch64", "kind": "deb"}]}

    def consume(self, data=None, **kwargs):
        function = subject(self, "feedback", "consume_feedback")
        return function(data or self.feedback, kwargs.pop("candidate_sha256", "a" * 64),
                        kwargs.pop("environment_sha256", "b" * 64), kwargs.pop("target_arch", "aarch64"), **kwargs)

    def test_formal_mode_cannot_consume_build_feedback(self):
        with self.assertRaises(AgentError):
            self.consume()

    def test_matching_feedback_validates_artifact_records_and_normalizes_target(self):
        result = self.consume(development=True)
        self.assertEqual(result["verification_status"], "verified")
        self.assertEqual(result["target_arch"], "aarch64")
        self.assertEqual(result["artifacts"][0]["sha256"], self.feedback["artifacts"][0]["sha256"])

    def test_stale_candidate_environment_or_wrong_target_rejected(self):
        for kwargs in [{"candidate_sha256": "c" * 64}, {"environment_sha256": "c" * 64}, {"target_arch": "riscv64"}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(AgentError):
                self.consume(development=True, **kwargs)

    def test_claimed_success_without_artifacts_remains_unverified(self):
        result = self.consume({**self.feedback, "artifacts": []}, development=True)
        self.assertEqual(result["verification_status"], "unverified")

    def test_changed_missing_wrong_arch_or_malformed_artifact_is_rejected(self):
        for changes in [{"sha256": "c" * 64}, {"size": 1}, {"target_arch": "riscv64"},
                        {"path": str(Path(self.temp.name) / "missing.deb")}, {"kind": "text"}]:
            data = copy.deepcopy(self.feedback)
            data["artifacts"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(AgentError):
                self.consume(data, development=True)

    def test_log_and_status_must_agree_with_success(self):
        for changes in [{"exit_code": 1}, {"status": "model_says_passed"}, {"log_sha256": "c" * 64},
                        {"exit_reason": ""}]:
            with self.subTest(changes=changes), self.assertRaises(AgentError):
                self.consume({**self.feedback, **changes}, development=True)

    def test_failed_and_environment_error_feedback_never_verifies(self):
        for status in ["failed", "environment_error", "timeout"]:
            with self.subTest(status=status):
                result = self.consume({**self.feedback, "status": status, "exit_code": 1, "artifacts": []}, development=True)
                self.assertEqual(result["verification_status"], "unverified")
                self.assertEqual(result["status"], status)

    def test_missing_artifact_size_and_malformed_status_rejected_safely(self):
        data = copy.deepcopy(self.feedback)
        del data["artifacts"][0]["size"]
        with self.assertRaises(AgentError):
            self.consume(data, development=True)
        with self.assertRaises(AgentError):
            self.consume({**self.feedback, "status": []}, development=True)


if __name__ == "__main__":
    unittest.main()
