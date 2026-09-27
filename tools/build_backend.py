"""Host-only clean Debian builds in a pinned, preprovisioned Docker image."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from src.common import AgentError, atomic_write, digest, json_bytes, strict_json, write_json
from src.policy_guard import checked_file, inventory, no_links, relative_path
from src.repair_state import tree_digest


def copy_tree(source: Path, destination: Path) -> str:
    source, destination = no_links(source), no_links(destination)
    if destination.exists() or destination.is_relative_to(source) or source.is_relative_to(destination):
        raise AgentError("Snapshot destination must be new and separate")
    files = inventory(source)
    if not files:
        raise AgentError("Empty source snapshot")
    destination.mkdir(parents=True)
    for path in files:
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(checked_file(source, path), target)
    if inventory(source) != files or inventory(destination) != files:
        raise AgentError("Source changed while snapshotting")
    return tree_digest(files)


class DockerDebianBackend:
    validation_kind = "real"

    def __init__(self, profile: Path):
        if profile.stat().st_size > 16000:
            raise AgentError("Build profile too large")
        self.profile = strict_json(profile.read_text(encoding="utf-8"))
        required = {"schema_version", "backend_id", "image", "target_arch", "distribution", "platform", "expected_packages"}
        p = self.profile
        if type(p) is not dict or set(p) != required or p["schema_version"] != "docker-debian.1":
            raise AgentError("Invalid Docker build profile")
        if any(type(p[k]) is not str for k in required - {"expected_packages"}):
            raise AgentError("Invalid profile types")
        if not re.fullmatch(r"(?:[\w./:-]+@)?sha256:[0-9a-f]{64}", p["image"]):
            raise AgentError("Build image must be pinned by SHA-256")
        platforms = {"amd64": "linux/amd64", "arm64": "linux/arm64", "riscv64": "linux/riscv64"}
        if platforms.get(p["target_arch"]) != p["platform"]:
            raise AgentError("Target architecture/platform mismatch")
        if (type(p["expected_packages"]) is not list or not p["expected_packages"] or
                any(type(n) is not str or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", n) for n in p["expected_packages"])):
            raise AgentError("Expected Debian package names required")
        self.backend_id = p["backend_id"]
        self.environment = {k: p[k] for k in ("backend_id", "image", "target_arch", "distribution", "platform")}
        self.environment["command"] = ["dpkg-buildpackage", "-us", "-uc", "-b"]
        self.environment["expected_packages"] = p["expected_packages"]
        self.environment["build_env"] = {"HOME": "/tmp", "OMP_NUM_THREADS": "4",
            "PYTHONDONTWRITEBYTECODE": "1", "DEB_BUILD_OPTIONS": "", "DEB_BUILD_PROFILES": ""}
        self.environment["log_collection"] = "merged-streams.1"

    def preflight(self):
        try:
            subprocess.run(["docker", "info"], check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)
            output = subprocess.check_output(["docker", "image", "inspect", self.profile["image"]], timeout=15)
            image = strict_json(output.decode())[0]
        except (OSError, subprocess.SubprocessError, AgentError, IndexError):
            raise AgentError("verification_unavailable: Docker engine or pinned image unavailable") from None
        aliases = {"amd64": "amd64", "arm64": "arm64", "riscv64": "riscv64"}
        if aliases.get(image.get("Architecture")) != self.profile["target_arch"]:
            raise AgentError("verification_unavailable: image architecture mismatch")
        for entry in image.get("Config", {}).get("Env", []):
            if entry.startswith(("DEB_BUILD_OPTIONS=", "DEB_BUILD_PROFILES=")) and re.search(r"nocheck|notest", entry):
                raise AgentError("verification_unavailable: image disables tests")
        try:
            release = subprocess.check_output(["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--entrypoint", "/bin/cat",
                self.profile["image"], "/etc/os-release"], timeout=30).decode()
        except (OSError, subprocess.SubprocessError):
            raise AgentError("verification_unavailable: image distribution cannot be checked") from None
        fields = dict(line.split("=", 1) for line in release.splitlines() if "=" in line)
        actual_distribution = fields.get("ID", "").strip('"') + ":" + fields.get("VERSION_CODENAME", "").strip('"')
        if actual_distribution != self.profile["distribution"]:
            raise AgentError("verification_unavailable: image distribution mismatch")
        self.environment["image_id"] = image["Id"]
        self.environment["checked_distribution"] = actual_distribution
        return self.environment

    @staticmethod
    def base_result(request, status, code=None, terminal=False):
        return {k: request[k] for k in ("task_id", "candidate_sha256", "environment_sha256", "target_arch", "backend_id")} | {
            "status": status, "exit_code": code, "terminal": terminal, "log_complete": terminal,
            "artifacts": [], "artifacts_checked": False, "validation_kind": "real"}

    def _inspect(self, task_id):
        completed = subprocess.run(["docker", "inspect", task_id], capture_output=True, timeout=15)
        if completed.returncode:
            return None
        return strict_json(completed.stdout.decode())[0]

    def _finish(self, request, directory):
        info = self._inspect(request["task_id"])
        if not info or info["State"].get("Running") or info["State"].get("Status") == "created":
            return self.base_result(request, "pending")
        logs = subprocess.run(["docker", "logs", request["task_id"]], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=15)
        atomic_write(directory / "build.log", logs.stdout)
        if logs.returncode:
            result = self.base_result(request, "pending")
            write_json(directory / "build-result.json", result)
            return result  # Query again; missing logs must not masquerade as complete evidence.
        state = info["State"]
        code = state.get("ExitCode")
        if state.get("OOMKilled") or state.get("Error"):
            result = self.base_result(request, "infrastructure_error", code, True)
        else:
            result = self.base_result(request, "succeeded" if code == 0 else "failed", code, True)
        if code == 0:
            artifacts, packages = [], set()
            for path in sorted((directory / "build").glob("*.deb")):
                if path.is_symlink() or not path.is_file():
                    raise AgentError("Invalid package artifact")
                relative = "/build/" + path.name
                output = subprocess.check_output([
                    "docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only", "--cap-drop", "ALL",
                    "--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m", "--mount",
                    f"type=bind,src={directory / 'build'},dst=/build,readonly",
                    "--entrypoint", "/usr/bin/dpkg-deb", self.profile["image"], "-f", relative,
                    "Package", "Architecture"], timeout=30).decode()
                fields = dict(line.split(": ", 1) for line in output.splitlines() if ": " in line)
                arch = fields.get("Architecture")
                if arch not in {request["target_arch"], "all"}:
                    raise AgentError("Artifact architecture mismatch")
                packages.add(fields.get("Package"))
                artifacts.append({"path": path.name, "sha256": digest(path.read_bytes()), "architecture": arch})
            if not set(self.profile["expected_packages"]).issubset(packages):
                result = self.base_result(request, "infrastructure_error", 0, True)
            else:
                result.update(artifacts=artifacts, artifacts_checked=True)
        write_json(directory / "build-result.json", result)
        return result

    def submit(self, request: dict, source: Path, directory: Path, timeout: float):
        directory = no_links(directory)
        if not re.fullmatch(r"bb043-[a-f0-9]{12}-[0-9]{3}", request["task_id"]):
            raise AgentError("Invalid container task identity")
        if tree_digest(inventory(source)) != request["candidate_sha256"]:
            raise AgentError("Candidate changed before build")
        for name in ("debian/control", "debian/rules", "debian/changelog"):
            checked_file(source, name)
        copy_tree(source, directory / "build" / "source")
        mount = str(directory / "build")
        if "," in mount:
            raise AgentError("Docker mount path contains comma")
        command = ["docker", "create", "--pull", "never", "--name", request["task_id"], "--platform", self.profile["platform"],
                   "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                   "--pids-limit", "1024", "--memory", "8g", "--cpus", "4",
                   "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g", "--mount", f"type=bind,src={mount},dst=/build",
                   "--workdir", "/build/source"]
        if hasattr(os, "getuid"):
            command.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
        for key, value in self.environment["build_env"].items():
            command.extend(["--env", key + "=" + value])
        command.extend(["--entrypoint", "/usr/bin/dpkg-buildpackage", self.profile["image"], "-us", "-uc", "-b"])
        created = subprocess.run(command, capture_output=True, timeout=30)
        if created.returncode:
            atomic_write(directory / "build.log", b"Docker container creation failed\n")
            return self.base_result(request, "infrastructure_error", terminal=True)
        try:
            with (directory / "build.log").open("wb") as stream:
                subprocess.run(["docker", "start", "--attach", request["task_id"]], stdout=stream,
                               stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                subprocess.run(["docker", "stop", "--time", "10", request["task_id"]],
                               capture_output=True, timeout=20, check=True)
                result = self._finish(request, directory)
                result.update(status="timeout", artifacts=[], artifacts_checked=False, log_complete=False)
                write_json(directory / "build-result.json", result)
                return result
            except (OSError, subprocess.SubprocessError):
                return self.base_result(request, "pending")
        return self._finish(request, directory)

    def query(self, request: dict, directory: Path):
        result = directory / "build-result.json"
        if result.is_file():
            value = strict_json(result.read_text(encoding="utf-8"))
            for artifact in value.get("artifacts", []):
                relative_path(artifact["path"])
                path = checked_file(directory / "build", artifact["path"])
                if digest(path.read_bytes()) != artifact["sha256"]:
                    raise AgentError("Artifact changed since build result")
            if value.get("terminal") and value.get("status") != "pending":
                return value
        # Never relaunch an uncertain request on resume.
        return self._finish(request, directory)
