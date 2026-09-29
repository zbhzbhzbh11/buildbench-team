"""Validate and list the frozen full/daily Build-Bench regression cohorts.

The original ZIP is authoritative. This tool never calls a model or builds a package.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from collections import Counter
from pathlib import Path

SUITE = Path(__file__).resolve().parent.parent / "regression" / "suite.json"
CASE_ID = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
DIRECTIONS = {"aarch64-to-x86_64", "x86_64-to-aarch64"}


class SuiteError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SuiteError(message)


def digest(stream) -> str:
    result = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        result.update(block)
    return result.hexdigest()


def read_object(raw: bytes, label: str) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise SuiteError(f"Invalid JSON in {label}: {exc}") from exc
    require(isinstance(value, dict), f"Expected JSON object in {label}")
    return value


def safe_relative(value: str) -> str:
    require(isinstance(value, str) and value and "\\" not in value, f"Unsafe relative path: {value}")
    parts = value.split("/")
    require(all(part not in ("", ".", "..") for part in parts), f"Unsafe relative path: {value}")
    return value


def definitions(suite: dict, manifest: dict) -> tuple[list[dict], dict[str, dict]]:
    require(suite.get("schema_version") == "buildbench.fixed-regression.1", "Unknown suite schema")
    require(manifest.get("schema_version") == "buildbench.development-manifest.v0.1", "Unknown dataset schema")
    require(manifest.get("dataset") == suite.get("dataset"), "Dataset name mismatch")
    cases = manifest.get("cases")
    require(isinstance(cases, list) and len(cases) == suite.get("full_case_count") == manifest.get("case_count"),
            "Full case count changed")
    by_id: dict[str, dict] = {}
    counts: Counter[str] = Counter()
    for case in cases:
        require(isinstance(case, dict), "Malformed case in dataset manifest")
        case_id = case.get("case_id")
        require(isinstance(case_id, str) and CASE_ID.fullmatch(case_id) is not None,
                f"Invalid case ID: {case_id}")
        require(case_id not in by_id, f"Duplicate full-set case ID: {case_id}")
        direction = case.get("platform", {}).get("direction")
        require(direction in DIRECTIONS, f"Invalid direction for {case_id}")
        by_id[case_id] = case
        counts[direction] += 1
    require(dict(counts) == suite.get("direction_counts") == manifest.get("direction_counts"),
            "Full-set direction counts changed")
    daily = suite.get("daily_case_ids")
    require(isinstance(daily, list) and len(daily) == 24 and len(set(daily)) == len(daily),
            "Daily set must contain 24 unique case IDs")
    require(all(case_id in by_id for case_id in daily), "Daily case missing from full set")
    daily_counts = Counter(by_id[case_id]["platform"]["direction"] for case_id in daily)
    require(dict(daily_counts) == {direction: 12 for direction in DIRECTIONS},
            "Daily set must cover 12 cases per direction")
    return cases, by_id


def read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        return archive.read(name)
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise SuiteError(f"Cannot read ZIP member {name}: {exc}") from exc


def check_case(archive: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo],
               prefix: str, case: dict, verify_source: bool) -> None:
    case_id = case["case_id"]
    base = f"{prefix}cases/{case['platform']['direction']}/{case_id}/"
    require(read_object(read_member(archive, base + "case.json"), case_id) == case,
            f"case.json differs from manifest: {case_id}")
    paths = case.get("paths", {})
    require(isinstance(paths, dict), f"Missing paths: {case_id}")
    source = base + safe_relative(paths.get("source_input")) + "/"
    log_name = base + safe_relative(paths.get("target_failure_log"))
    checksum_name = base + safe_relative(paths.get("source_input_checksums"))
    require(log_name in members and members[log_name].file_size > 0,
            f"Missing/empty failure log: {case_id}")
    checksums = read_object(read_member(archive, checksum_name), case_id + " checksums")
    require(checksums.get("case_id") == case_id and checksums.get("algorithm") == "sha256",
            f"Invalid source checksums metadata: {case_id}")
    require(checksums.get("source_input_dir") == paths["source_input"],
            f"Source path differs from checksums: {case_id}")
    require(checksums.get("aggregate_sha256") == case.get("integrity", {}).get("source_input_aggregate_sha256"),
            f"Source aggregate differs from manifest: {case_id}")
    files = checksums.get("files")
    require(isinstance(files, list) and files, f"No source files listed: {case_id}")
    listed: set[str] = set()
    for file in files:
        require(isinstance(file, dict), f"Malformed source checksum: {case_id}")
        relative = safe_relative(file.get("path"))
        require(relative not in listed, f"Duplicate source path: {case_id}/{relative}")
        listed.add(relative)
        name = source + relative
        require(name in members and members[name].file_size == file.get("bytes"),
                f"Missing/changed source file size: {case_id}/{relative}")
        if verify_source:
            with archive.open(name) as stream:
                require(digest(stream) == file.get("sha256"),
                        f"Source SHA-256 mismatch: {case_id}/{relative}")
    actual = {name[len(source):] for name in members if name.startswith(source) and not name.endswith("/")}
    require(actual == listed, f"Source inventory differs from checksums: {case_id}")


def load(archive_path: Path, suite_path: Path, verify_source: bool = False):
    try:
        suite = read_object(suite_path.read_bytes(), str(suite_path))
        with archive_path.open("rb") as stream:
            require(digest(stream) == suite.get("archive_sha256"), "Dataset ZIP SHA-256 changed")
        with zipfile.ZipFile(archive_path) as archive:
            names = archive.namelist()
            require(len(names) == len(set(names)), "Duplicate ZIP member names")
            prefix = suite["dataset"] + "/"
            manifest_raw = read_member(archive, prefix + "manifest.json")
            require(hashlib.sha256(manifest_raw).hexdigest() == suite.get("manifest_sha256"),
                    "Dataset manifest SHA-256 changed")
            manifest = read_object(manifest_raw, "manifest.json")
            cases, by_id = definitions(suite, manifest)
            members = {item.filename: item for item in archive.infolist()}
            for case in cases:
                check_case(archive, members, prefix, case, verify_source)
    except (OSError, zipfile.BadZipFile) as exc:
        raise SuiteError(f"Cannot open dataset ZIP: {exc}") from exc
    return suite, cases, by_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "list"))
    parser.add_argument("--archive", type=Path, required=True, help="Original public development dataset ZIP")
    parser.add_argument("--suite", type=Path, default=SUITE)
    parser.add_argument("--scope", choices=("daily", "full"), default="daily")
    parser.add_argument("--json", action="store_true", help="Print selected Case metadata as JSON for list")
    parser.add_argument("--verify-source", action="store_true",
                        help="Also decompress and hash all listed source archives")
    args = parser.parse_args(argv)
    try:
        suite, cases, by_id = load(args.archive, args.suite, args.verify_source)
        selected = suite["daily_case_ids"] if args.scope == "daily" else [c["case_id"] for c in cases]
        if args.command == "validate":
            print(json.dumps({"status": "validated", "full_case_count": len(cases),
                              "daily_case_count": len(suite["daily_case_ids"]),
                              "daily_direction_counts": dict(Counter(by_id[c]["platform"]["direction"]
                                                             for c in suite["daily_case_ids"])),
                              "archive_sha256": suite["archive_sha256"],
                              "source_content_verified": args.verify_source}, ensure_ascii=False))
        elif args.json:
            print(json.dumps([by_id[c] for c in selected], ensure_ascii=False, indent=2))
        else:
            for case_id in selected:
                case = by_id[case_id]
                print("\t".join((case_id, case["package"]["name"],
                                 case["platform"]["direction"], case["platform"]["series"])))
        return 0
    except SuiteError as exc:
        parser.exit(2, f"Fixed regression error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
