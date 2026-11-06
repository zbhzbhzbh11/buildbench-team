"""Run one official release ZIP against the frozen five-case local cohort."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import time
from zipfile import BadZipFile, ZipFile

from . import evidence_trial as prior
from . import evidence_trial_validate as validator
from .evidence_trial_proxy import RESERVE_CNY, TrialProxyBlocked, official_model_metadata
from .formal_case_validation import clean_replay


SCOPE = "evidence-decision-release061-five-case"
ENTRYPOINT = ("python", "-m", "src.release_061")
CONFIG_V2 = "evidence-release-trial-config-v2"
EXECUTION_AUTH_V2 = "evidence-release-trial-execution-authorization-v2"
CONFIG_V2_FIELDS = {"schema", "scope", "execution_enabled", "official_package", "official_own_smoke",
                    "original_cohort", "archive_roots", "output", "authority_root", "budget_authorization",
                    "runner", "validator", "policy_replay", "budget_module", "runner_dependencies",
                    "provider_admission", "local_vm_admission"}
HISTORICAL_CONFIG_SHA = "74c72039707b033f308ebef4d31a5760617b0c07fddb33992cbecd1eeebdb2ff"
HISTORICAL_CODE_REFS = {"runner", "budget_module", "evidence_trial_proxy.py"}
JOINT = {"enabled": True, "version": "joint-delivery-projection.1"}
OFFICIAL_COMMIT = "a39665a4f5a68c011e3dc8565209abd6d5ec4b3e"
OFFICIAL_ZIP_SHA = "5e0f08532283bf9b28f34007830e250874a3d1c96b3a5d16621ba74f478ab868"
OFFICIAL_ZIP_BYTES = 238918
CASES = (
    "launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889",
    "launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280",
    "launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f",
    "launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17",
    "launchpad-jammy-amd64-arm64-node-re2-836a739b9d33",
)
BASE_CONFIG = "d9aee6ac091cddf18eb3d4d1aa77d7c2d52f27169c3b2b8dd104d7f9650be498"
CONTINUATION_CONFIG = "2da0ffc604777aa0475b79925ceab543294f743dfddbb5ee488412513f9b38f5"
# Only direct terminal origins. The EEG H recovery and Node H/D reuse pointers
# are historical evidence but do not seed another layer of receipt reuse.
ORIGINS = (
    (1, "initial", "H", "caf099e65cfccf6cac896c8feca3d25c8fd006c97c2a4f8ad42e929d7832ed7d"),
    (2, "initial", "H", "f4139661cbf5b9dad6cbf3c68a90cf76b7a575d2a85194016b43bd70a4237cf1"),
    (2, "initial", "A", "89aa00a35845544703ff8468f5c6c07d8dab13cb8b52cc8c97de5209611ab829"),
    (2, "initial", "D", "543e5e8594281aa28af99948f9ef5a1187e406a025b36bff44a1b61f9386f579"),
    (3, "continuation", "A", "e569bcdc4a2d797fc244d81ed86f9516b8925e9cb5e353f900a52c32dac74bc2"),
    (3, "continuation", "D", "c4d23413c1a838d6ea99d0be3bb78fee3b21031e7f0b7f1f9eca578801184823"),
    (4, "continuation", "A", "ec145e7c3fbb65a12e1673532086c64838f03da5543b46bbfbb297e32cde8ee9"),
)


def stop_reason(case_id, outcome):
    prior.require(case_id in CASES and outcome in {"success", "failed", "no_fix", "blocked", "unverified"},
                  "unexpected_release_outcome")
    if outcome in {"blocked", "unverified"}:
        return outcome
    if case_id in CASES[2:] and outcome in {"failed", "no_fix"}:
        return "historical_success_regression"
    return None


def manifest_entrypoint(raw, version="0.6.1", entrypoint=ENTRYPOINT):
    lines = raw.decode("utf-8").splitlines()
    positions = [i for i, line in enumerate(lines) if line == "entrypoint:"]
    prior.require(len(positions) == 1, "release_manifest_entrypoint_changed")
    start = positions[0] + 1
    expected = ['  - "' + argument + '"' for argument in entrypoint]
    prior.require(lines[start:start + len(expected)] == expected
                  and (len(lines) == start + len(expected)
                       or not lines[start + len(expected)].startswith((" ", "\t"))),
                  "release_manifest_entrypoint_changed")
    agent = re.search(r"(?m)^agent:\n((?:[ \t]+[^\n]*\n?)*)", "\n".join(lines))
    prior.require(lines.count("agent:") == 1 and agent is not None
                  and re.findall(r"(?m)^  version: (.*)$", agent[1]) == ['"' + version + '"'],
                  "release_manifest_version_changed")
    return tuple(entrypoint)


def package_entrypoint(package):
    return tuple(package.get("entrypoint", ENTRYPOINT))


def verify_package(ref, *, live=False):
    version = ref.get("version", "0.6.1")
    entrypoint = package_entrypoint(ref)
    if live:
        prior.require(isinstance(version, str) and len(version) <= 64, "release_package_identity_changed")
        parts = re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:\+diag\.([1-9][0-9]*))?",
                             version)
        core = tuple(map(int, parts.groups()[:3])) if parts else ()
        prior.require(parts is not None
                      and (core > (0, 6, 1) or (core == (0, 6, 1) and parts[4] is not None))
                      and "version" in ref and type(ref.get("entrypoint")) is list
                      and len(entrypoint) == 3 and entrypoint[:2] == ENTRYPOINT[:2]
                      and re.fullmatch(r"src\.release_[a-z0-9_]+", entrypoint[2]) is not None
                      and re.fullmatch(r"[0-9a-f]{40}", ref["commit"]) is not None
                      and ref["commit"] != OFFICIAL_COMMIT and ref["sha256"] != OFFICIAL_ZIP_SHA
                      and type(ref.get("bytes")) is int and ref["bytes"] > 0,
                      "release_package_identity_changed")
    path = prior.verify_ref(ref)
    with ZipFile(path) as archive:
        names = set()
        for member in archive.infolist():
            name = member.filename.rstrip("/")
            parts = name.split("/")
            mode = stat.S_IFMT(member.external_attr >> 16)
            prior.require(bool(name) and not name.startswith("/") and "\\" not in name and ":" not in name
                          and not any(part in {"", ".", ".."} for part in parts)
                          and name not in names and mode in {0, stat.S_IFDIR, stat.S_IFREG},
                          "unsafe_release_zip_member")
            names.add(name)
        module = entrypoint[2].replace(".", "/") + ".py"
        prior.require({"agent.yaml", "src/main.py", module} <= names, "release_zip_missing_entrypoint")
        manifest_entrypoint(archive.read("agent.yaml"), version, entrypoint)
    return path


def require_fields(record, expected, reason):
    prior.require(isinstance(record, dict) and all(type(record.get(key)) is type(value) and record[key] == value
                                                  for key, value in expected.items()), reason)


def verify_official_own_smoke(package, receipt_ref, now):
    receipt = prior.read(prior.verify_ref(receipt_ref))
    submission = receipt["submission_id"]
    prior.require(isinstance(submission, str) and re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", submission),
                  "official_own_smoke_submission_id_invalid")
    identity = {"submission_id": submission, "version": package["version"],
                "zip_sha256": package["sha256"], "zip_bytes": package["bytes"]}
    require_fields(receipt, {**identity, "schema": "evidence-release-own-smoke-v1", "scope": SCOPE,
                            "commit": package["commit"], "entrypoint": package["entrypoint"],
                            "case_id": "hello", "passed": 1, "total": 1, "model_integration": "passed",
                            "agent_execution": "passed", "independent_validation": "passed"},
                   "official_own_smoke_receipt_identity_or_result_changed")
    completed = datetime.fromisoformat(receipt["completed_at_utc"])
    prior.require(completed.utcoffset() == timezone.utc.utcoffset(None) and completed <= now,
                  "official_own_smoke_timestamp_invalid")
    upload = prior.read(prior.verify_ref(receipt["upload_receipt"]))
    prefix = package["sha256"][:12]
    require_fields(upload, {**identity, "source_commit": package["commit"], "observed_prefix": prefix,
                            "official_static": "valid"}, "official_own_smoke_upload_identity_changed")
    prior.require(upload.get("schema") in {"buildbench-diagnostic-official-upload-receipt-v1",
                                         "evidence-release-official-upload-receipt-v1"},
                  "official_own_smoke_upload_schema_unknown")
    page = prior.verify_ref(receipt["terminal_page"]).read_text(encoding="utf-8-sig")
    row = re.search(r'(?m)^([ ]*)- row "已通过 ' + re.escape(submission + ' my-agent v' + package["version"])
                    + r' [^\n"]* SHA ' + prefix + r'… 新版冒烟通过 1/1(?: [^\n"]*)?":\s*$', page)
    prior.require(row is not None, "official_own_smoke_terminal_row_not_passed")
    indent = len(row[1])
    children = []
    for line in page[row.end():].splitlines():
        if line.strip() and len(line) - len(line.lstrip(" ")) <= indent:
            break
        children.append(line)
    stages = re.findall(r"(?m)^ +-[ ]term: ([^\n]+)\n +-[ ]definition:\n +-[ ]generic: ([^\n]+)$",
                        "\n".join(children))
    prior.require(stages in [
        [("模型接入", "已通过"), ("Agent 执行", "已通过"), ("最终构建验证", "已通过")],
        [("模型接入", "已通过"), ("Agent 执行", "已通过"), ("独立修复验证", "已通过")],
    ], "official_own_smoke_terminal_stages_not_passed")
    log = prior.verify_ref(receipt["terminal_log"]).read_text(encoding="utf-8-sig")
    log_submissions = set(re.findall(r"/hosted-([0-9]{8}T[0-9]{6}Z-[0-9a-f]{8})-[0-9a-f]+/"
                                     r"cases/hello/build-result\.json", log))
    prior.require(log_submissions == {submission}
                  and re.search(r"Final validation succeeded[\s\S]*\[1/1\] hello succeeded[\s\S]*Passed: 1/1\b", log),
                  "official_own_smoke_terminal_log_not_passed_for_submission")
    return submission


def source_identity(export, parent):
    delivery = export["source_package"]["delivery"]
    prior.require(delivery["candidate_hash"] == export["source_tree_sha256"], "source_candidate_binding_changed")
    dsc = prior.verify_ref({"path": delivery["dsc"], "sha256": delivery["dsc_sha256"]}, parent)
    origin = prior.ref(dsc)
    files = [(dsc.name, origin["bytes"], origin["sha256"])]
    for item in delivery["source_files"]:
        name = item["name"]
        prior.require(PurePosixPath(name).name == name and "\\" not in name and ":" not in name
                      and name not in {"", ".", ".."}, "unsafe_source_file_name")
        actual = prior.ref(dsc.parent / name)
        prior.require((actual["bytes"], actual["sha256"]) == (item["bytes"], item["sha256"]),
                      "source_file_identity_changed")
        files.append((name, item["bytes"], item["sha256"]))
    prior.require(len({item[0] for item in files}) == len(files), "duplicate_source_file_identity")
    return tuple(sorted(files))


def load_origins(config, rows):
    origins = {}
    for index, root_key, arm, expected_sha in ORIGINS:
        case_id = CASES[index]
        root = config["archive_roots"][root_key]
        folder = root / "cases" / case_id / arm
        path = folder / "build-receipt.json"
        receipt = prior.read(prior.verify_ref({"path": str(path), "sha256": expected_sha}, root))
        binding, result = receipt["binding"], receipt["result"]
        case = rows[index]
        prior.require(prior.read(folder / "build-intent.json") == binding
                      and binding["case_id"] == case_id and binding["arm"] == arm
                      and all(binding[key] == case[key]["sha256"] for key in ("source", "log", "metadata"))
                      and binding["contract"] == prior.digest(case["validation"])
                      and binding["freeze"] == (BASE_CONFIG if root_key == "initial" else CONTINUATION_CONFIG)
                      and binding["runtime"] == prior.PACKAGE_SHA["H" if arm == "H" else "AD"]
                      and result["case_id"] == case_id and result["candidate_sha256"] == binding["candidate"]
                      and result["contract_sha256"] == binding["contract"] and not result.get("build_reused_from")
                      and result["outcome"] in {"success", "failed"}, "archived_candidate_receipt_binding_changed")
        key = (case_id, binding["candidate"], binding["contract"])
        prior.require(key not in origins, "duplicate_archived_candidate_origin")
        origins[key] = (folder, prior.ref(path), arm, result)
    prior.require({key[0] for key, item in origins.items() if item[3]["outcome"] == "success"} == set(CASES[2:]),
                  "historical_success_gate_evidence_changed")
    return origins


def matched_origin(row, folder, exported, origins):
    key = (row["case_id"], exported["source_tree_sha256"], prior.digest(row["validation"]))
    item = origins.get(key)
    if item is None:
        return None
    origin_folder, origin_ref, arm, result = item
    prior.verify_ref(origin_ref, origin_folder)
    for evidence in result["evidence"]:
        prior.verify_ref(evidence, origin_folder)
    request = prior.read(origin_folder / "validation-request.json")
    historical = request["export"]
    if source_identity(exported, folder) != source_identity(historical, origin_folder):
        return None
    vm_intent = prior.read(origin_folder / "vm-request.json")
    archived_validator = prior.read(origin_folder / "validator-receipt.json")
    prior.require(request["case_id"] == key[0] and request["candidate_sha256"] == key[1]
                  and request["config"] == row["validation"] and request["contract_sha256"] == key[2]
                  and vm_intent["request_sha256"] == archived_validator["request_sha256"] == prior.digest(request)
                  and vm_intent["vm_request"]["candidate_hash"] == key[1],
                  "archived_vm_intent_binding_changed")
    vm_folder = origin_folder / "vm"
    raw = prior.read(vm_folder / "receipt.json")
    bridge, _ = validator.load_runner()
    replay = validator.verify_result(bridge, vm_intent["vm_request"], raw, vm_folder)
    fields = ("outcome", "required_checks_passed", "build_recipe_completed", "required_tests_passed",
              "artifacts_passed", "test_evidence", "patch_policy_verified")
    prior.require(all(result[k] == archived_validator[k] == replay[k] for k in fields)
                  and result["required_checks_passed"] is True and result["patch_policy_verified"] is True,
                  "archived_terminal_acceptance_changed")
    return origin_ref, arm, result


def reuse_build(folder, origin):
    receipt, arm, result = origin
    proof = folder / "reused-build-source.json"
    prior.write(proof, {"origin": receipt, "origin_arm": arm, "scope": prior.SCOPE,
                        "candidate_sha256": result["candidate_sha256"],
                        "contract_sha256": result["contract_sha256"]}, exclusive=True)
    return {**result, "build_seconds": 0, "build_reused_from": arm, "build_reused_from_scope": prior.SCOPE,
            "evidence": [prior.ref(proof)]}


def verify_provider_admission(admission, now, *, historical=False):
    expected = {
        "schema": "evidence-release-provider-admission-v1", "scope": SCOPE, "provider": "deepseek",
        "models_http_status": 200, "balance_http_status": 200, "model_requests": 0,
        "model": prior.MODEL, "model_version": prior.BACKEND, "exact_alias_listed": True,
        "account_available": True, "currency": "CNY", "offpeak_only": True,
    }
    prior.require(all(type(admission.get(key)) is type(value) and admission[key] == value
                      for key, value in expected.items()), "release_provider_admission_identity_changed")
    stamp = datetime.fromisoformat(admission["observed_at_utc"])
    prior.require(stamp.tzinfo is not None and (historical or 0 <= (now - stamp).total_seconds() <= 7200),
                  "release_provider_admission_stale")
    try:
        balance = Decimal(admission["balance_cny"])
    except (InvalidOperation, TypeError):
        raise prior.StageUncertain("release_provider_balance_invalid") from None
    prior.require(balance.is_finite() and balance >= RESERVE_CNY, "release_provider_balance_insufficient")
    if historical:
        return None
    origin = prior.read(prior.verify_ref(admission["origin"]))
    account = admission.get("account_identity_sha256")
    prior.require(isinstance(account, str) and re.fullmatch(r"[0-9a-f]{64}", account) is not None,
                  "release_provider_account_identity_missing")
    require_fields(origin, {"schema": "evidence-release-provider-readback-v2", "methods": ["GET"],
                            "model_requests": 0, "currency": "CNY", "balance_cny": admission["balance_cny"],
                            "account_identity_sha256": account, "observed_at_utc": admission["observed_at_utc"],
                            "published_model_version": prior.BACKEND, "models_http_status": 200,
                            "balance_http_status": 200, "valley_rates_per_million_cny": ["0.02", "1", "4"]},
                   "release_provider_readback_changed")
    prior.require(admission.get("valley_rates_per_million_cny") == ["0.02", "1", "4"]
                  and origin.get("pricing_url") == admission.get("pricing_url")
                  == "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/", "release_provider_tariff_changed")
    expiry = datetime.fromisoformat(origin["pricing_valid_until"])
    prior.require(expiry.utcoffset() is not None and now < expiry, "release_provider_tariff_expired")
    return expiry


def verify_budget_authorization(ref, *, live):
    from .evidence_release_budget import AUTHORIZATION_V1, AUTHORIZATION_V2

    path = prior.verify_ref(ref)
    prior.require(prior.read(path)["schema"] == (AUTHORIZATION_V2 if live else AUTHORIZATION_V1),
                  "release_budget_authorization_v2_required" if live else "historical_budget_authorization_changed")
    return path


def load_config(path):
    config_sha = prior.ref(path)["sha256"]
    release = prior.read(path)
    prior.require(release["scope"] == SCOPE and type(release["execution_enabled"]) is bool,
                  "release_scope_changed")
    live_schema = release.get("schema") == CONFIG_V2
    historical = config_sha == HISTORICAL_CONFIG_SHA and release["execution_enabled"] is False
    prior.require(live_schema or historical, "release_config_schema_or_historical_identity_changed")
    prior.require(not live_schema or set(release) == CONFIG_V2_FIELDS, "release_config_fields_changed")
    package = release["official_package"]
    if historical:
        prior.require((package["commit"], package["sha256"], package["bytes"]) ==
                      (OFFICIAL_COMMIT, OFFICIAL_ZIP_SHA, OFFICIAL_ZIP_BYTES), "release_package_identity_changed")
    verify_package(package, live=live_schema)
    now = datetime.now(timezone.utc)
    submission = verify_official_own_smoke(package, release["official_own_smoke"], now) if live_schema else None
    old_ref = release["original_cohort"]
    prior.require(old_ref["sha256"] == BASE_CONFIG, "unrecognized_original_cohort")
    old = prior.read(prior.verify_ref(old_ref))
    rows = old["cases"]
    prior.require(tuple(row["case_id"] for row in rows) == CASES and old["limits"] == prior.LIMITS
                  and old["model"] == prior.MODEL and old["model_version"] == prior.BACKEND,
                  "original_release_trial_contract_changed")
    for row in rows:
        for key in ("source", "log", "metadata"):
            prior.verify_ref(row[key])
        for evidence in row["qualification_evidence"]:
            prior.verify_ref(evidence)
        prior.require(row["qualification"] == "local_full_admitted"
                      and row["validation"] and 60 <= row["build_timeout"] <= 21600,
                      "release_case_validation_not_admitted")
    here = Path(__file__).resolve().parent
    # The exact disabled archive pins its former source bytes. Reused current paths
    # can point to newer tooling, so these refs are never live admission evidence.
    def code_path(field, item):
        if historical and field in HISTORICAL_CODE_REFS:
            return prior.plain(item["path"])
        return prior.verify_ref(item)

    for field, name in (("runner", "evidence_release_trial.py"), ("validator", "evidence_trial_validate.py"),
                        ("policy_replay", "formal_case_validation.py"), ("budget_module", "evidence_release_budget.py")):
        prior.require(code_path(field, release[field]) == here / name, "reviewed_release_entrypoint_changed:" + field)
    dependencies = release["runner_dependencies"]
    prior.require(set(dependencies) == {"evidence_trial.py", "evidence_trial_proxy.py", "evidence_trial_transport.py"},
                  "reviewed_release_dependencies_changed")
    for name, dependency in dependencies.items():
        prior.require(code_path(name, dependency) == here / name, "reviewed_release_dependency_changed:" + name)
    admission = prior.read(prior.verify_ref(release["provider_admission"]))
    verify_provider_admission(admission, now, historical=historical)
    prior.verify_ref(release["local_vm_admission"])
    output = prior.plain(release["output"])
    authority = prior.plain(release["authority_root"])
    roots = {k: prior.plain(v) for k, v in release["archive_roots"].items()}
    initial = prior.plain(old["output"])
    prior.require(roots == {"initial": initial, "continuation": initial.with_name(initial.name + "-continuation-after-readback")}
                  and output != authority and not output.is_relative_to(authority)
                  and not authority.is_relative_to(output)
                  and all(not output.is_relative_to(root) and not root.is_relative_to(output)
                          for root in roots.values()), "release_output_or_archive_identity_changed")
    for key, expected in (("initial", BASE_CONFIG), ("continuation", CONTINUATION_CONFIG)):
        prior.require(prior.read(roots[key] / "freeze.json")["config_sha256"] == expected, "archived_freeze_changed")
    budget_auth = verify_budget_authorization(release["budget_authorization"], live=live_schema)
    config = {**old, **release, "archive_roots": roots, "output": output, "authority_root": authority,
              "budget_authorization_ref": release["budget_authorization"], "budget_authorization": budget_auth,
              "historical_only": historical, "official_submission_id": submission}
    return config, config_sha, load_origins(config, rows)


def authorize(config, config_sha, auth_path, now):
    auth = prior.read(auth_path)
    reason = "release_execution_authorization_not_bound"
    prior.require(config.get("schema") == CONFIG_V2 and config["execution_enabled"] is True
                  and bool(config["official_submission_id"]), reason)
    require_fields(auth, {"schema": EXECUTION_AUTH_V2, "scope": SCOPE, "config_sha256": config_sha,
                          "explicit_human_start": True, "website_write": False, "peak_allowed": False,
                          "max_new_cny": 5, "max_combined_cny": 120, "max_cases": 5, "max_new_builds": 5,
                          "official_package_sha256": config["official_package"]["sha256"],
                          "official_own_smoke_sha256": config["official_own_smoke"]["sha256"],
                          "official_submission_id": config["official_submission_id"],
                          "budget_authorization_sha256": config["budget_authorization_ref"]["sha256"]}, reason)
    verify_budget_authorization(config["budget_authorization_ref"], live=True)
    issued = datetime.fromisoformat(auth["issued_at"])
    expires = datetime.fromisoformat(auth["expires_at"])
    prior.require(issued.utcoffset() is not None and expires.utcoffset() is not None and issued <= now < expires,
                  "release_execution_authorization_expired")
    return auth


def extract_package(config, guest):
    package_ref = config["official_package"]
    package = verify_package(package_ref, live=True)
    target = config["output"] / "release-agent"
    prior.plain(target)
    if not target.exists():
        with ZipFile(package) as archive:
            archive.extractall(target)
    guest._verify_agent({"agent": {"zip": package_ref}}, target)
    manifest_entrypoint((target / "agent.yaml").read_bytes(), package_ref["version"], package_entrypoint(package_ref))
    return target


def run_agent(config, row, folder, agent, native, proxy):
    package = config["official_package"]
    workspace = folder / "workspace"
    record = prior.case_record(row)
    prepared = native.prepare_input(record, workspace, runner_root=Path(__file__).parent, agent_root=agent)
    prior.require(prepared["status"] == "prepared", "release_agent_inputs_not_prepared")
    original = folder / "original-repo"
    shutil.copytree(workspace / "work/repo", original, symlinks=True)
    console = folder / "agent-console.log"
    started = time.monotonic()
    with proxy.arm(row["case_id"], later_arms=0) as bridge:
        kept = {"HOME", "TMPDIR", "TMP", "TEMP", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ"}
        env = {key: value for key, value in os.environ.items() if key in kept}
        env.update(prior.LIMITS, PATH="/usr/local/bin:/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1",
                   PYTHONNOUSERSITE="1", BB_WORKSPACE=str(workspace), BB_MODEL_NAME=prior.MODEL,
                   BB_MODEL_BASE_URL=bridge.base_url, BB_MODEL_TOKEN_FILE=str(bridge.token_file),
                   BB_AGENT_CODE_COMMIT=package["commit"])
        argv = [sys.executable, *manifest_entrypoint((agent / "agent.yaml").read_bytes(),
                                                   package["version"], package_entrypoint(package))[1:]]
        with console.open("xb") as log:
            try:
                code = subprocess.run(argv, cwd=agent, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                      stderr=subprocess.STDOUT, timeout=1200).returncode
            except subprocess.TimeoutExpired:
                code = 124
    result = {"agent_seconds": time.monotonic() - started, "exit_code": code, "outcome": "unverified",
              "evidence": [prior.ref(console)]}
    output = workspace / "output"
    report_path = output / "runtime-state/run-report.json"
    manifest_path = output / "runtime-state/run-manifest.json"
    budget_path = output / "runtime-state/case-budget.json"
    delivered_path = output / "agent-result.json"
    for path in (output / "native-preparation.json", report_path, manifest_path, budget_path, delivered_path):
        if path.is_file():
            result["evidence"].append(prior.ref(path))
    if not all(path.is_file() for path in (report_path, manifest_path, budget_path)):
        return {**result, "outcome": "blocked", "reason": "release_agent_runtime_evidence_missing"}
    report, manifest = prior.read(report_path), prior.read(manifest_path)
    case_budget = prior.read(budget_path)
    with console.open("r", encoding="utf-8", errors="replace") as stream:
        profile = stream.readline().strip()
    expected_profile = f"my-agent {package['version']} joint_delivery_projection=1 decision_evidence_selection=0"
    prior.require(profile == expected_profile and report["agent_version"] == manifest["agent_version"] == package["version"]
                  and report["code_commit"] == manifest["code_commit"] == package["commit"]
                  and report.get("joint_delivery_projection") == manifest.get("joint_delivery_projection") == JOINT
                  and not report.get("decision_evidence_selection", {}).get("enabled", False)
                  and not (output / "runtime-state/decision-selection.json").exists()
                  and manifest["runtime_limits"]["context_bytes"] == 120000
                  and manifest["runtime_limits"]["max_output"] == 16000
                  and (case_budget["token_limit"], case_budget["max_calls"], case_budget["seconds"])
                  == (480000, 30, 1200),
                  "release_runtime_identity_or_projection_flags_changed")
    requests = report["requests"]
    joint = [request["joint_delivery_projection"] for request in requests if "joint_delivery_projection" in request]
    result["projection"] = {"requests_recorded_sent": sum(r["sent"] is True for r in requests),
                            "joint_checks": len(joint),
                            "joint_projection_trials": sum(len(r["trials"]) for r in joint),
                            "joint_projection_recorded_sent": sum(r["sent"] is True for r in joint)}
    result["termination"] = report["termination"]
    kind = result["termination"].get("kind")
    if kind in {"transport_error", "configuration_error", "cancelled", "controller_error"}:
        return {**result, "outcome": "blocked", "reason": kind}
    if kind == "protocol_failure" or code == 124:
        return {**result, "outcome": "failed", "reason": "agent_timeout" if code == 124 else kind}
    if code != 0 or kind != "model_finished" or not delivered_path.is_file():
        return {**result, "outcome": "unverified", "reason": "release_delivery_unverified"}
    delivered = prior.read(delivered_path)
    before = prior.read(output / "native-baseline.json")["source"]
    current = native.tree_state(workspace / "work/repo/input")
    changed = sorted("input/" + name for name in before.keys() | current.keys() if before.get(name) != current.get(name))
    prior.require(delivered.get("status") == "completed" and sorted(delivered.get("modified_paths", [])) == changed,
                  "release_delivery_does_not_bind_net_changes")
    if not changed:
        return {**result, "outcome": "no_fix", "reason": "no_net_source_change"}
    replay = clean_replay(original, workspace / "work/repo", folder / "policy-replay")
    candidate = native._digest(current)
    prior.require(native._digest(native.tree_state(Path(replay["replay"]) / "input")) == candidate,
                  "release_policy_replay_candidate_changed")
    exported = native.export_candidate(workspace, folder / "candidate", record)
    prior.require(exported["status"] == "exported" and exported["source_origin"] == "candidate"
                  and exported["case_id"] == row["case_id"] and exported["changed_paths"] == changed
                  and exported["source_tree_sha256"] == candidate, "release_export_binding_changed")
    files = source_identity(exported, folder)
    dsc = Path(exported["source_package"]["delivery"]["dsc"])
    result["evidence"] += [prior.ref(folder / "policy-replay/replay-check.json"), prior.ref(replay["diff"]),
                           prior.ref(folder / "candidate/candidate-receipt.json"), prior.ref(exported["archive_path"])]
    result["evidence"] += [prior.ref(dsc.parent / name) for name, _, _ in files]
    return {**result, "outcome": "candidate", "export": exported, "changed_paths": changed}


def run_cases(config, config_sha, origins, agent, native, proxy, check_dispatch, *, check_case_start=None):
    output = config["output"]
    stop = output / "STOP"
    for row in config["cases"]:
        case_id = row["case_id"]
        folder = output / "cases" / case_id
        binding = {**{key: row[key]["sha256"] for key in ("source", "log", "metadata")},
                   "case_id": case_id, "runtime": config["official_package"]["sha256"], "freeze": config_sha}
        try:
            check_dispatch()
            if check_case_start is not None:
                check_case_start()
            generated = prior.stage_once(folder, "agent", binding,
                                         lambda: run_agent(config, row, folder, agent, native, proxy))
            prior.require(not proxy.summary()["halted"], "unresolved_model_accounting")
            built = None
            if generated["outcome"] == "candidate":
                check_dispatch()
                exported = generated["export"]
                origin = matched_origin(row, folder, exported, origins)
                build_binding = {**binding, "candidate": exported["source_tree_sha256"],
                                 "contract": prior.digest(row["validation"])}
                built = prior.stage_once(folder, "build", build_binding,
                                         lambda: reuse_build(folder, origin) if origin else
                                         prior.validate_candidate(config, row, folder, exported))
                if built.get("build_reused_from_scope"):
                    prior.require(origin is not None and prior.read(folder / "reused-build-source.json")["origin"] == origin[0],
                                  "reused_release_receipt_origin_changed")
            outcome = built["outcome"] if built else generated["outcome"]
            reason = stop_reason(case_id, outcome)
            prior.write(folder / "status.json", {"outcome": outcome, "reason": reason,
                        "build_reused_from_scope": built.get("build_reused_from_scope") if built else None})
        except (prior.StageUncertain, TrialProxyBlocked, OSError, ValueError, KeyError, TypeError,
                subprocess.SubprocessError) as exc:
            prior.write(stop, {"reason": "release_infrastructure_or_identity_stop", "case_id": case_id,
                               "detail": str(exc)}, exclusive=True)
            return 2
        if reason:
            prior.write(stop, {"reason": reason, "case_id": case_id, "outcome": outcome}, exclusive=True)
            return 2
    return 0


def run(config, config_sha, auth, origins):
    from .evidence_release_budget import ReleaseBudget

    output = config["output"]
    native, guest, legacy, money = prior.frozen_legacy(config)
    admission = prior.read(prior.verify_ref(config["provider_admission"]))
    pricing_expiry = verify_provider_admission(admission, datetime.now(timezone.utc))
    guest._verify_interpreter({"generic_hosted": {"guest": {"python": config["python"]["path"], "version": "3.11.9",
                              "platform": "Linux", "executable_sha256": config["python"]["sha256"]}}})
    prior.require(legacy._off_peak(datetime.now(timezone.utc)), "release_requires_offpeak_window")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = output / "STOP"

    def check_dispatch():
        prior.require(not stop.exists(), "release_stop_active")
        prior.require(datetime.now(timezone.utc) < min(datetime.fromisoformat(auth["expires_at"]), pricing_expiry),
                      "release_execution_authorization_expired")

    def credential():
        key = guest._credential_loader()
        identity = sha256(b"evidence-release061-deepseek-credential-v1\0" + key.encode("utf-8")).hexdigest()
        prior.require(identity == admission["account_identity_sha256"], "release_provider_account_changed")
        official_model_metadata(legacy, key)
        return key

    with money.locked_file(output / "trial.lock"):
        freeze = output / "freeze.json"
        check_dispatch()
        prior.require(not freeze.exists(), "release_trial_already_started_observe_only")
        try:
            budget = ReleaseBudget(config["authority_root"], output, config["budget_authorization"])
            prior.require(not budget.legacy_project_gate
                          and budget.identity["authorization_sha256"] == auth["budget_authorization_sha256"],
                          "release_budget_authorization_changed_before_start")
            with budget.lease():
                prior.check_local_routes(config, output)
                check_dispatch()
                submission = verify_official_own_smoke(config["official_package"], config["official_own_smoke"],
                                                       datetime.now(timezone.utc))
                prior.require(submission == auth["official_submission_id"], "official_own_smoke_changed_before_start")
                agent = extract_package(config, guest)
                prior.write(freeze, {"scope": SCOPE, "config_sha256": config_sha, "authorization": auth,
                                     "official_package": config["official_package"],
                                     "official_own_smoke": config["official_own_smoke"]}, exclusive=True)
                proxy = budget.trial_proxy(legacy, credential, check_dispatch=check_dispatch)
                code = run_cases(config, config_sha, origins, agent, native, proxy, check_dispatch,
                                 check_case_start=budget.require_release_window)
                ledger = output / "model-proxy/trial-ledger.json"
                if ledger.is_file():
                    prior.write(output / "budget-snapshot.json", budget.snapshot(), exclusive=True)
                    prior.write(output / "budget-handoff-terminal.json", {
                        "schema": "evidence-release-budget-terminal-v1", "scope": SCOPE,
                        "status": "completed" if code == 0 else "stopped", "ledger_sha256": prior.ref(ledger)["sha256"],
                    }, exclusive=True)
                return code
        except TrialProxyBlocked as exc:
            if not stop.exists():
                prior.write(stop, {"reason": "release_budget_infrastructure_stop", "detail": str(exc)}, exclusive=True)
            return 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--authorization", type=Path)
    args = parser.parse_args(argv)
    try:
        config, config_sha, origins = load_config(prior.plain(args.config))
        if args.check_only:
            if not config["historical_only"]:
                from .evidence_release_budget import ReleaseBudget

                ReleaseBudget(config["authority_root"], config["output"], config["budget_authorization"])
            print(json.dumps({"status": "static_check_passed", "scope": SCOPE, "config_sha256": config_sha,
                              "case_count": len(CASES), "archived_origins": len(origins),
                              "entrypoint": package_entrypoint(config["official_package"]),
                              "official_submission_id": config["official_submission_id"],
                              "historical_only": config["historical_only"],
                              "historical_current_code_refs_not_verified":
                                  sorted(HISTORICAL_CODE_REFS) if config["historical_only"] else [],
                              "model_requests": 0, "new_builds": 0}))
            return 0
        auth = authorize(config, config_sha, prior.plain(args.authorization), datetime.now(timezone.utc))
        return run(config, config_sha, auth, origins)
    except (prior.StageUncertain, TrialProxyBlocked, OSError, ValueError, KeyError, TypeError, BadZipFile,
            subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
