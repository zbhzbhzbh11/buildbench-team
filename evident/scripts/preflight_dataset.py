"""Inspect published RPM inputs without modifying them."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.dataset.preflight import inspect_dataset


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True, help="Directory containing RPM package directories")
    parser.add_argument("--output", type=Path, required=True, help="JSON report outside the data set")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    output = args.output.resolve()
    if output == root or output.is_relative_to(root):
        parser.error("--output must be outside the read-only data set")
    packages = inspect_dataset(root)
    report = {
        "root": str(root),
        "total": len(packages),
        "status_counts": dict(sorted(Counter(p["status"] for p in packages).items())),
        "packages": packages,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"total": report["total"], "status_counts": report["status_counts"], "output": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
