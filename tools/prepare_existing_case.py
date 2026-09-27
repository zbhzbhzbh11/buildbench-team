"""Reuse cached development images; freshly unpack a released Case, never a repair."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path

from tools.iteration_controller import AGENT
from src.common import AgentError, atomic_write, digest, json_bytes, strict_json, write_json
from src.policy_guard import checked_file, no_links, read_text
from tools.build_backend import DockerDebianBackend


def cached_image(reference):
    try:
        value = strict_json(subprocess.check_output(["docker", "image", "inspect", reference], timeout=20).decode())[0]
    except (OSError, subprocess.SubprocessError, AgentError, IndexError):
        raise AgentError("Cached image unavailable; no image will be downloaded or rebuilt") from None
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value.get("Id", "")):
        raise AgentError("Cached image has invalid identity")
    if value.get("Os") != "linux" or value.get("Architecture") != "amd64":
        raise AgentError("Existing extraction/build setup currently requires Linux amd64")
    return value["Id"]


def prepare_existing(case, historical_report, inputs):
    case, historical_report, inputs = map(no_links, (case, historical_report, inputs))
    if inputs.exists() or str(inputs).startswith("/mnt/") or inputs.is_relative_to(case):
        raise AgentError("Inputs destination must be new and on the WSL native filesystem")
    metadata = strict_json(checked_file(case, "case.json").read_text(encoding="utf-8"))
    checksums = strict_json(checked_file(case, "checksums/source-input.sha256.json").read_text(encoding="utf-8"))
    report = strict_json(historical_report.read_text(encoding="utf-8"))
    if (type(metadata) is not dict or type(checksums) is not dict or type(report) is not dict or
            len(json_bytes(metadata)) > 16000 or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", metadata.get("case_id", ""))):
        raise AgentError("Invalid released Case data")
    if checksums.get("case_id") != metadata["case_id"] or report.get("manifest", {}).get("case_id") != metadata["case_id"]:
        raise AgentError("Historical environment does not belong to this released Case")
    if report.get("manifest", {}).get("integrity") != "verified":
        raise AgentError("Historical source integrity was not verified")
    entries = checksums.get("files")
    if type(entries) is not list or not entries:
        raise AgentError("Source input checksums required")
    source_input = checked_file(case, "case.json").parent / "source" / "input"
    verified_inputs = []
    for entry in entries:
        name = entry.get("path", "")
        if "/" in name or "\\" in name:
            raise AgentError("Expected flat Debian source inputs")
        path = checked_file(source_input, name)
        sha = digest(path.read_bytes())
        if sha != entry.get("sha256") or path.stat().st_size != entry.get("bytes"):
            raise AgentError("Released source archive checksum mismatch")
        verified_inputs.append({"path": name, "sha256": sha, "bytes": path.stat().st_size})
    dsc = list(source_input.glob("*.dsc"))
    if len(dsc) != 1 or dsc[0].name not in {e["path"] for e in verified_inputs}:
        raise AgentError("One checksum-verified Debian source descriptor required")
    if "," in str(source_input) or "," in str(inputs):
        raise AgentError("Docker mount path contains comma")
    image_id = report.get("builder_image", {}).get("image_id", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise AgentError("Historical builder image must have exact SHA-256")
    builder = cached_image(image_id)
    extractor = cached_image("buildbench-local-source-tools:0.1")
    if metadata.get("platform", {}).get("target_arch") not in {"amd64", "x86_64"}:
        raise AgentError("Existing local image does not match Case architecture")
    inputs.mkdir(parents=True)
    command = ["docker", "run", "--rm", "--pull", "never", "--platform", "linux/amd64",
               "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", f"{os.getuid()}:{os.getgid()}", "--env", "HOME=/tmp",
               "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m",
               "--mount", f"type=bind,src={source_input},dst=/input,readonly",
               "--mount", f"type=bind,src={inputs},dst=/output",
               "--entrypoint", "/usr/bin/dpkg-source", extractor, "-x", "/input/" + dsc[0].name, "/output/source"]
    with (inputs / "extraction.log").open("wb") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, timeout=120)
    if result.returncode:
        raise AgentError("Source extraction failed; preserved extraction.log")
    control = read_text(inputs / "source", "debian/control")[1]
    packages = re.findall(r"^Package:\s*([a-z0-9][a-z0-9+.-]*)\s*$", control, re.MULTILINE)
    if not packages:
        raise AgentError("No declared binary packages")
    platform = metadata["platform"]
    profile = {"schema_version": "docker-debian.1", "backend_id": "existing-local-debian",
               "image": builder, "target_arch": "amd64", "platform": "linux/amd64",
               "distribution": platform["distribution"] + ":" + platform["series"], "expected_packages": packages}
    write_json(inputs / "build-profile.json", profile)
    DockerDebianBackend(inputs / "build-profile.json").preflight()
    write_json(inputs / "case.json", metadata)
    atomic_write(inputs / "target-failure.log", checked_file(case, "logs/target-failure.log").read_bytes())
    write_json(inputs / "reuse-manifest.json", {"case_id": metadata["case_id"], "case_directory": str(case),
               "historical_report": str(historical_report), "historical_report_sha256": digest(historical_report.read_bytes()),
               "builder_image": builder, "extractor_image": extractor, "source_inputs": verified_inputs,
               "source_origin": "fresh dpkg-source extraction of checksum-verified released archives",
               "official_score": False})
    return metadata["case_id"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--historical-report", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        print("Prepared existing environment: " + prepare_existing(args.case, args.historical_report, args.inputs))
        return 0
    except (AgentError, OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        print(str(exc) if isinstance(exc, AgentError) else "Existing environment preparation failed")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
