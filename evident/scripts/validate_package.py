import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config_utils import load_config
from tools.validation.check_build_res import check_main
from tools.validation.baseline import check_local_environment, compare_baseline
from tools.validation.docker_build import run_docker_build_result
from tools.validation.osc_build import run_osc_build_result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate one package directory with the configured backend."
    )
    parser.add_argument("package_dir", help="Package directory containing a .spec file.")
    parser.add_argument(
        "--package-name",
        default=None,
        help="Package name. Defaults to the directory name.",
    )
    parser.add_argument("--profile", choices=("smoke", "strict-docker", "osc-local"),
                        help="Use a structured local RPM validator.")
    parser.add_argument("--output-dir", type=Path,
                        help="New result directory outside the package source.")
    parser.add_argument("--obs-log", type=Path,
                        help="Original OBS log to compare with a failed local baseline.")
    args = parser.parse_args()

    package_dir = Path(args.package_dir).resolve()
    package_name = args.package_name or package_dir.name
    config = load_config()

    if args.profile:
        if args.output_dir is None:
            parser.error("--output-dir is required with --profile")
        config = dict(config)
        config["docker"] = dict(config.get("docker", {}) or {})
        config["docker"]["profile"] = args.profile
        if args.profile == "strict-docker":
            config["docker"].update(install_buildrequires=True, rpmbuild_nodeps=False,
                                    refresh=True)
        environment = (check_local_environment(config) if args.profile != "osc-local"
                       else {"status": "not_probed", "reason": "osc-local checks during build"})
        if environment["status"] == "environment_error":
            print(json.dumps({"environment": environment}, ensure_ascii=False, indent=2))
            return 2
        result = (run_osc_build_result(package_dir, package_name, config, args.output_dir)
                  if args.profile == "osc-local" else
                  run_docker_build_result(package_dir, package_name, config, args.output_dir))
        report = {"environment": environment, "build": result}
        obs_log = args.obs_log
        if obs_log is None:
            candidates = sorted(package_dir.glob("obs_log_*.txt"))
            if len(candidates) == 1:
                obs_log = candidates[0]
        if obs_log is not None:
            report["baseline"] = compare_baseline(obs_log, result)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if result["status"] == "succeeded":
            return 0
        return 2 if result["status"] in {"environment_error", "timeout"} else 1

    result = check_main(str(package_dir), package_name)
    print(result)
    return 0 if "Build succeeded!" in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
