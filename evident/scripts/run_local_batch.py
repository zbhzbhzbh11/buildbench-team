"""Report local RPM input coverage and original-failure reproduction."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config_utils import get_path, load_config
from tools.validation.batch import run_local_batch, run_repair_batch


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="RISC-V RPM package dataset root")
    parser.add_argument("--output-dir", required=True, type=Path,
                        help="New directory outside the dataset for reports and build outputs")
    parser.add_argument("--profile", choices=("smoke", "strict-docker", "osc-local"),
                        default="strict-docker")
    parser.add_argument("--package", action="append", dest="packages",
                        help="Select one package directory; repeat to select several")
    parser.add_argument("--limit", type=int, default=10,
                        help="Maximum selected packages (default 10); use 0 for all")
    parser.add_argument("--repair", action="store_true",
                        help="Run the model only for packages with a comparable local baseline")
    args = parser.parse_args()
    load_dotenv(PROJECT_ROOT / ".env")
    if args.limit < 0:
        parser.error("--limit must be zero or positive")
    if args.repair:
        if args.profile == "smoke":
            parser.error("--repair requires strict-docker or osc-local")
        if not (os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY")) or not os.getenv("LLM_MODEL"):
            parser.error("--repair requires an explicit API key and LLM_MODEL")
        os.environ["EVIDENT_VALIDATOR_BACKEND"] = "osc-local" if args.profile == "osc-local" else "docker"
        os.environ["EVIDENT_LOCAL_PROFILE"] = args.profile
    config = load_config()
    root = args.root or Path(get_path(config, "base_dir"))
    package_names = args.packages
    if package_names is None:
        package_names = [p.name for p in sorted(root.iterdir()) if p.is_dir()]
    if args.limit:
        package_names = package_names[:args.limit]
    report = run_local_batch(root, args.output_dir, package_names, args.profile, config)
    if args.repair:
        report = asyncio.run(run_repair_batch(report, args.output_dir, config=config))
    print(json.dumps({"report": str(args.output_dir.resolve() / "report.json"),
                      "summary": report["summary"], "eligible_packages": report["eligible_packages"]},
                     ensure_ascii=False, indent=2))
    return 0 if report["summary"]["environment_error"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
