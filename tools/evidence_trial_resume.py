"""One authorized continuation of the original five-case experiment."""
from collections import Counter
from decimal import Decimal
import hashlib
from pathlib import Path
import tarfile

if __package__:
    from .evidence_trial import digest, plain, read, ref, require, stage_once, verify_ref, write
else:
    from evidence_trial import digest, plain, read, ref, require, stage_once, verify_ref, write


PARENT_CONFIG = "d9aee6ac091cddf18eb3d4d1aa77d7c2d52f27169c3b2b8dd104d7f9650be498"
PARENT_ARCHIVE = "5c868ae91938e3ce8a4cc41597a62b16c15b1ee6b24375bab18b8284715b101b"
EEG = "launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17"
CANDIDATE = "957f68b203e85ce90c5658bb2ea35b29770ee0d742c8fa961f56f2a3cb74e46a"
OLD_ATTEMPT = "7411861c155d4650a3ed9049b5af5b40"
OLD_RECEIPT = "3e451e8c2f9809dff322bfed3e4b80e2511cf09fef29226511ff15edbea3f7f2"
ATTACHMENT_ERROR = b"source_POSIX_mode_changed:eegdev_0.2-8.1.debian.tar.xz"


def parent_root(config, output):
    previous = config["continuation"]["previous_config"]
    require(previous["sha256"] == PARENT_CONFIG, "unrecognized_continuation_parent")
    prior = read(verify_ref(previous))
    refreshed = {"runner", "validator", "output", "balance_receipt", "account_model_receipt", "pricing_verified_at"}
    require(set(config) == set(prior) | {"continuation", "transport"}
            and all(config[key] == prior[key] for key in prior.keys() - refreshed), "original_trial_contract_changed")
    old = plain(prior["output"])
    require(output == old.with_name(old.name + "-continuation"), "continuation_output_not_separate")
    return old


def load_parent(config, old, native):
    continuation = config["continuation"]
    require(continuation["archive"]["sha256"] == PARENT_ARCHIVE, "continuation_archive_not_pinned")
    archived = verify_ref(continuation["archive"])
    upload = read(verify_ref(continuation["upload_preflight"]))
    require(upload["schema"] == "buildbench-had-sftp-permission-preflight-v1"
            and upload["candidate_sha256"] == CANDIDATE
            and upload["transport_source_sha256"] == config["transport"]["sha256"]
            and upload["pinned_ssh"] is True and upload["scratch_removed"] is True
            and upload["worker_launches"] == upload["target_builds"] == upload["model_requests"] == 0,
            "candidate_upload_preflight_missing")
    rows = config["cases"]
    require(len(rows) == 5 and rows[3]["case_id"] == EEG, "continuation_case_order_changed")
    folder = old / "cases" / EEG / "H"
    ledger = old / "model-proxy/trial-ledger.json"
    fixed = [old / "freeze.json", old / "STOP", ledger, folder / "agent-receipt.json",
             folder / "build-receipt.json", folder / "vm-request.json", folder / "vm/receipt.json",
             folder / "vm/check.log"]
    fixed += [old / "cases" / row["case_id"] / "status.json" for row in rows[:4]]
    with tarfile.open(archived) as package:
        for path in fixed:
            member = old.name + "/" + path.relative_to(old).as_posix()
            require(ref(path)["sha256"] == hashlib.sha256(package.extractfile(member).read()).hexdigest(),
                    "continuation_parent_evidence_changed:" + path.name)
    require(read(old / "freeze.json")["config_sha256"] == PARENT_CONFIG
            and read(old / "STOP") == {"case_id": EEG, "arm": "H", "reason": "blocked"},
            "continuation_stop_not_the_authorized_block")
    for row in rows[:3]:
        status = read(old / "cases" / row["case_id"] / "status.json")
        require(status["verdict"] == "complete", "parent_pair_not_terminal")
    require(read(old / "cases" / EEG / "status.json")["outcomes"] == {"H": "blocked"},
            "unexpected_earlier_eeg_execution")
    require(not any((old / "cases" / row["case_id"] / arm / "agent-intent.json").exists()
                    for row, arms in ((rows[3], "AD"), (rows[4], "HAD")) for arm in arms),
            "remaining_arm_already_started_in_parent")
    prior = read(ledger)
    require(len(prior["arms"]) == 10 and len(prior["intents"]) == 100 and prior["halt_reason"] is None
            and all(row["status"] == "ended" for row in prior["arms"].values())
            and all(row["status"] == "settled" for row in prior["intents"].values())
            and sum(Decimal(row["actual_cny"]) for row in prior["intents"].values()) == Decimal("0.71911536"),
            "parent_ledger_not_reconciled")
    require(set(prior["arms"]) == {row["case_id"] + ":" + arm for row in rows[:3] for arm in "HAD"} | {EEG + ":H"},
            "unexpected_parent_model_arm")
    terminal = read(folder / "vm/receipt.json")
    vm_request = read(folder / "vm-request.json")["vm_request"]
    require(terminal["attempt_id"] == vm_request["attempt_id"] == OLD_ATTEMPT
            and terminal["candidate_hash"] == vm_request["candidate_hash"] == CANDIDATE
            and ref(folder / "vm/receipt.json")["sha256"] == OLD_RECEIPT
            and terminal["status"] == "environment_failure" and terminal["phase"] == "check"
            and terminal["build_exit_code"] is None and terminal["final_probe"]["complete"] is True
            and terminal["final_probe"]["processes"] == terminal["final_probe"]["containers"] == []
            and ATTACHMENT_ERROR in (folder / "vm/check.log").read_bytes(), "parent_infrastructure_failure_not_bound")
    generated = read(folder / "agent-receipt.json")["result"]
    require(generated["outcome"] == "candidate" and generated["export"]["source_tree_sha256"] == CANDIDATE,
            "parent_agent_did_not_deliver_bound_candidate")
    for item in generated["evidence"]:
        verify_ref(item, folder)
    workspace = folder / "workspace"
    for tree in (workspace / "work/repo/input", folder / "policy-replay/replay/input"):
        require(native._digest(native.tree_state(tree)) == CANDIDATE, "parent_candidate_tree_changed")
    delivery = generated["export"]["source_package"]["delivery"]
    staged = [{"name": Path(delivery["dsc"]).name, "sha256": delivery["dsc_sha256"],
               "bytes": Path(delivery["dsc"]).stat().st_size}] + delivery["source_files"]
    require(sorted(staged, key=lambda item: item["name"]) == vm_request["source_files"],
            "parent_candidate_source_package_changed")
    require([{key: row[key] for key in ("name", "bytes", "sha256")} for row in upload["source_files"]]
            == vm_request["source_files"] and all(row["ordinary_file"] is True and row["mode_before_chmod"] == "0o664"
            and row["mode_after_chmod"] == "0o644" and row["actual_bytes"] == row["bytes"]
            and row["readback_sha256"] == row["sha256"] for row in upload["source_files"]),
            "upload_preflight_did_not_match_old_candidate")
    return {"ledger": prior, "workspace": str(workspace), "export": generated["export"],
            "old_attempt": OLD_ATTEMPT, "old_receipt_sha256": OLD_RECEIPT}


def seed_ledger(path, parent, remaining=()):
    folders = {identity: path.parent.parent / "cases" / identity.rsplit(":", 1)[0] / identity[-1]
               for identity in remaining}
    started = [identity for identity, folder in folders.items()
               if any((folder / name).exists() for name in ("agent-intent.json", "agent-receipt.json"))]
    audits = set((path.parent / "audit").iterdir()) if (path.parent / "audit").exists() else set()
    if not path.exists():
        require(not started and not audits, "missing_ledger_with_existing_model_evidence")
        write(path, parent, exclusive=True)
    current = read(path)
    for key in ("arms", "intents"):
        require(all(current[key].get(item) == row for item, row in parent[key].items()),
                "prior_model_ledger_changed")
    require(all(current[key] == value for key, value in parent.items() if key not in {"arms", "intents", "halt_reason"}),
            "prior_model_ledger_identity_changed")
    if not remaining:
        return
    require(started == list(remaining[:len(started)]) and set(current["arms"]) - set(parent["arms"]) == set(started),
            "continuation_model_arm_history_changed")
    new_intents = {key: row for key, row in current["intents"].items() if key not in parent["intents"]}
    require({directory.name for directory in audits} == set(new_intents), "continuation_request_audit_missing")
    sent = {identity: Counter() for identity in started}
    for key, row in new_intents.items():
        require(row["arm"] in sent and row["status"] == "settled", "continuation_model_intent_unresolved")
        receipt = read(path.parent / "audit" / key / "receipt.json")
        require(receipt["intent_id"] == key and receipt["arm"] == row["arm"]
                and receipt["response"]["wire_sha256"] == row["response_wire_sha256"]
                and receipt["upstream_request"]["wire_sha256"] == row["upstream_request_sha256"],
                "continuation_request_receipt_changed")
        sent[row["arm"]][receipt["agent_request"]["wire_sha256"]] += 1
    for identity in started:
        folder = folders[identity]
        require(current["arms"][identity]["status"] == "ended" and (folder / "agent-receipt.json").is_file(),
                "continuation_agent_stage_incomplete")
        report = read(folder / "workspace/output/runtime-state/run-report.json")
        require(sent[identity] == Counter(row["body_sha256"] for row in report["requests"] if row["sent"] is True),
                "continuation_agent_requests_not_reconciled")


def recheck_eeg(config, row, folder, parent, validate):
    exported = parent["export"]
    previous = {"attempt_id": parent["old_attempt"], "receipt_sha256": parent["old_receipt_sha256"]}
    binding = {"case_id": row["case_id"], "arm": "H", "candidate": exported["source_tree_sha256"],
               "contract": digest(row["validation"]), "previous": previous}
    authorization = {"infrastructure_restored": True, "previous_attempts": [previous]}
    return stage_once(folder, "build", binding,
                      lambda: validate(config, row, folder, exported, workspace=plain(parent["workspace"]),
                                       revalidation=authorization))
