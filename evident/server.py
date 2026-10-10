import os
import json
import shutil
import difflib
import time
import tarfile
import zipfile
import builtins
import functools
import sys
import hashlib
import uuid
import stat
from pathlib import Path
from typing import Literal, get_args

EnvironmentQueryKind = Literal['dependencies', 'files', 'python_api', 'pkgconfig', 'header', 'prepared_file']

# MCP stdio uses stdout for JSON-RPC frames. Tool diagnostics must not print to
# stdout, or the client will try to parse them as protocol messages.
builtins.print = functools.partial(builtins.print, file=sys.stderr, flush=True)

from mcp.server.fastmcp import FastMCP
import pandas as pd
from tools.analysis_and_repair.anomaly_detection import RunAnomalyDetection
from tools.analysis_and_repair.arch_know_search import architecture_knowledge_retriever
from tools.analysis_and_repair.historical_case import historical_case_retriever
from tools.analysis_and_repair.localize_structure import get_project_structure_from_local
from tools.analysis_and_repair.dependency_constrain import spec_parser_main
from tools.validation.check_build_res import check_main, check_main_result
from tools.validation.upload_files import main_upload
from config_utils import get_validator_backend, get_path, load_config
from tools.dataset.preflight import inspect_package
from tools.repair.archive_io import extract_checked, repack_checked, save_json
from tools.repair.edit_guard import edited_text, review_change


mcp = FastMCP("auto_repair_server")
server_state = {
    "modification_history": {},  # {package_name: [{file_path, diff, timestamp}, ...]}
    "tool_call_history": {},  # {package_name: [(tool_name, args_key), ...]}
    "tool_cache": {},  # {package_name: {call_key: result, ...}}
    "active_workspaces": {},  # {package_name: source directory}
    "active_run_roots": {},  # {package_name: immutable run root}
    "initial_hashes": {},  # {package_name: input tree hash}
    "build_results": {},  # {package_name: [structured candidate results]}
    "latest_logs": {},  # {package_name: current failed build log}
    "original_texts": {},  # tool-owned baseline for spec/patch checks
    "original_inputs": {},
    "repair_intents": {},
    "probe_counts": {},
    "diagnostics": {},
    "migration_evidence": {},
}


def _active_workspace_for(raw_path: str):
    """Resolve a model path only inside an active copy, rejecting symlinks."""
    requested = Path(raw_path)
    if not requested.is_absolute():
        return None
    target = requested.resolve(strict=True)
    for package_name, root in server_state["active_workspaces"].items():
        workspace = Path(root)
        if target == workspace or target.is_relative_to(workspace):
            current = workspace
            try:
                parts = requested.relative_to(workspace).parts
            except ValueError:
                return None
            if ".." in parts:
                return None
            for part in parts:
                current = current / part
                if current.is_symlink():
                    return None
            return package_name, workspace, target
    return None


@mcp.tool()
def init_package_environment_tool(base_dir: str, package_name: str, temp_work_dir: str, result_dir: str) -> str:
    """
    Initializes the package's temporary working environment and copies the original files to a temporary directory.
    Args:
        base_dir: Base directory
        package_name: Package name
        temp_work_dir: Temporary working directory
        result_dir: Result storage directory
    Returns:
        JSON string containing the initialization result
    """
    try:
        if package_name in {"", ".", ".."} or Path(package_name).name != package_name:
            return json.dumps({"success": False, "message": "Invalid package name"})
        data_root = Path(base_dir).resolve(strict=True)
        original_package_path = data_root / package_name
        if not original_package_path.is_dir() or original_package_path.is_symlink():
            return json.dumps(
                {
                    "success": False,
                    "message": f"Original package path not found: {original_package_path}",
                }
            )
        input_info = inspect_package(original_package_path)
        if input_info["status"] != "ready":
            return json.dumps({"success": False,
                               "message": f"Package input is {input_info['status']}: {input_info['reason']}"})
        case_id = hashlib.sha256(package_name.encode('utf-8')).hexdigest()[:12] if os.name == 'nt' else package_name
        run_root = Path(temp_work_dir).resolve() / case_id / uuid.uuid4().hex[:16]
        package_temp_dir = run_root / "source"
        package_temp_dir.parent.mkdir(parents=True, exist_ok=False)
        shutil.copytree(original_package_path, package_temp_dir)
        shutil.copytree(original_package_path, run_root / 'original')
        # This MCP server processes one package at a time. Revoke access to
        # earlier copies before exposing the next workspace to the model.
        server_state["active_workspaces"].clear()
        server_state["active_run_roots"].clear()
        server_state["latest_logs"].clear()
        server_state["active_workspaces"][package_name] = str(package_temp_dir.resolve())
        server_state["active_run_roots"][package_name] = str(run_root.resolve())
        server_state["modification_history"][package_name] = []
        server_state["tool_call_history"][package_name] = []
        server_state["tool_cache"][package_name] = {}
        server_state["initial_hashes"][package_name] = input_info["input_sha256"]
        server_state["build_results"][package_name] = []
        server_state['original_inputs'][package_name] = str(run_root / 'original')
        server_state['repair_intents'][package_name] = {}
        server_state['probe_counts'][package_name] = 0
        server_state['diagnostics'][package_name] = []
        server_state['migration_evidence'].pop(package_name,None)
        server_state["original_texts"][package_name] = {
            p.relative_to(package_temp_dir).as_posix(): p.read_text(encoding='utf-8')
            for p in package_temp_dir.iterdir() if p.is_file() and p.suffix in {'.spec', '.patch'}
        }
        server_state["latest_logs"].pop(package_name, None)

        result_file = os.path.join(result_dir, f"{package_name}_result.txt")

        return json.dumps(
            {
                "success": True,
                "package_temp_dir": str(package_temp_dir),
                "package_path": str(package_temp_dir),
                "result_file": result_file,
                "message": f"Initialized package environment: {package_temp_dir}",
            }
        )
    except Exception as e:
        return json.dumps(
            {"success": False, "message": f"Initialization failed: {str(e)}"}
        )


@mcp.tool()
def track_file_modification_tool(
    package_name: str,
    file_path: str,
    package_path: str,
    old_content: str,
    new_content: str,
    ) -> str:
    """
    Tracks file modification history and records differences.
    Args:
        package_name: Package name
        file_path: File path (relative path)
        package_path: Package path
        old_content: Content before modification
        new_content: Content after modification
    Returns:
        Tracking results
    """
    try:
        if package_name not in server_state["modification_history"]:
            server_state["modification_history"][package_name] = []

        old_lines = old_content.splitlines(keepends=True)
        new_lines = new_content.splitlines(keepends=True)

        # Calculate the difference
        diff = []
        for i, line in enumerate(
            difflib.unified_diff(old_lines, new_lines, lineterm="")
        ):
            if i < 3:
                continue
            if line.startswith("+"):
                diff.append(
                    {
                        "operation": "add",
                        "line_number": i - 2,
                        "content": line[1:].rstrip("\n"),
                    }
                )
            elif line.startswith("-"):
                diff.append(
                    {
                        "operation": "delete",
                        "line_number": i - 2,
                        "content": line[1:].rstrip("\n"),
                    }
                )
            elif line.startswith(" "):
                diff.append(
                    {
                        "operation": "keep",
                        "line_number": i - 2,
                        "content": line[1:].rstrip("\n"),
                    }
                )

        # Storage differences
        server_state["modification_history"][package_name].append(
            {
                "file_path": file_path,
                "diff": diff,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )

        return f"Successfully tracked modification to {file_path}"
    except Exception as e:
        return f"Error tracking modification: {str(e)}"


@mcp.tool()
def parse_build_result_tool(result_content: str, package_name: str) -> str:
    """
    Parse the build results to determine success.
    Args:
        result_content: Build result content
        package_name: Package name
    Returns:
        JSON string containing the parsed results
    """
    try:
        status = result_content.split(": ", 1)[-1]
        low = status.lower()
        # Failure keywords take precedence: e.g. "broken" contains the
        # substring "ok" and must never be treated as success.
        failure_keywords = ["broken", "failed", "failure", "unresolvable", "error"]
        success_keywords = ["succeeded", "successfully", "success", "passed"]
        if any(k in low for k in failure_keywords):
            success = False
        else:
            success = any(k in low for k in success_keywords)
        return json.dumps({"success": success, "status": status})
    except Exception:
        return json.dumps({"success": False, "status": "Unknown (parse error)"})


@mcp.tool()
def update_prompt_with_history_tool(
    package_name: str, package_path: str, build_attempt: int, formatted_prompt: str
) -> str:
    """
    Update prompt, including modification history.
    Args:
        package_name: Package name
        package_path: Package path
        build_attempt: Number of build attempts
        formatted_prompt: Formatted system prompt
    Returns:
        JSON string containing the updated message list
    """
    current_prompt = (
        f"Please analyze and repair package {package_name} in: {package_path}. "
    )
    current_prompt += "All modifications must be done in the temporary directory. "

    # Add historical modification records
    if build_attempt > 1:
        prev_modifications = server_state["modification_history"].get(package_name, [])
        if prev_modifications:
            current_prompt += "\n\nPrevious modifications:\n"
            for mod in prev_modifications:
                current_prompt += f"File: {mod['file_path']}\n"
                current_prompt += "Changes:\n"
                for change in mod["diff"]:
                    op = change["operation"]
                    line = change["line_number"]
                    content = change["content"][:200]
                    current_prompt += f"- Line {line} ({op}): {content}\n"
                current_prompt += "\n"
        current_prompt += f"After {build_attempt - 1} attempts, build still failed. "
        current_prompt += (
            "Analyze previous modifications and failures, then provide new repair plan."
        )

    return json.dumps(
        {
            "messages": [
                {"role": "system", "content": formatted_prompt},
                {"role": "user", "content": current_prompt},
            ]
        }
    )


@mcp.tool()
def get_file_content_tool(file_path: str) -> str:
    """
    Get file contents
    Args:
        file_path: Absolute file path
    Returns:
        File contents
    """
    try:
        active = _active_workspace_for(file_path)
        target = Path(file_path).resolve(strict=True)
        if active is None and str(target) not in server_state["latest_logs"].values():
            return f"Error: File is outside the active package run - {file_path}"
        if active is not None:
            latest = server_state["latest_logs"].get(active[0])
            is_old_log = (target.name.startswith("obs_log_") or target.name == "log_failed.txt"
                          or target.suffix == ".log")
            if latest and is_old_log and target != Path(latest).resolve():
                return f"Error: Only the latest bound build log may be read - {file_path}"
        if not target.is_file():
            return f"Error: File not found - {file_path}"
        with target.open("r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        return f"Error reading file: {str(e)}"


@mcp.tool()
def check_repeat_tool_call(
    tool_name: str, args_key: str, max_repeat: int, package_name: str
) -> str:
    """
    Check if the tool call is repeated
    Args:
        tool_name: Tool name
        args_key: Argument key
        max_repeat: Maximum repeat count
        package_name: Package name
    Returns:
        JSON string containing the check results
    """
    # The client already includes the tool name in args_key; the history tool
    # stores that same string, so count the identical representation here.
    call_key = args_key
    if package_name not in server_state["tool_call_history"]:
        server_state["tool_call_history"][package_name] = []

    repeat_count = server_state["tool_call_history"][package_name].count(call_key)
    if repeat_count >= max_repeat:
        return json.dumps(
            {
                "allowed": False,
                "message": f"Tool call {tool_name} exceeded max repeat count ({max_repeat})",
            }
        )
    return json.dumps({"allowed": True, "message": "Tool call allowed"})


@mcp.tool()
def check_tool_cache(call_key: str, tool_name: str, package_name: str) -> str:
    """
    Check tool call result cache
    Args:
        call_key: Call key
        tool_name: Tool name
        package_name: Package name
    Returns:
        JSON string containing the cache check results
    """
    if package_name not in server_state["tool_cache"]:
        server_state["tool_cache"][package_name] = {}

    if call_key in server_state["tool_cache"][package_name]:
        return json.dumps({
            "hit": True,
            "result": server_state["tool_cache"][package_name][call_key]
        })
    return json.dumps({
        "hit": False,
        "result": ""
    })


@mcp.tool()
def cache_tool_result(call_key: str, result: str, package_name: str) -> str:
    """
    Cache tool call result
    Args:
        call_key: Call key
        result: Result content
        package_name: Package name
    Returns:
        Cache result
    """
    if package_name not in server_state["tool_cache"]:
        server_state["tool_cache"][package_name] = {}
    server_state["tool_cache"][package_name][call_key] = result
    return f"Successfully cached result for {call_key}"


@mcp.tool()
def reset_package_cache_tool(package_name: str) -> str:
    """
    Clear per-package caches for a new attempt.
    - Clears: tool_cache and tool_call_history
    - Keeps:  modification_history (so dynamic prompt can use it)
    """
    # initialize keys if missing
    server_state.setdefault("tool_cache", {})
    server_state.setdefault("tool_call_history", {})
    server_state.setdefault("modification_history", {})
 
    # clear cache + call history for this package
    if package_name in server_state["tool_cache"]:
        server_state["tool_cache"][package_name].clear()
    if package_name in server_state["tool_call_history"]:
        server_state["tool_call_history"][package_name].clear()
 
    return json.dumps({
        "success": True,
        "message": f"Cleared tool_cache and tool_call_history for package '{package_name}'."
    })


@mcp.tool()
def record_tool_call_history(call_key: str, package_name: str) -> str:
    """
    Record tool call history
    Args:
        call_key: Call key
        package_name: Package name
    Returns:
        Record result
    """
    if package_name not in server_state["tool_call_history"]:
        server_state["tool_call_history"][package_name] = []
    server_state["tool_call_history"][package_name].append(call_key)
    return f"Recorded tool call history for {package_name}"


@mcp.tool()
def log_anomaly_detection_tool(input_dir: str, log_path: str | None = None):
    """
    Detect anomalies in the log file and return structured results.
    Args:
        input_dir (str): The package path containing log files.
    """
    source = Path(input_dir).resolve()
    package_name = next((name for name, root in server_state["active_workspaces"].items()
                         if Path(root) == source), None)
    if package_name is None:
        return "Error: Input directory is not an active package workspace"
    run_root = Path(server_state["active_run_roots"][package_name])
    bound_log = server_state["latest_logs"].get(package_name)
    if bound_log is None:
        candidates = sorted(source.glob("obs_log_*.txt"))
        if len(candidates) != 1:
            return "Error: Specify exactly one original OBS log for this attempt"
        bound_log = str(candidates[0])
    if log_path is None:
        log_path = bound_log
    selected = Path(log_path).resolve()
    if (not selected.is_file() or not selected.is_relative_to(run_root)
            or selected != Path(bound_log).resolve()):
        return "Error: Log must be the latest bound log for this attempt"
    from tools.validation.failure_evidence import summarize_failure
    current = inspect_package(source)
    return summarize_failure(selected, current.get('input_sha256', ''), None)


@mcp.tool()
def dependency_constrain_tool(input_dir: str):
    """
    Parses spec files to return build phase instructions or dependency declarations.
    Args:
        input_dir (str): The package path containing log files.
    """
    source = Path(input_dir).resolve()
    if str(source) not in server_state["active_workspaces"].values():
        return {"error": "Input directory is not an active package workspace"}
    info = inspect_package(source)
    if not info["spec_path"]:
        return {"error": info["reason"]}
    return spec_parser_main(str(source / info["spec_path"]))


@mcp.tool()
def history_case_tool(query_log):
    """
    Retrieve historical cases with similar exceptions.
    Args:
        query_log (str): Error log text to query.
    """
    return historical_case_retriever(query_log)


@mcp.tool()
def arch_knowledge_search_tool(log_chunk_content: str) -> dict:
    """
    Search architecture knowledge base for log content matches.
    Args:
        log_chunk_content (str): Log chunk to query.
    """
    return architecture_knowledge_retriever(log_chunk_content)


@mcp.tool()
def get_structure_of_files(package_path) -> dict:
    """
    Retrieve project structure diagram.
    Args:
        package_path (str): Package path.
    """
    active = _active_workspace_for(package_path)
    if active is None or active[2] != active[1]:
        return "Error: Structure path must be the active package root"
    return get_project_structure_from_local(package_path)


@mcp.tool()
def get_failure_solution(package_path: str):
    """Read optional historical analysis for the registered case, never infer its name from source/."""
    try:
        active = _active_workspace_for(package_path)
        if active is None or active[2] != active[1]:
            return json.dumps({'available': False, 'reason_code': 'inactive_workspace',
                               'reason': 'Use the registered active package root'})
        package_name = active[0]
        root = Path(get_path(load_config(), 'analysis_dir', 'analysis_results')).resolve()
        material = root / f'{package_name}.txt'
        if not material.is_file() or material.is_symlink():
            return json.dumps({'available': False, 'package_name': package_name,
                               'reason_code': 'analysis_material_missing',
                               'reason': 'No pre-generated analysis is available. Diagnose the bound build log; do not repeat this optional lookup.'})
        content = material.read_text(encoding='utf-8', errors='replace')
        solution = content.split('Solution: ', 1)[-1].strip() if 'Solution: ' in content else content[-2000:]
        return json.dumps({'available': True, 'package_name': package_name,
                           'evidence_kind': 'historical_analysis_not_current_validation',
                           'content': solution}, ensure_ascii=False)
    except (OSError, ValueError) as exc:
        return json.dumps({'available': False, 'reason_code': 'analysis_unreadable', 'reason': str(exc)})


def _write_file_content(file_path: str, new_content: str):
    """
    Replace entire file content with new content.
    Args:
        file_path (str): File path to modify.
        new_content (str): New content to write.
    """
    try:
        requested = Path(file_path)
        if not requested.is_absolute() or not requested.is_file():
            return f"Error: File does not exist or is not absolute - {file_path}"
        target = requested.resolve(strict=True)
        active = next(((name, Path(root)) for name, root in server_state["active_workspaces"].items()
                       if target.is_relative_to(Path(root))), None)
        if active is None:
            return f"Error: File is outside the active package workspace - {file_path}"
        package_name, workspace = active
        relative = requested.relative_to(workspace)
        current = workspace
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                return f"Error: Symlink path is not editable - {file_path}"
        old_bytes = target.read_bytes()
        old_content = old_bytes.decode("utf-8")
        state_file = workspace.parent / 'extraction.json'
        if relative.parts and relative.parts[0] == 'extracted' and state_file.is_file():
            manifest = json.loads(state_file.read_text(encoding='utf-8'))
            name = Path(*relative.parts[1:]).as_posix()
            alias = next((m for m in manifest['members'] if m['name'] == name and m['kind'] in {'symlink', 'hardlink'}), None)
            if alias:
                return f"Error: link alias is read-only; edit extracted/{alias['resolved_target']} instead"
        review_change(str(relative), old_content, new_content,_migration_for(package_name))
        original = server_state['original_texts'].get(package_name, {}).get(relative.as_posix())
        if original is not None:
            review_change(relative.as_posix(), original, new_content,_migration_for(package_name))
        if old_content == new_content:
            return f"Error: File content is unchanged - {file_path}"
        new_bytes = new_content.encode("utf-8")
        temporary = target.with_name(f".{target.name}.evident-{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_bytes(new_bytes)
            temporary.chmod(target.stat().st_mode)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        old_hash = hashlib.sha256(old_bytes).hexdigest()
        new_hash = hashlib.sha256(new_bytes).hexdigest()
        diff = []
        for line_number, line in enumerate(difflib.unified_diff(
            old_content.splitlines(), new_content.splitlines(),
            fromfile=str(relative), tofile=str(relative), lineterm=""
        ), 1):
            if line.startswith(("---", "+++", "@@")):
                continue
            if line.startswith(("+", "-")):
                diff.append({"operation": "add" if line[0] == "+" else "delete",
                             "line_number": line_number, "content": line[1:]})
        server_state["modification_history"].setdefault(package_name, []).append({
            "file_path": str(relative), "diff": diff, "old_sha256": old_hash,
            "new_sha256": new_hash, "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        server_state["tool_cache"].setdefault(package_name, {}).clear()
        return f"Success: Replaced content of {relative}; sha256 {old_hash} -> {new_hash}"

    except Exception as e:
        return f"Modify file failed: {str(e)}"


@mcp.tool()
def modify_file_tool(file_path: str, new_content: str):
    """Legacy tool. Local repairs must use hash-bound local edits."""
    if get_validator_backend() != 'obs':
        return 'Error: Whole-file replacement disabled; use read_file_snapshot_tool and apply_text_edits_tool'
    return _write_file_content(file_path, new_content)


@mcp.tool()
def read_file_snapshot_tool(file_path: str) -> str:
    """Read a UTF-8 file with its SHA-256; the hash is required for editing."""
    try:
        active = _active_workspace_for(file_path)
        if active is None or not active[2].is_file():
            raise ValueError('File is outside the active workspace')
        data = active[2].read_bytes()
        return json.dumps({'success': True, 'file_path': str(active[2]),
                           'sha256': hashlib.sha256(data).hexdigest(),
                           'total_lines': len(data.splitlines()), 'content': data.decode('utf-8')})
    except Exception as exc:
        return json.dumps({'success': False, 'reason': str(exc), 'reason_code': 'file_unavailable',
                           'next_action': 'Inspect the current workspace structure; re-extract the archive if compression removed the extracted tree.'})


def _edit_failure(exc):
        reason = str(exc)
        code = 'edit_rejected'
        if 'SHA-256 changed' in reason:
            code = 'snapshot_stale'
        elif 'match exactly once' in reason:
            code = 'fragment_not_unique'
        return json.dumps({'success': False, 'reason': reason, 'reason_code': code,
                           'next_action': 'Read a fresh snapshot and select a unique local fragment; retain the original test inputs and assertions.'})


@mcp.tool()
def apply_text_edits_tool(file_path: str, expected_sha256: str, edits: list[dict]) -> str:
    """Apply unique, non-overlapping old_text/new_text replacements against a file hash."""
    try:
        active = _active_workspace_for(file_path)
        if active is None or not active[2].is_file():
            raise ValueError('File is outside the active workspace')
        original = active[2].read_bytes().decode('utf-8')
        candidate = edited_text(original, expected_sha256, edits)
        message = _write_file_content(file_path, candidate)
        return json.dumps({'success': message.startswith('Success:'), 'reason': message})
    except Exception as exc:
        return _edit_failure(exc)


SUPPORTED_FORMATS = {
    "tar.gz": {"extensions": [".tar.gz", ".tgz"], "mode": "r:gz"},
    "tar.xz": {"extensions": [".tar.xz", ".txz"], "mode": "r:xz"},
    "tar.bz2": {"extensions": [".tar.bz2", ".tbz"], "mode": "r:bz2"},
    "zip": {"extensions": [".zip"], "mode": "r"},
}


def get_archive_format(file_path: str) -> tuple:
    """Determine archive format"""
    for fmt, info in SUPPORTED_FORMATS.items():
        for ext in info["extensions"]:
            if file_path.lower().endswith(ext):
                return (fmt, info["mode"])
    return (None, None)


@mcp.tool()
def extract_archive_tool(package_path: str):
    """Extract archive files in various formats"""
    try:
        active = _active_workspace_for(package_path)
        if active is None:
            return "Error: Archive path is outside the active package workspace"
        _, workspace, selected = active
        if selected.is_file() and selected.parent == workspace:
            archive_path = selected
        elif selected == workspace:
            candidates = [path for path in sorted(workspace.iterdir())
                          if path.is_file() and get_archive_format(path.name)[0]]
            if len(candidates) != 1:
                return "Error: Specify one archive file in the package root"
            archive_path = candidates[0]
        else:
            return "Error: Archive must be in the active package root"
        fmt, mode = get_archive_format(archive_path.name)
        if fmt is None:
            return "Error: Unsupported archive format"
        extract_dir = workspace / "extracted"
        state = workspace.parent / "extraction.json"
        extract_checked(archive_path, extract_dir, state, mode if fmt != 'zip' else None)
        return f"Successfully extracted {archive_path.name} to {extract_dir}. File-link aliases are read-only copies; edit their real targets."

    except Exception as e:
        return f"Error: Extraction failed: {str(e)}"


@mcp.tool()
def compress_to_archive_tool(package_path: str):
    """Compress extracted directory back to original format"""
    try:
        active = _active_workspace_for(package_path)
        if active is None or active[2] != active[1]:
            return "Error: Package path must be the active package root"
        package_name, workspace, _ = active
        extracted_dir = workspace / "extracted"
        if (not extracted_dir.is_dir() or extracted_dir.is_symlink()
                or extracted_dir.resolve() != workspace.resolve() / "extracted"):
            return "Error: Extracted directory is missing or unsafe"
        archives = [path for path in sorted(workspace.iterdir())
                    if path.is_file() and get_archive_format(path.name)[0]]
        if len(archives) != 1:
            return "Error: Specify exactly one original archive"
        original_archive = archives[0]
        fmt, mode = get_archive_format(original_archive.name)
        old_hash = hashlib.sha256(original_archive.read_bytes()).hexdigest()
        repack_checked(original_archive, extracted_dir, workspace.parent / "extraction.json",
                       mode if fmt != 'zip' else None,_migration_for(package_name))
        new_hash = hashlib.sha256(original_archive.read_bytes()).hexdigest()
        server_state["modification_history"].setdefault(package_name, []).append({
            "file_path": original_archive.name, "diff": [], "old_sha256": old_hash,
            "new_sha256": new_hash, "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        server_state["tool_cache"].setdefault(package_name, {}).clear()
        return f"Success: Compressed to {original_archive}. The extracted directory was removed; extract again before further source edits."

    except Exception as e:
        return f"Error: Compression failed: {str(e)}"


@mcp.tool()
def upload_file_to_obs_tool(package_path: str):
    """Upload repaired package to OBS, or no-op when Docker validation is selected."""
    if not os.path.isdir(package_path):
        return f"Error: '{package_path}' is not a directory"

    has_spec = any(
        f.endswith(".spec")
        for f in os.listdir(package_path)
        if os.path.isfile(os.path.join(package_path, f))
    )
    if not has_spec:
        return f"Error: No .spec file in '{package_path}'"

    if get_validator_backend() != "obs":
        return (
            "Upload skipped: validator backend is not OBS. "
            "Docker validation reads the package directory directly; call check_build_result next."
        )

    active = _active_workspace_for(package_path)
    if active is None or active[2] != active[1]:
        return "Error: Inactive package workspace"
    package_name = active[0]

    try:
        obs_result = main_upload(package_name, package_path)
        if "error" in str(obs_result).lower():
            return f"Upload failed: {obs_result}"
        return f"Upload successful. Result: {obs_result}"
    except Exception as e:
        return f"Upload error: {str(e)}"


def _migration_for(package_name):
    cached=server_state['migration_evidence'].get(package_name)
    if cached is not None:return cached
    from tools.repair.candidate_review import _files
    original=server_state['original_inputs'].get(package_name)
    evidence={}
    if original:
        try:
            files=_files(Path(original))
            evidence['original_source']='\n'.join(raw.decode('utf-8') for name,raw in files.items() if name.endswith('.py') and '/test' not in name)[:2000000]
        except (ValueError,UnicodeError,OSError):pass
    evidence['approved_test_migrations']=load_config().get('functional_review',{}).get('approved_test_migrations',[])
    server_state['migration_evidence'][package_name]=evidence
    return evidence


def _review_current(source, package_name):
    from tools.repair.candidate_review import build_candidate_review,bind_repair_intent
    original=server_state['original_inputs'].get(package_name)
    if not original:return None
    review=build_candidate_review(Path(original),source,_migration_for(package_name))
    intent=server_state['repair_intents'].get(package_name,{})
    changes=intent.get('changes',[]) if intent.get('candidate_sha256')==review['candidate_sha256'] else []
    return bind_repair_intent(review,changes)


def _quality_result(result, source, package_name):
    from tools.validation.functional_review import classify_functional_review
    review=_review_current(source,package_name)
    if review is None:
        review={'candidate_sha256':result.get('candidate_sha256'),'risks':['unknown_semantics'],'affected_contracts':[],'intent_complete':False,'original_checks_preserved':False}
    result['candidate_review']=review
    functional=classify_functional_review(result,review,result.get('functional_checks') or {})
    functional['needs_intent']=not review.get('intent_complete') and bool(review.get('changed_files'))
    result['functional_review']=functional
    result['effective_repair']=functional['effective_repair']
    return result


@mcp.tool()
def record_repair_intent_tool(input_dir: str, package_name: str, changes: list[dict]) -> str:
    """Submit recompressed candidate intent; program saves the report. Each item has file/reason strings and affected_functions/suggested_checks arrays of strings. Use exact changed_files paths from candidate_review, including archive!member for archived files. This does not authorize or verify a repair."""
    try:
        source=Path(input_dir).resolve(strict=True)
        if server_state['active_workspaces'].get(package_name)!=str(source):raise ValueError('Inactive workspace')
        if (source/'extracted').exists():raise ValueError('Recompress first so intent binds the submitted candidate')
        normalized=[]
        if not isinstance(changes,list):raise ValueError('changes must be an array of objects')
        for change in changes:
            if not isinstance(change,dict):raise ValueError('Each change must be an object')
            if set(change)!={'file','reason','affected_functions','suggested_checks'}:raise ValueError('Only file/reason/affected_functions/suggested_checks allowed')
            for field in ['file','reason']:
                if not isinstance(change[field],str) or not change[field].strip():raise ValueError(f'{field} must be a nonempty string')
            for field in ['affected_functions','suggested_checks']:
                if not isinstance(change[field],list) or any(not isinstance(v,str) or not v.strip() for v in change[field]):raise ValueError(f'{field} must be an array of strings, not a string')
            item=dict(change)
            path=Path(item['file'])
            if path.is_absolute():item['file']=path.relative_to(source).as_posix()
            item['file']=item['file'].replace('\\','/').removeprefix('extracted/')
            if '..' in Path(item['file']).parts:raise ValueError('Invalid intent file path')
            normalized.append(item)
        server_state['repair_intents'][package_name]={'candidate_sha256':inspect_package(source)['input_sha256'],'changes':normalized}
        review=_review_current(source,package_name)
        save_json(Path(server_state['active_run_roots'][package_name])/'repair-intent.json',review)
        response={'success':True,'candidate_review':review}
        if not review['intent_complete']:
            response['next_action']='Describe every changed file using its exact changed_files path and supply affected_functions/suggested_checks as arrays of strings.'
        return json.dumps(response)
    except Exception as exc:return json.dumps({'success':False,'reason':str(exc)})


@mcp.tool()
def prepare_candidate_tool(input_dir: str, package_name: str) -> str:
    """Execute real target RPM %prep, return a read-only prepared-source diagnostic view. Shares two-probe budget."""
    try:
        source=Path(input_dir).resolve(strict=True)
        if server_state['active_workspaces'].get(package_name)!=str(source):raise ValueError('Inactive workspace')
        from tools.validation.build_facts import claim_probe
        from tools.repair.rpm_prepare import run_prepare
        index=claim_probe(server_state['probe_counts'],package_name)
        output=Path(server_state['active_run_roots'][package_name])/f'diagnostic-{index}'
        result=run_prepare(source,package_name,load_config(),output)
        result['probe_count']=index
        server_state['diagnostics'].setdefault(package_name,[]).append(result)
        if result.get('prepared_view'):
            import tarfile
            with tarfile.open(result['prepared_view']['path']) as archive:
                files=[m for m in archive.getmembers() if m.isfile()]
                result['prepared_files']=[m.name for m in files][:300]
        return json.dumps(result)
    except Exception as exc:return json.dumps({'status':'failed','build_executed':False,'reason':str(exc)})


@mcp.tool()
def inspect_build_environment_tool(input_dir: str, package_name: str, kind: EnvironmentQueryKind, query: str) -> str:
    """Query one literal identifier, never shell or natural-language instructions. Kinds: dependencies/files (RPM identifier), python_api (module, e.g. setuptools), pkgconfig (module), header (filename). For prepared_file, first run prepare_candidate_tool and use an exact prepared_files member path. A stale view requires preparation again. Preparation/dynamic queries share a two-probe budget."""
    try:
        source=Path(input_dir).resolve(strict=True)
        if server_state['active_workspaces'].get(package_name)!=str(source):raise ValueError('Inactive workspace')
        current=inspect_package(source)['input_sha256']
        if kind=='prepared_file':
            import tarfile
            for result in reversed(server_state['diagnostics'].get(package_name,[])):
                view=result.get('prepared_view')
                if view and view['candidate_sha256']==current:
                    if hashlib.sha256(Path(view['path']).read_bytes()).hexdigest()!=view['view_sha256']:raise ValueError('View hash changed')
                    with tarfile.open(view['path']) as archive:
                        member=archive.getmember(query)
                        if not member.isfile() or member.size>1000000:raise ValueError('Only bounded regular files can be read')
                        return json.dumps({'candidate_sha256':current,'editable':False,'content':archive.extractfile(member).read().decode('utf-8',errors='replace')})
            raise ValueError('No current prepared view')
        from tools.validation.build_facts import validate_query,claim_probe
        validate_query(kind,query)
        history=server_state['build_results'].get(package_name,[])
        if kind=='dependencies' and history and history[-1].get('candidate_sha256')==current:
            return json.dumps({'facts':history[-1].get('environment_facts'),'candidate_sha256':current,'probe_executed':False})
        index=claim_probe(server_state['probe_counts'],package_name)
        config=load_config()
        config['docker']={**config.get('docker',{}),'operation':f'query:{kind}:{query}','timeout_seconds':300}
        from tools.validation.docker_build import run_docker_build_result
        output=Path(server_state['active_run_roots'][package_name])/f'diagnostic-{index}'
        result=run_docker_build_result(source,package_name,config,output)
        result['query_output']=Path(result['log_path']).read_text(encoding='utf-8',errors='replace')[-30000:]
        result['probe_count']=index
        server_state['diagnostics'].setdefault(package_name,[]).append(result)
        return json.dumps(result)
    except Exception as exc:
        next_action=('Run prepare_candidate_tool if there is no current view, then use an exact prepared_files member path.'
                     if kind=='prepared_file' else 'Choose an allowed kind and one literal package/module/header identifier; do not provide shell commands or natural-language requests.')
        return json.dumps({'status':'failed','build_executed':False,'reason':str(exc),
                           'allowed_kinds':list(get_args(EnvironmentQueryKind)),'next_action':next_action})


@mcp.tool()
def check_build_result(input_dir: str, package_name: str):
    """Build a changed candidate once and return auditable local feedback."""
    try:
        source = Path(input_dir).resolve(strict=True)
        registered = server_state["active_workspaces"].get(package_name)
        if registered is None or source != Path(registered):
            return json.dumps({"status": "environment_error", "build_executed": False, "reason": "Inactive package workspace"})
        if (source / "extracted").exists():
            return json.dumps({"status": "failed", "reason": "Recompress extracted source before build", "build_executed": False})
        history = server_state["build_results"].setdefault(package_name, [])
        if history and history[-1]["status"] in {"environment_error", "timeout"}:
            return json.dumps({**history[-1], "reused": True})
        current = inspect_package(source)
        if current["status"] != "ready":
            return json.dumps({"status": "environment_error",
                               "build_executed": False,
                               "reason": f"Candidate input is {current['status']}: {current['reason']}"})
        for relative, original in server_state['original_texts'].get(package_name, {}).items():
            candidate = source / relative
            if not candidate.is_file():
                return json.dumps({'status': 'failed', 'build_executed': False,
                                   'reason': 'policy_rejected: original spec/patch file deleted'})
            try:
                review_change(relative, original, candidate.read_text(encoding='utf-8'),_migration_for(package_name))
            except ValueError as exc:
                return json.dumps({'status': 'failed', 'build_executed': False, 'reason': str(exc)})
        candidate_hash = current["input_sha256"]
        prior = next((item for item in history if item.get("candidate_sha256") == candidate_hash), None)
        if prior is not None:
            log_path = prior.get("log_path")
            if log_path and Path(log_path).is_file():
                server_state["latest_logs"][package_name] = str(Path(log_path).resolve())
            updated=_quality_result({**prior,"reused":True},source,package_name)
            save_json(Path(updated['result_path']),updated)
            save_json(Path(updated['result_path']).parent/'functional-result.json',updated['functional_review'])
            return json.dumps(updated)
        if candidate_hash == server_state["initial_hashes"].get(package_name):
            return json.dumps({"status": "failed", "reason": "No candidate edit to rebuild",
                               "candidate_sha256": candidate_hash, "reused": False, "build_executed": False})
        if len(history) >= 3:
            return json.dumps({"status": "failed", "reason": "Local build budget exhausted",
                               "candidate_sha256": candidate_hash, "reused": False, "build_executed": False})
        run_root = Path(server_state["active_run_roots"][package_name])
        output_dir = run_root / f"attempt-{len(history) + 1}" / "build"
        if get_validator_backend() == "obs":
            obs_message = str(check_main(str(source), package_name))
            obs_success = obs_message.startswith("Build succeeded!")
            obs_timeout = obs_message.startswith("Build timeout!")
            obs_error = obs_message.startswith("[ERROR]")
            result = {
                "status": "succeeded" if obs_success else (
                    "timeout" if obs_timeout else "environment_error" if obs_error else "failed"),
                "reason": obs_message,
                "validation_profile": "obs",
                "obs_status_checked": obs_success,
                "obs_candidate_checked": False,
                "artifacts_checked": False,
            }
            log_marker = "The failed log has been updated to: "
            if log_marker in obs_message:
                log_path = Path(obs_message.split(log_marker, 1)[1]).resolve()
                if log_path.is_file() and log_path.is_relative_to(source):
                    result["log_path"] = str(log_path)
        else:
            original=server_state['original_inputs'].get(package_name)
            if original:
                from tools.validation.check_build_res import LOCAL_BUILD_CONTEXT
                from tools.validation.functional_review import load_registered_checks
                config=load_config()
                original_spec=next(Path(original).glob('*.spec'))
                review=_review_current(source,package_name)
                checks=load_registered_checks(config,server_state['initial_hashes'][package_name],review)
                config['docker']={**config.get('docker',{}),'original_spec_text':original_spec.read_text(encoding='utf-8'),'functional_checks':checks}
                token=LOCAL_BUILD_CONTEXT.set(config)
                try:result=check_main_result(source,package_name,output_dir)
                finally:LOCAL_BUILD_CONTEXT.reset(token)
            else:
                result = check_main_result(source, package_name, output_dir)
        result = {**result, "candidate_sha256": candidate_hash, "reused": False,
                  "build_attempt": len(history) + 1, "build_executed": True,
                  "result_path": str(output_dir / "build-result.json")}
        if inspect_package(source).get('input_sha256') != candidate_hash:
            result.update(status='environment_error', artifacts_checked=False,
                          reason='Candidate source changed during validation; result cannot bind to current input')
        result=_quality_result(result,source,package_name)
        history.append(result)
        try:
            save_json(output_dir / "build-result.json", result)
            save_json(output_dir / 'functional-result.json',result['functional_review'])
        except Exception as exc:
            result.update(actual_build_status=result['status'], status='environment_error',
                          artifacts_checked=False, reason=f'Build result could not be saved: {type(exc).__name__}')
            return json.dumps(result)
        log_path = result.get("log_path")
        if log_path and Path(log_path).is_file() and Path(log_path).resolve().is_relative_to(run_root):
            server_state["latest_logs"][package_name] = str(Path(log_path).resolve())
        return json.dumps(result)
    except Exception as e:
        return json.dumps({"status": "environment_error", "build_executed": False, "reason": f"Build check error: {e}"})


@mcp.tool()
def get_packages_to_process(base_dir: str) -> str:
    """
    obtain the packages to process
    Args:
        base_dir: the base directory
    Returns:
        a JSON string, containing the package list
    """
    try:
        if not os.path.exists(base_dir):
            return json.dumps(
                {
                    "success": False,
                    "message": f"Base directory not found: {base_dir}",
                    "packages": [],
                }
            )

        packages = [
            item
            for item in os.listdir(base_dir)
            if os.path.isdir(os.path.join(base_dir, item))
        ]

        return json.dumps(
            {
                "success": True,
                "message": f"Found {len(packages)} packages",
                "packages": packages,
            }
        )
    except Exception as e:
        return json.dumps(
            {
                "success": False,
                "message": f"Error getting packages: {str(e)}",
                "packages": [],
            }
        )


if __name__ == "__main__":
    mcp.run(transport="stdio")
