"""Run every case in a RISC-V RPM selection and audit its evidence."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config_utils import load_config
from tools.validation.ten_case_run import (
    PINNED_IMAGE_ID,
    audit_selection,
    load_selection,
    preflight_selection,
    run_selection,
    validate_output_dir,
    _write_json,
    _utc_now,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--case-timeout", type=int, default=18000)
    args = parser.parse_args()
    load_dotenv(PROJECT_ROOT / ".env")
    os.environ["EVIDENT_LOCAL_PROFILE"] = "strict-docker"
    os.environ["EVIDENT_VALIDATOR_BACKEND"] = "docker"
    if not os.getenv("EVIDENT_LOCAL_CONFIG_PATH"):
        parser.error("EVIDENT_LOCAL_CONFIG_PATH must point to the pinned strict RISC-V config")
    if args.case_timeout <= 0:
        parser.error("--case-timeout must be positive")

    try:
        selection = load_selection(args.manifest)
        output_dir = validate_output_dir(args.output_dir, Path(selection["dataset_root"]))
    except Exception as exc:
        parser.error(str(exc))
    output_dir.mkdir(parents=True)
    config_path = Path(os.environ["EVIDENT_LOCAL_CONFIG_PATH"]).resolve(strict=True)
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT,
                                capture_output=True, text=True, timeout=10, check=True).stdout.strip()
    except Exception:
        commit = None
    initial = {
        "status": "preflighting", "started_at": _utc_now(),
        "manifest_sha256": selection["manifest_sha256"], "git_commit": commit,
        "image_id_expected": PINNED_IMAGE_ID, "config_path": str(config_path),
        "cases": {},
    }
    _write_json(output_dir / "run.json", initial)
    preflight = preflight_selection(selection, PROJECT_ROOT, load_config())
    _write_json(output_dir / "preflight.json", preflight)
    if preflight["status"] != "ready":
        initial.update(status="preflight_failed", finished_at=_utc_now(),
                       preflight_status=preflight["status"],
                       reason="Input, model configuration or pinned RISC-V environment preflight failed")
        initial["cases"] = {
            case["directory"]: {"status": "not_attempted", "reason": "Global preflight failed"}
            for case in selection["cases"]
        }
        _write_json(output_dir / "run.json", initial)
        print(json.dumps({"output_dir": str(output_dir), "status": initial["status"],
                          "preflight": preflight["status"]}, ensure_ascii=False))
        return 1

    if args.preflight_only:
        initial.update(status="preflight_passed", finished_at=_utc_now(), preflight_status="ready")
        _write_json(output_dir / "run.json", initial)
        print(json.dumps({"output_dir": str(output_dir), "status": "preflight_passed",
                          "selected": len(selection["cases"])}, ensure_ascii=False))
        return 0

    run = run_selection(selection, output_dir, config_path, args.case_timeout)
    summary = audit_selection(selection, output_dir)
    failures = summary["counts"]["environment_error"] + summary["counts"]["input_error"] + summary["counts"]["timeout"]
    run.update(status="completed" if failures == 0 else "completed_with_errors",
               finished_at=_utc_now(), preflight_status="ready",
               summary_path=str(output_dir / "summary.json"),
               local_verified=summary["local_verified"])
    _write_json(output_dir / "run.json", run)
    print(json.dumps({"output_dir": str(output_dir), "status": run["status"],
                      "summary": summary}, ensure_ascii=False, indent=2))
    return 0 if failures == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
