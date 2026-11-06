"""Single-pass, serial H/A/D research runner for the frozen evidence selector."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import importlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile


SCOPE = "evidence-decision-real-had-20261106"
COMMITS = {
    "H": "37c306b11f87071e0bafb63a1b6ec446865cbdb9",
    "AD": "5aa6a48d004d97d2f1919ad6605c275370f6171e",
}
PACKAGE_SHA = {
    "H": "b919fc08590fbc63a97c5212835a22fb044732e64848dd9917e02c07fa081452",
    "AD": "a5cb068da3b306ac47349ad0289f6f55d7e311a2ba393ee2ceca640679fe0133",
}
LIMITS = {
    "BB_AGENT_MAX_SECONDS": "1200",
    "BB_AGENT_MODEL_TIMEOUT": "600",
    "BB_AGENT_MAX_OUTPUT": "16000",
    "BB_AGENT_MAX_ATTEMPTS": "30",
    "BB_AGENT_TOKEN_LIMIT": "480000",
    "BB_AGENT_CONTEXT_BYTES": "120000",
}
MODEL = "deepseek-flash"
BACKEND = "DeepSeek-V4.1-Flash-1017"
HEX = re.compile(r"[a-f0-9]{64}")
CASE_ID = re.compile(r"[A-Za-z0-9-]{1,159}")


class StageUncertain(RuntimeError):
    """An already-started operation must be observed or reconciled manually."""


def require(condition, message):
    if not condition:
        raise StageUncertain(message)


def ordered_arms(index):
    return ("HAD", "ADH", "DHA")[index % 3]


def verdict(outcomes):
    if outcomes.get("D") in {"failed", "no_fix"} and any(outcomes.get(k) == "success" for k in ("H", "A")):
        return "regression"
    if set(outcomes) != {"H", "A", "D"}:
        return "pending"
    if any(value in {"blocked", "unverified"} for value in outcomes.values()):
        return "blocked"
    return "complete"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def path_of(value):
    if os.name == "posix" and re.match(r"^[A-Za-z]:[/\\]", str(value)):
        windows = PureWindowsPath(value)
        return Path("/mnt") / windows.drive[0].lower() / Path(*windows.parts[1:])
    return Path(value)


def plain(value):
    path = path_of(value)
    require(path.is_absolute() and ".." not in path.parts, "nonabsolute_or_traversal_path")
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
                "symlink_or_reparse_path")
    return path


def read(path):
    return json.loads(plain(path).read_text(encoding="utf-8-sig"))


def ref(path):
    path = plain(path)
    require(path.is_file(), "evidence_file_missing")
    with path.open("rb") as stream:
        return {"path": str(path), "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
                "bytes": path.stat().st_size}


def verify_ref(item, parent=None):
    path = plain(item["path"])
    require(parent is None or path.is_relative_to(parent), "evidence_outside_its_stage")
    require(path.is_file(), "evidence_file_missing")
    measured = ref(path)
    require(measured["sha256"] == item["sha256"] and
            ("bytes" not in item or measured["bytes"] == item["bytes"]), "evidence_fingerprint_changed")
    return path


def write(path, value, exclusive=False):
    path = plain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if exclusive:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        tmp = path
    else:
        fd, name = tempfile.mkstemp(dir=path.parent)
        tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        if not exclusive:
            os.replace(tmp, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if not exclusive:
            tmp.unlink(missing_ok=True)


def stage_once(folder, name, binding, launch):
    """Durable intent first, and a lost receipt never means it is safe to relaunch."""
    folder = plain(folder)
    intent = folder / (name + "-intent.json")
    receipt = folder / (name + "-receipt.json")
    if intent.exists():
        require(read(intent) == binding, "persisted_stage_binding_changed")
        require(receipt.is_file(), "started_stage_outcome_unknown:" + name)
        saved = read(receipt)
        require(saved["binding"] == binding, "stage_receipt_binding_changed")
        result = saved["result"]
    else:
        require(not receipt.exists(), "stage_receipt_without_intent")
        write(intent, binding, exclusive=True)
        result = launch()
        for item in result["evidence"]:
            verify_ref(item, folder)
        write(receipt, {"binding": binding, "result": result})
    for item in result["evidence"]:
        verify_ref(item, folder)
    return result


def validator_env(config):
    site = plain(config["validator_site"])
    installed = read(verify_ref(config["validator_site_manifest"]))
    current = {p.relative_to(site).as_posix(): ref(p)["sha256"] for p in sorted(site.rglob("*")) if p.is_file()}
    require(installed == current and bool(current), "validator_transport_dependency_changed")
    return {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(site)}


def authorize(config_path, auth_path, interpreter, now):
    config_bytes = plain(config_path).read_bytes()
    config = json.loads(config_bytes.decode("utf-8-sig"))
    config_sha256 = hashlib.sha256(config_bytes).hexdigest()
    auth = read(auth_path)
    require(config["scope"] == auth["scope"] == SCOPE and config["execution_enabled"] is True
            and auth["explicit_human_start"] is True and auth["peak_allowed"] is True
            and auth["website_write"] is False and config["max_new_cny"] == auth["max_new_cny"] == 10
            and auth["config_sha256"] == config_sha256, "new_trial_authorization_not_bound")
    require(datetime.fromisoformat(auth["issued_at"]) <= now < datetime.fromisoformat(auth["expires_at"]),
            "trial_authorization_not_current")
    require(config["model"] == MODEL and config["model_version"] == BACKEND
            and config["limits"] == LIMITS and config["model_rates_cny_per_m"] ==
            {"peak": ["0.04", "2", "8"], "valley": ["0.02", "1", "4"]}, "trial_model_contract_changed")
    require(0 <= (now - datetime.fromisoformat(config["pricing_verified_at"])).total_seconds() <= 86400,
            "public_pricing_verification_stale")
    balance = read(verify_ref(config["balance_receipt"]))
    account_model = read(verify_ref(config["account_model_receipt"]))
    for observation in (balance, account_model):
        require(observation["scope"] == SCOPE and observation["provider"] == "deepseek"
                and observation["http_status"] == 200 and observation["model_requests"] == 0
                and 0 <= (now - datetime.fromisoformat(observation["observed_at_utc"])).total_seconds() <= 7200,
                "account_or_model_metadata_not_current")
    require(balance["account_available"] is True and balance["currency"] == "CNY"
            and Decimal(balance["total_balance"]) >= Decimal("6.675456")
            and account_model["expected_alias"] == MODEL and account_model["exact_alias_listed"] is True
            and account_model["context_window"] == 1048576, "account_or_model_not_admitted")
    require(read(verify_ref(config["local_routes_review"]))["production_admission"] is True,
            "local_routes_not_admitted")
    require(verify_ref(config["python"]) == interpreter, "interpreter_path_changed")
    require(verify_ref(config["validator"]) == Path(__file__).with_name("evidence_trial_validate.py").resolve(),
            "validator_not_the_reviewed_entrypoint")
    require(verify_ref(config["runner"]) == Path(__file__).resolve() and
            verify_ref(config["proxy"]) == Path(__file__).with_name("evidence_trial_proxy.py").resolve(),
            "runner_or_proxy_not_frozen")
    if "continuation" in config:
        if __package__:
            from .evidence_trial_resume import PARENT_CONFIG
        else:
            from evidence_trial_resume import PARENT_CONFIG
        require(auth.get("continuation_of") == PARENT_CONFIG, "explicit_continuation_authorization_required")
        recovery = config["continuation"].get("terminal_recovery")
        if recovery is not None:
            require(auth.get("after_recovery") == recovery["sha256"], "same_attempt_recovery_not_frozen")
        require(verify_ref(config["transport"]) == Path(__file__).with_name("evidence_trial_transport.py").resolve()
                and verify_ref(config["continuation"]["runner_support"]) ==
                Path(__file__).with_name("evidence_trial_resume.py").resolve(), "continuation_runner_not_frozen")
    require(verify_ref(config["policy_replay"]) == Path(__file__).with_name("formal_case_validation.py").resolve(),
            "policy_replay_not_frozen")
    for group, archive in config["packages"].items():
        require(group in COMMITS and archive["sha256"] == PACKAGE_SHA[group], "unexpected_runtime_package")
        verify_ref(archive)
    require(set(config["packages"]) == set(COMMITS), "missing_runtime_package")
    rows = config["cases"]
    ids = [row["case_id"] for row in rows]
    require(3 <= len(ids) <= 5 and len(ids) == len(set(ids)) and all(CASE_ID.fullmatch(cid) for cid in ids),
            "invalid_fixed_case_set")
    require(any(row["role"] == "mechanism" for row in rows) and
            sum(row["role"] == "historical_success" for row in rows) >= 3, "missing_history_controls")
    for row in rows:
        require(row["qualification"] == "local_full_admitted" and row["validation"], "local_route_not_admitted")
        require(type(row["build_timeout"]) is int and 60 <= row["build_timeout"] <= 21600,
                "unverified_target_build_timeout")
        require(bool(row["qualification_evidence"]), "local_route_missing_qualification_evidence")
        for item in row["qualification_evidence"]:
            verify_ref(item)
        for key in ("source", "log", "metadata"):
            verify_ref(row[key])
    return config, auth, config_sha256


def frozen_legacy(config):
    root = plain(config["legacy_root"])
    manifest = config["legacy_modules_sha256"]
    expected = {str(p.relative_to(root)): ref(p)["sha256"] for p in
                sorted((root / "generic_hosted").glob("*.py"))}
    require(expected == manifest, "legacy_runner_module_fingerprint_changed")
    sys.path.insert(0, str(root))
    modules = [importlib.import_module("generic_hosted." + name) for name in ("native_v1b", "guest", "proxy", "money_gate")]
    require(all(Path(mod.__file__).is_relative_to(root) for mod in modules), "legacy_runner_import_mismatch")
    return modules


def project_remaining(config):
    """Read the existing ledger. The proxy records this trial in its own ledger."""
    ledger = read(config["project_ledger"])
    require(Decimal(str(ledger["limit_cny"])) == Decimal("200"), "project_budget_identity_changed")
    records = ledger["records"]
    total = Decimal(str(config["separate_project_spend_cny"]))
    require(total >= 0, "invalid_other_project_spend")
    unknown = Decimal(0)
    for item in records:
        settled = item["status"] == "settled"
        require(settled or item["status"] in {"unsettled", "reserved", "unknown"}, "project_ledger_status_invalid")
        value = Decimal(str(item["cost_cny"] if settled else item["reservation_cny"]))
        require(value.is_finite() and value >= 0, "project_ledger_amount_invalid")
        total += value
        if not settled:
            unknown += value
    require(unknown >= Decimal("38.901192"), "historical_unknown_reserve_disappeared")
    return max(Decimal(0), Decimal(200) - total)


def case_record(row):
    metadata = read(verify_ref(row["metadata"]))
    require(metadata["case_id"] == row["case_id"], "case_identity_changed")
    return {"case_id": row["case_id"], "package": metadata["package"]["name"],
            "version": metadata["package"]["version"],
            "source_input_aggregate_sha256": metadata["integrity"]["source_input_aggregate_sha256"],
            "files": {"original_source_archive": row["source"], "initial_failure_log": row["log"],
                      "original_case_metadata": row["metadata"]}}


def extract_agent(config, root, group, guest):
    package = verify_ref(config["packages"][group])
    target = root / group
    if not target.is_dir():
        with ZipFile(package) as archive:
            archive.extractall(target)
    guest._verify_agent({"agent": {"zip": {**config["packages"][group], "path": str(package)}}}, target)
    return target


def launch_agent(config, row, arm, folder, agent, native, proxy, later_arms):
    workspace = folder / "workspace"
    record = case_record(row)
    prepared = native.prepare_input(record, workspace, runner_root=Path(__file__).parent, agent_root=agent)
    require(prepared["status"] == "prepared", "agent_inputs_not_prepared")
    shutil.copytree(workspace / "work/repo", folder / "original-repo", symlinks=True)
    from formal_case_validation import clean_replay
    with proxy.arm(row["case_id"] + ":" + arm, later_arms=later_arms) as bridge:
        kept = {"HOME", "TMPDIR", "TMP", "TEMP", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ"}
        env = {key: value for key, value in os.environ.items() if key in kept}
        env.update(LIMITS, PATH="/usr/local/bin:/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1",
                   PYTHONNOUSERSITE="1", BB_WORKSPACE=str(workspace), BB_MODEL_NAME=MODEL,
                   BB_MODEL_BASE_URL=bridge.base_url, BB_MODEL_TOKEN_FILE=str(bridge.token_file),
                   BB_AGENT_CODE_COMMIT=COMMITS["H" if arm == "H" else "AD"])
        if arm != "H":
            env["BB_AGENT_DECISION_EVIDENCE_SELECTION"] = "1" if arm == "D" else "0"
        console = folder / "agent-console.log"
        start = time.monotonic()
        with console.open("xb") as log:
            try:
                process = subprocess.run([sys.executable, "-B", "-m", "src.main"], cwd=agent, env=env,
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
                code = process.returncode
            except subprocess.TimeoutExpired:
                code = 124
        elapsed = time.monotonic() - start
    output = workspace / "output"
    evidence = [ref(console), ref(output / "native-preparation.json")]
    result = {"agent_seconds": elapsed, "exit_code": code, "outcome": "unverified", "evidence": evidence}
    report_path = output / "runtime-state/run-report.json"
    delivered_path = output / "agent-result.json"
    for path in (report_path, delivered_path):
        if path.is_file():
            evidence.append(ref(path))
    if code != 0 or not report_path.is_file() or not delivered_path.is_file():
        result["outcome"] = "failed" if code == 124 or report_path.is_file() else "blocked"
        result["reason"] = "agent_timeout" if code == 124 else "agent_did_not_deliver"
        if report_path.is_file():
            result["termination"] = read(report_path)["termination"]
            kind = result["termination"].get("kind")
            if kind in {"transport_error", "configuration_error", "cancelled", "controller_error"}:
                result["outcome"] = "blocked"
        return result
    delivered = read(delivered_path)
    report = read(report_path)
    result["termination"] = report["termination"]
    require(result["termination"]["kind"] == "model_finished", "unexpected_agent_delivery_exit")
    before = read(output / "native-baseline.json")["source"]
    current = native.tree_state(workspace / "work/repo/input")
    changed = sorted("input/" + name for name in before.keys() | current.keys() if before.get(name) != current.get(name))
    if not changed:
        return {**result, "outcome": "no_fix", "reason": "no_net_source_change"}
    if delivered.get("status") != "completed" or sorted(delivered.get("modified_paths", [])) != changed:
        return {**result, "outcome": "unverified", "reason": "agent_delivery_does_not_bind_net_changes"}
    try:
        replay = clean_replay(folder / "original-repo", workspace / "work/repo", folder / "policy-replay")
    except ValueError as error:
        violations = {"edit_outside_formal_source_or_protected_input", "binary_source_change",
                      "build_or_test_bypass", "binary_package_inventory_changed",
                      "Build/test override must retain an actual supported build/test command"}
        outcome = "failed" if str(error) in violations else "unverified"
        return {**result, "outcome": outcome, "reason": "independent_policy_replay:" + str(error)}
    candidate_sha256 = native._digest(current)
    require(native._digest(native.tree_state(Path(replay["replay"]) / "input")) == candidate_sha256,
            "replayed_source_differs_from_post_agent_candidate")
    evidence += [ref(folder / "policy-replay/replay-check.json"), ref(replay["diff"])]
    try:
        exported = native.export_candidate(workspace, folder / "candidate", record)
    except (ValueError, OSError) as error:
        return {**result, "outcome": "unverified", "reason": "source_export:" + str(error)}
    require(exported["changed_paths"] == changed and exported["source_tree_sha256"] == candidate_sha256,
            "exported_changes_differ_from_delivered")
    evidence += [ref(folder / "candidate/candidate-receipt.json"), ref(exported["archive_path"])]
    source = exported["source_package"]["delivery"]
    evidence += [ref(source["dsc"])]
    evidence += [ref(Path(source["dsc"]).parent / item["name"]) for item in source["source_files"]]
    return {**result, "outcome": "candidate", "export": exported, "changed_paths": changed}


def validate_candidate(config, row, folder, exported, *, workspace=None, revalidation=None):
    contract = digest(row["validation"])
    path = folder / "validation-request.json"
    receipt = folder / "validator-receipt.json"
    candidate = exported["source_tree_sha256"]
    request = {"case_id": row["case_id"], "candidate_sha256": candidate, "contract_sha256": contract,
               "export": exported, "workspace": str(workspace or folder / "workspace"), "config": row["validation"],
               "receipt_path": str(receipt)}
    if revalidation is not None:
        request["revalidation"] = revalidation
    write(path, request, exclusive=True)
    timeout = row["build_timeout"]
    require(type(timeout) is int and 60 <= timeout <= 21600, "unverified_target_build_timeout")
    with (folder / "validator-console.log").open("xb") as log:
        process = subprocess.run([sys.executable, "-B", str(verify_ref(config["validator"])), "--request", str(path)],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 timeout=timeout + 900, env=validator_env(config))
    require(process.returncode == 0 and receipt.is_file(), "validation_process_outcome_unknown")
    result = read(receipt)
    require(result["case_id"] == row["case_id"] and result["candidate_sha256"] == candidate
            and result["contract_sha256"] == contract and
            result["outcome"] in {"success", "failed", "blocked", "unverified"}, "validator_receipt_binding_changed")
    require(result["outcome"] != "success" or
            (result["required_tests_passed"] is True and result["artifacts_passed"] is True),
            "full_target_acceptance_not_proven")
    result["evidence"] += [ref(path), ref(receipt), ref(folder / "validator-console.log")]
    return result


def reuse_build(folder, prior):
    origin = ref(prior["receipt"])
    evidence = folder / "reused-build-source.json"
    write(evidence, {"origin_arm": prior["arm"], "origin": origin}, exclusive=True)
    return {**prior["result"], "build_seconds": 0, "build_reused_from": prior["arm"], "evidence": [ref(evidence)]}


def check_local_routes(config, output):
    """Verify all frozen route contracts before a billable arm is admitted."""
    validator = verify_ref(config["validator"])
    env = validator_env(config)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        for row in config["cases"]:
            contract = row["validation"]
            check = Path(scratch) / "route.json"
            write(check, {"case_id": row["case_id"], "config": contract, "contract_sha256": digest(contract)})
            result = subprocess.run([sys.executable, "-B", str(validator), "--request", str(check), "--check"],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=60, env=env)
            require(result.returncode == 0, "local_route_static_check_failed:" + row["case_id"])
            proof = json.loads(result.stdout)
            require(proof["case_id"] == row["case_id"] and proof["route_verified"] is True
                    and proof.get("fresh_candidate_eligible") is True, "local_route_not_eligible_for_fresh_candidate")


def run(config, auth, config_sha256, output, *, recheck_only=False):
    native, guest, legacy, money = frozen_legacy(config)
    guest._verify_interpreter({"generic_hosted": {"guest": {
        "python": config["python"]["path"], "version": "3.11.9", "platform": "Linux",
        "executable_sha256": config["python"]["sha256"]}}})
    from evidence_trial_proxy import TrialProxy
    with ExitStack() as locks:
        parent = None
        if "continuation" in config:
            if __package__:
                from . import evidence_trial_resume as resume
            else:
                import evidence_trial_resume as resume
            parent = resume.locked_parent(config, output, native, money, locks)
        require(not recheck_only or parent is not None, "recheck_requires_bound_parent")
        output.mkdir(parents=True, exist_ok=True)
        locks.enter_context(money.locked_file(output / "trial.lock"))
        freeze = output / "freeze.json"
        identity = {"scope": SCOPE, "config_sha256": config_sha256, "authorization": auth}
        if freeze.exists():
            require(read(freeze) == identity, "experiment_freeze_changed")
        else:
            write(freeze, identity, exclusive=True)
        stop = output / "STOP"
        def check_dispatch():
            require(not stop.exists(), "trial_stop_active")
            require(datetime.now(timezone.utc) < datetime.fromisoformat(auth["expires_at"]), "trial_authorization_expired")

        def live_project_headroom():
            check_dispatch()
            return project_remaining(config)

        check_dispatch()
        eeg_result = None
        if parent is not None:
            eeg_row, node_row = config["cases"][3:]
            remaining = tuple(eeg_row["case_id"] + ":" + arm for arm in ordered_arms(3)[1:]) + tuple(
                node_row["case_id"] + ":" + arm for arm in ordered_arms(4))
            resume.seed_ledger(output / "model-proxy/trial-ledger.json", parent["ledger"], remaining)
            eeg_folder = output / "cases" / eeg_row["case_id"]
            eeg_result = resume.recheck_eeg(config, eeg_row, eeg_folder / "H", parent, validate_candidate)
            if not (eeg_folder / "status.json").exists():
                write(eeg_folder / "status.json", {"outcomes": {"H": eeg_result["outcome"]}, "verdict": "pending"})
            if eeg_result["outcome"] not in {"success", "failed"}:
                write(stop, {"reason": eeg_result["outcome"], "case_id": eeg_row["case_id"], "arm": "H"}, exclusive=True)
                return 2
            if recheck_only:
                print(json.dumps({"eeg_H_revalidation": eeg_result["outcome"], "new_agent_launches": 0}))
                return 0
        proxy = TrialProxy(output / "model-proxy", legacy, guest._credential_loader, live_project_headroom,
                           peak_allowed=auth["peak_allowed"], model_version=BACKEND, check_dispatch=check_dispatch)
        for index, row in enumerate(config["cases"]):
            if parent is not None and index < 3:
                continue
            results = {}
            candidate_receipts = {}
            case_folder = output / "cases" / row["case_id"]
            if parent is not None and index == 3:
                results["H"] = eeg_result["outcome"]
                candidate_receipts[(parent["export"]["source_tree_sha256"], digest(row["validation"]))] = {
                    "arm": "H", "receipt": case_folder / "H/build-receipt.json", "result": eeg_result}
            for position, arm in enumerate(ordered_arms(index)):
                if parent is not None and index == 3 and arm == "H":
                    continue
                check_dispatch()
                folder = case_folder / arm
                group = "H" if arm == "H" else "AD"
                binding = {"case_id": row["case_id"], "arm": arm, "source": row["source"]["sha256"],
                           "log": row["log"]["sha256"], "metadata": row["metadata"]["sha256"],
                           "runtime": config["packages"][group]["sha256"], "freeze": identity["config_sha256"]}
                agent = extract_agent(config, output / "packages", group, guest)
                generated = stage_once(folder, "agent", binding,
                                       lambda: launch_agent(config, row, arm, folder, agent, native, proxy, 2-position))
                if proxy.summary()["halted"]:
                    write(case_folder / "status.json", {"outcomes": {**results, arm: "blocked"}, "verdict": "blocked"})
                    write(stop, {"reason": "unresolved_model_accounting", "case_id": row["case_id"], "arm": arm}, exclusive=True)
                    return 2
                if generated["outcome"] == "candidate":
                    check_dispatch()
                    exported = generated["export"]
                    build_binding = {**binding, "candidate": exported["source_tree_sha256"],
                                     "contract": digest(row["validation"])}
                    key = (build_binding["candidate"], build_binding["contract"])
                    prior = candidate_receipts.get(key)
                    if prior:
                        built = stage_once(folder, "build", build_binding,
                                           lambda: reuse_build(folder, prior))
                    else:
                        built = stage_once(folder, "build", build_binding,
                                           lambda: validate_candidate(config, row, folder, exported))
                        if built["outcome"] in {"success", "failed"}:
                            candidate_receipts[key] = {"arm": arm, "receipt": folder / "build-receipt.json",
                                                       "result": built}
                    results[arm] = built["outcome"]
                else:
                    results[arm] = generated["outcome"]
                status = verdict(results)
                write(case_folder / "status.json", {"outcomes": results, "verdict": status})
                if status == "regression":
                    write(stop, {"reason": "control_success_D_failed", "case_id": row["case_id"]}, exclusive=True)
                    return 2
                if results[arm] in {"blocked", "unverified"}:
                    write(stop, {"reason": results[arm], "case_id": row["case_id"], "arm": arm}, exclusive=True)
                    return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "recheck", "run"])
    parser.add_argument("--config", required=True)
    parser.add_argument("--authorization", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        config_path = plain(args.config)
        config, auth, config_sha256 = authorize(config_path, plain(args.authorization), Path(sys.executable).resolve(),
                                 datetime.now(timezone.utc))
        output = plain(args.output)
        require(output == plain(config["output"]), "experiment_output_changed")
        check_local_routes(config, output)
        if args.mode == "check":
            native, _, _, money = frozen_legacy(config)
            if "continuation" in config:
                import evidence_trial_resume as resume
                with ExitStack() as locks:
                    resume.locked_parent(config, output, native, money, locks)
            print(json.dumps({"status": "static_identity_only", "project_headroom_cny": str(project_remaining(config))}))
            return 0
        return run(config, auth, config_sha256, output, recheck_only=args.mode == "recheck")
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "stopped", "reason": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
