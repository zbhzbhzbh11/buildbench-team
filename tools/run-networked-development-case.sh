#!/usr/bin/env bash
set -euo pipefail

usage='Usage: tools/run-networked-development-case.sh --case CASE_DIR --workspace NEW_DIR [--agent DIR] [--key-file FILE] [--phase ping|diagnose|edit|repair]'
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/.." && pwd)"
agent_dir="$repo_root/agent"
case_dir=""
workspace=""
key_file="${BB_DEV_MODEL_KEY_FILE:-$HOME/.config/buildbench/deepseek.key}"
phase="repair"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --agent) agent_dir="${2:?$usage}"; shift 2 ;;
    --case) case_dir="${2:?$usage}"; shift 2 ;;
    --workspace) workspace="${2:?$usage}"; shift 2 ;;
    --key-file) key_file="${2:?$usage}"; shift 2 ;;
    --phase) phase="${2:?$usage}"; shift 2 ;;
    *) printf '%s\n' "$usage" >&2; exit 2 ;;
  esac
done

[[ -n "$case_dir" && -n "$workspace" ]] || { printf '%s\n' "$usage" >&2; exit 2; }
[[ "$phase" =~ ^(ping|diagnose|edit|repair)$ ]] || { printf 'Invalid phase: %s\n' "$phase" >&2; exit 2; }
[[ -d "$agent_dir/src" && -f "$agent_dir/agent.yaml" ]] || { printf 'Invalid Agent directory\n' >&2; exit 2; }
[[ -f "$case_dir/case.json" && -f "$case_dir/logs/target-failure.log" && -d "$case_dir/source/input" ]] \
  || { printf 'Invalid public Case directory\n' >&2; exit 2; }
[[ -f "$key_file" && ! -L "$key_file" ]] || { printf 'API key must be an ordinary non-linked file\n' >&2; exit 2; }
if [[ -n "$(find "$key_file" -maxdepth 0 -perm /077 -print)" ]]; then
  printf 'API key file must not be accessible by group or others (use chmod 600)\n' >&2
  exit 2
fi
[[ ! -e "$workspace" ]] || { printf 'Workspace already exists; choose a new directory\n' >&2; exit 2; }

agent_dir="$(realpath "$agent_dir")"
case_dir="$(realpath "$case_dir")"
key_file="$(realpath "$key_file")"
workspace="$(realpath -m "$workspace")"
mkdir -p "$workspace/input" "$workspace/work" "$workspace/output"

mapfile -t dsc_files < <(find "$case_dir/source/input" -maxdepth 1 -type f -name '*.dsc' -print)
[[ ${#dsc_files[@]} -eq 1 ]] || { printf 'This development runner requires exactly one Debian .dsc source input\n' >&2; exit 2; }
dpkg-source -x "${dsc_files[0]}" "$workspace/work/repo" >/dev/null
mkdir -p "$workspace/work/repo/input"
shopt -s dotglob nullglob
extracted=("$workspace/work/repo"/*)
for item in "${extracted[@]}"; do
  [[ "$(basename "$item")" == input ]] && continue
  mv "$item" "$workspace/work/repo/input/"
done
shopt -u dotglob nullglob
cp "$case_dir/logs/target-failure.log" "$workspace/input/initial-build.log"
cp "$case_dir/case.json" "$workspace/input/case.json"
printf '{"schema_version":"0.1","case_id":"%s","worktree":"/workspace/work/repo","initial_build_log":"/workspace/input/initial-build.log"}\n' \
  "$(basename "$case_dir")" >"$workspace/input/task.json"

image="${BB_DEV_AGENT_IMAGE:-python:3.11.9-slim-bookworm}"
base_url="${BB_DEV_MODEL_BASE_URL:-https://api.deepseek.com}"
model="${BB_DEV_MODEL_NAME:-deepseek-flash}"
token_field="${BB_DEV_MODEL_TOKEN_FIELD:-max_tokens}"
json_mode="${BB_DEV_MODEL_JSON_MODE:-1}"
request_timeout="${BB_DEV_MODEL_TIMEOUT_S:-180}"
max_output="${BB_DEV_MODEL_MAX_OUTPUT:-16000}"
token_budget="${BB_DEV_MODEL_TOKEN_BUDGET:-1000000}"
model_calls="${BB_DEV_MODEL_MAX_CALLS:-20}"
tool_calls="${BB_DEV_TOOL_MAX_CALLS:-120}"
run_timeout="${BB_DEV_RUN_TIMEOUT_S:-1200}"

printf 'NETWORKED DEVELOPMENT RUN — NOT OFFICIAL READY\n'
printf 'Case: %s\nWorkspace: %s\nPhase: %s\n' "$(basename "$case_dir")" "$workspace" "$phase"

set +e
docker run --rm \
  --network bridge \
  --read-only \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  --cpus "${BB_DEV_AGENT_CPUS:-1}" \
  --memory "${BB_DEV_AGENT_MEMORY:-1g}" \
  --pids-limit "${BB_DEV_AGENT_PIDS_LIMIT:-128}" \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e PYTHONPATH=/agent \
  -e BB_WORKSPACE=/workspace \
  -e BB_DEV_NETWORKED_CONTAINER=1 \
  -e BB_DEV_ALLOW_NETWORK=1 \
  -e BB_DEV_MODEL_PROVIDER=openai-compatible \
  -e BB_DEV_MODEL_BASE_URL="$base_url" \
  -e BB_DEV_MODEL_NAME="$model" \
  -e BB_DEV_MODEL_TOKEN_FIELD="$token_field" \
  -e BB_DEV_MODEL_JSON_MODE="$json_mode" \
  -e BB_DEV_MODEL_TIMEOUT_S="$request_timeout" \
  -e BB_DEV_MODEL_MAX_OUTPUT="$max_output" \
  -e BB_DEV_MODEL_TOKEN_BUDGET="$token_budget" \
  -e BB_DEV_MODEL_MAX_CALLS="$model_calls" \
  -e BB_DEV_TOOL_MAX_CALLS="$tool_calls" \
  -e BB_DEV_RUN_TIMEOUT_S="$run_timeout" \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  -v "$agent_dir:/agent:ro" \
  -v "$key_file:/run/secrets/bb_model_api_key:ro" \
  -v "$workspace/input:/workspace/input:ro" \
  -v "$workspace/work:/workspace/work" \
  -v "$workspace/output:/workspace/output" \
  -w /agent \
  "$image" \
  sh -eu -c 'IFS= read -r BB_DEV_MODEL_API_KEY < /run/secrets/bb_model_api_key || true; test -n "$BB_DEV_MODEL_API_KEY"; export BB_DEV_MODEL_API_KEY; exec python -m src.container_dev --phase "$1" --workspace /workspace' sh "$phase"
exit_code=$?
set -e

printf 'Development result: %s/output/agent-result.json\n' "$workspace"
exit "$exit_code"
