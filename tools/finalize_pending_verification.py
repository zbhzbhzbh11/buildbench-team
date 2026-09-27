"""Audit-only recovery of a completed build whose artifact checker lacked /tmp."""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

from tools.iteration_controller import LoopConfig, AGENT
from tools.build_backend import DockerDebianBackend
from src.common import AgentError, digest, strict_json, write_json
from src.policy_guard import no_links


OLD = b'"--security-opt", "no-new-privileges", "--mount",\n'
NEW = b'"--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m", "--mount",\n'


def only_artifact_tmpfs_change(before, after):
    return before.count(OLD) == 1 and before.replace(OLD, NEW) == after


def recover(directory, profile, frozen):
    directory, profile, frozen = map(no_links, (directory, profile, frozen))
    current = AGENT.parent
    if not only_artifact_tmpfs_change((frozen / "tools/build_backend.py").read_bytes(),
                                      (current / "tools/build_backend.py").read_bytes()):
        raise AgentError("Recovery permits only the audited artifact-checker tmpfs change")
    if (frozen / "tools/iteration_controller.py").read_bytes() != (current / "tools/iteration_controller.py").read_bytes():
        raise AgentError("Frozen iteration controller differs")
    def sources(root):
        return {str(p.relative_to(root)): digest(p.read_bytes()) for p in root.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts}
    if sources(frozen / "agent/src") != sources(AGENT / "src"):
        raise AgentError("Repair Agent changed; do not upgrade verification of this run")
    loaded = strict_json((directory / "state.json").read_text(encoding="utf-8"))
    if loaded.get("outcome") != "validation_pending" or not loaded.get("active"):
        raise AgentError("Only an explicit pending build may be reconciled")
    spec = importlib.util.spec_from_file_location("frozen_iteration", frozen / "tools/iteration_controller.py")
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve their declaring module through sys.modules.
    import sys
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if module.implementation_digest() != loaded["implementation_sha256"]:
        raise AgentError("Frozen implementation no longer matches original run")
    backend = DockerDebianBackend(profile)
    def prohibit_model(*args, **kwargs):
        raise AgentError("Verification recovery must never call a model")
    engine = module.IterationController(directory, backend, prohibit_model, LoopConfig(**loaded["config"]))
    engine.resume()  # Preserve ALL original identity, source, environment and budget checks.
    active = engine.state["active"]
    info = backend._inspect(active["request"]["task_id"])
    if (not info or info["State"].get("Running") or info["State"].get("ExitCode") != 0 or
            info["State"].get("OOMKilled") or info.get("Image") != engine.state["environment"]["image_id"]):
        raise AgentError("Only an already completed, matching, exit-zero build may be reconciled")
    audit_path = directory / "artifact-verification-recovery.json"
    if audit_path.exists():
        raise AgentError("Recovery audit already exists; inspect it instead of overwriting")
    write_json(audit_path, {"kind": "artifact-checker-tmpfs-only", "frozen_implementation": str(frozen),
        "original_implementation_sha256": loaded["implementation_sha256"],
        "new_checker_sha256": digest((current / "tools/build_backend.py").read_bytes()),
        "task_id": active["request"]["task_id"], "candidate_sha256": active["request"]["candidate_sha256"],
        "new_model_calls": 0, "new_build_submissions": 0, "official_score": False})
    result = backend.query(active["request"], engine.child(active["directory"]))
    report = engine.accept_build(result)
    if report is None:
        raise AgentError("Verification recovery cannot start another repair round")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--build-profile", type=Path, required=True)
    parser.add_argument("--frozen-implementation", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = recover(args.run_dir, args.build_profile, args.frozen_implementation)
        print(report["outcome"] + ": " + report["reason"])
        return 0 if report["outcome"] == "verified_success" else 2
    except (AgentError, OSError, KeyError, ValueError, TypeError) as exc:
        print(str(exc) if isinstance(exc, AgentError) else "Verification recovery failed; no model or rebuild attempted")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
