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
RECOVERED_ATTEMPT = "899f3de8639446f0aa8c57db72d2b20e"
FIRST_CONTINUATION = "11fa12b65ae5f7a89e1db91bd941a6a6b5964f0f1d14695f2e6961b885cf0fc0"
FIRST_FREEZE = "ce049d9fefe5b644f23d501126f526b0453141162f9edc1d091500cbffaffa6b"
FIRST_STOP = "e591d650c716beb0b84ae1362da8fcc64b030af1ae58c9922e68445a7d49034d"
FIRST_LEDGER = "546e6aa8f0095a93ae9e138f6ed3821c4566a64061412a8261260e2229bc4e4b"
RECHECK_VM_REQUEST = "3f6d1dc9371318a686d12d758fec1ce8ea777541f61f3a62c03614048f95dbde"
RECHECK_VALIDATION_REQUEST = "f22f91cd68876b7f007ff62845027a7e0c0eb9eda75165809bef5297e7bafda6"
RECHECK_PENDING_BUILD = "c4bab1bb67d2bfb5f53f097e60bc8cb7d11f31e5578240c9c533fdf3dbf21848"
RECOVERED_TERMINAL = "4a95cb24344500c9b2f4aae969b1c9b6c1c99af1469d845f8b8cf3f98eeef1a0"


def parent_root(config, output):
    previous = config["continuation"]["previous_config"]
    require(previous["sha256"] == PARENT_CONFIG, "unrecognized_continuation_parent")
    prior = read(verify_ref(previous))
    refreshed = {"runner", "validator", "output", "balance_receipt", "account_model_receipt", "pricing_verified_at"}
    require(set(config) == set(prior) | {"continuation", "transport"}
            and all(config[key] == prior[key] for key in prior.keys() - refreshed), "original_trial_contract_changed")
    old = plain(prior["output"])
    suffix = "-continuation-after-readback" if "terminal_recovery" in config["continuation"] else "-continuation"
    require(output == old.with_name(old.name + suffix), "continuation_output_not_separate")
    return old


def locked_parent(config, output, native, money, locks):
    old = parent_root(config, output)
    locks.enter_context(money.locked_file(old / "trial.lock"))
    first = old.with_name(old.name + "-continuation")
    recovery = config["continuation"].get("terminal_recovery")
    if recovery is not None:
        locks.enter_context(money.locked_file(first / "trial.lock"))
    parent = load_parent(config, old, native)
    if recovery is not None:
        parent["recovered_eeg"] = load_recovered_eeg(first, config, recovery, parent["ledger"])
    return parent


def load_recovered_eeg(first, config, recovery, parent_ledger):
    if __package__:
        from .evidence_trial_validate import ROOT, load_runner, verify_result
    else:
        from evidence_trial_validate import ROOT, load_runner, verify_result

    folder = first / "cases" / EEG / "H"
    original_vm_request = folder / "vm-request.json"
    first_ledger = first / "model-proxy/trial-ledger.json"
    frozen = ((first / "freeze.json", FIRST_FREEZE), (first / "STOP", FIRST_STOP),
              (first_ledger, FIRST_LEDGER), (original_vm_request, RECHECK_VM_REQUEST),
              (folder / "validation-request.json", RECHECK_VALIDATION_REQUEST),
              (folder / "build-receipt.json", RECHECK_PENDING_BUILD))
    for path, sha256 in frozen:
        require(ref(path)["sha256"] == sha256, "first_continuation_evidence_changed:" + path.name)
    require(read(first / "freeze.json")["config_sha256"] == FIRST_CONTINUATION
            and read(first / "STOP") == {"case_id": EEG, "arm": "H", "reason": "unverified"}
            and read(first_ledger) == parent_ledger
            and not any((first / "cases" / row["case_id"] / arm / "agent-intent.json").exists()
                        for row in config["cases"] for arm in "HAD")
            and not any((first / "model-proxy/audit").glob("*")), "first_continuation_evidence_changed")

    recovered = folder / ("recovered-" + RECOVERED_ATTEMPT)
    proof_path = verify_ref(recovery, recovered)
    require(proof_path == recovered / "recovery.json", "unexpected_same_attempt_recovery_path")
    proof = read(proof_path)
    require(proof["schema"] == "buildbench-had-same-attempt-recovery-v1"
            and verify_ref(proof["vm_request"], folder) == original_vm_request, "recovery_request_unbound")
    terminal = verify_ref(proof["terminal"], recovered)
    raw_terminal = verify_ref(proof["raw_terminal"], recovered)
    require(terminal == recovered / "vm/receipt.json" and raw_terminal == recovered / "raw-terminal.json"
            and proof["terminal"]["sha256"] == proof["raw_terminal"]["sha256"] == RECOVERED_TERMINAL,
            "unexpected_terminal_readback_path")
    request, raw = read(original_vm_request)["vm_request"], read(raw_terminal)
    require(request["attempt_id"] == RECOVERED_ATTEMPT and request["candidate_hash"] == CANDIDATE
            and raw == read(terminal), "same_attempt_terminal_changed")
    bridge, authority = load_runner()
    result = verify_result(bridge, request, raw, terminal.parent)
    require(result["outcome"] == "success" and result["required_tests_passed"] is True
            and result["artifacts_passed"] is True, "same_attempt_acceptance_unverified")

    serial = plain(ROOT + "/environment/official-validator-vm-20261023/runner-serial")
    with authority.host_lock(serial.with_suffix(".lock")):
        state = read(serial.with_suffix(".json"))
        matches = [record for record in state["completed"] if record["identity"]["attempt_id"] == RECOVERED_ATTEMPT]
        require(state["active"] is None and matches == [proof["host_record"]], "same_attempt_host_claim_unresolved")
        record = matches[0]
        require(record["identity"] == {key: request[key] for key in ("attempt_id", "case_id", "round", "candidate_hash")}
                and record["terminal_evidence"] == {"path": str(terminal), "sha256": ref(terminal)["sha256"],
                                                     "schema": raw["schema"], "status": raw["status"],
                                                     "returncode": raw["returncode"]}
                and record["probe"] == {"source": "host_transport", "complete": True,
                                         "processes": [], "containers": []}, "same_attempt_host_receipt_changed")
    return {"proof": recovery, "result": result}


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
    if "recovered_eeg" in parent:
        recovered = parent["recovered_eeg"]
        proof = recovered["proof"]
        binding["same_attempt_recovery"] = proof["sha256"]
        evidence = folder / "same-attempt-recovery.json"
        observed = {**recovered["result"], "recovered_attempt": RECOVERED_ATTEMPT}

        def record_recovery():
            write(evidence, proof, exclusive=True)
            return {**observed, "evidence": [ref(evidence)]}

        saved = stage_once(folder, "build", binding, record_recovery)
        require(read(evidence) == proof and saved == {**observed, "evidence": [ref(evidence)]},
                "same_attempt_record_changed")
        return saved
    authorization = {"infrastructure_restored": True, "previous_attempts": [previous]}
    return stage_once(folder, "build", binding,
                      lambda: validate(config, row, folder, exported, workspace=plain(parent["workspace"]),
                                       revalidation=authorization))
