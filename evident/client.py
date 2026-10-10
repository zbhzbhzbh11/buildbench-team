import asyncio
import os
import json
import time
import traceback
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from contextlib import AsyncExitStack
from dotenv import load_dotenv
from openai import OpenAI
from mcp.client.stdio import stdio_client
from mcp import ClientSession, StdioServerParameters
from config_utils import get_path, get_validator_backend, load_config
from tools.dataset.preflight import inspect_package, snapshot_package
from tools.validation.baseline import check_local_environment, compare_baseline, check_original_failure
from tools.validation.docker_build import run_docker_build_result
from tools.validation.osc_build import run_osc_build_result

load_dotenv(".env")


def make_args_key(tool_name: str, tool_args: dict) -> str:
    """
    Generate a stable string key:
        - Include the tool name to avoid conflicts between different tools using the same parameter
        - Use sort_keys with compact delimiters to ensure stability
    """
    return f"{tool_name}::{json.dumps(tool_args, sort_keys=True, ensure_ascii=False, separators=(',', ':'))}"


def validate_tool_arguments(tool_name: str, raw: str, tools: list) -> tuple:
    """Validate the existing tool contract before dispatch; never invent editing arguments."""
    error = {'success': False, 'reason_code': 'invalid_tool_arguments',
             'next_action': 'Supply the declared tool parameters. To finish, return report text directly, not an editing-tool call.'}
    try:
        args = json.loads(raw or '{}')
    except (ValueError, TypeError):
        return None, {**error, 'reason': 'Tool arguments must be valid JSON'}
    if not isinstance(args, dict):
        return None, {**error, 'reason': 'Tool arguments must be a JSON object'}
    selected = next((t['function'] for t in tools if t.get('function', {}).get('name') == tool_name), None)
    if tools and selected is None:
        return None, {**error, 'reason': 'Tool is not in the active catalog'}
    schema = (selected or {}).get('parameters', {})
    missing = [key for key in schema.get('required', []) if key not in args]
    if missing:
        return None, {**error, 'reason': 'Missing required tool arguments', 'missing_fields': missing}
    kinds = {'string': str, 'object': dict, 'array': list, 'boolean': bool, 'integer': int, 'number': (int, float)}
    for key, value in args.items():
        expected = schema.get('properties', {}).get(key, {}).get('type')
        if isinstance(expected, str) and expected in kinds:
            if not isinstance(value, kinds[expected]) or (expected in {'integer', 'number'} and isinstance(value, bool)):
                return None, {**error, 'reason': f'{key} must have type {expected}'}
    if tool_name == 'apply_text_edits_tool' and args.get('edits') is not None:
        edits = args['edits']
        if not isinstance(edits, list) or not edits or any(not isinstance(e, dict) or set(e) != {'old_text', 'new_text'}
                                                         or not all(isinstance(v, str) for v in e.values()) for e in edits):
            return None, {**error, 'reason': 'edits requires nonempty old_text/new_text string pairs'}
    return args, None


def parse_local_build_result(raw: str) -> Optional[Dict]:
    """Accept only the structured result returned by the local validator."""
    try:
        result = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(result, dict) or result.get("status") not in {
        "succeeded", "failed", "timeout", "environment_error"
    }:
        return None
    return result


def safe_model_error(exc: Exception) -> str:
    """Report API failure class and status without echoing response text."""
    status = getattr(exc, "status_code", None)
    kind = type(exc).__name__
    return f"{kind} (HTTP {status})" if isinstance(status, int) else kind


class ModelCallBudgetExceeded(RuntimeError):
    pass


def is_verified_build_success(result: Optional[Dict]) -> bool:
    return bool(result and result.get("status") == "succeeded"
                and result.get('build_executed') is not False
                and (result.get("artifacts_checked") is True
                     or (result.get("validation_profile") == "obs"
                         and result.get("obs_status_checked") is True
                         and result.get("obs_candidate_checked") is True)))



def build_stop_action(result: Optional[Dict]) -> str:
    if not is_verified_build_success(result): return 'continue'
    review=(result or {}).get('functional_review') or {}
    if review.get('status')=='regression_found' or review.get('needs_intent') is True:
        return 'continue'
    return 'finish'  # pending without available evidence is a terminal build fact, not effective repair


class AutoRepairClient:
    """
    Lightweight Client:
        - Connects to the MCP Server
        - Sequentially retrieves packages and repairs them one by one (no parallelism)
        - Calls the history/cache/anti-duplication tools maintained by the server
        - Performs several LLM -> Tools cycles and build attempts
    """

    def _record_build_feedback(self, raw: str) -> Optional[Dict]:
        """Keep control feedback separate from the last real candidate validation."""
        result = parse_local_build_result(raw)
        self.last_tool_feedback = result or {'status': 'environment_error', 'build_executed': False,
                                             'reason': 'Invalid structured build response'}
        if result is not None and result.get('build_executed') is not False:
            self.latest_build_result = result
            self.last_actual_build = result
        elif getattr(self, 'latest_build_result', None) is None:
            # Preserve the old public field for callers with no real result yet.
            self.latest_build_result = self.last_tool_feedback
        return self.last_tool_feedback

    def _tool_timeout(self, tool_name: str) -> int:
        if tool_name == "check_build_result" and self.validator_backend in {"docker", "osc-local"}:
            section = "docker" if self.validator_backend == "docker" else "osc"
            config = getattr(self, "config", {})
            # Allow the bounded build to finish and return its probes/artifact evidence.
            build_timeout = int((config.get(section, {}) or {}).get("timeout_seconds", 3600))
            return max(600, build_timeout + 180)
        return 600

    def __init__(
        self,
        max_retries: int = 2,
        max_build_attempts: int = 3,
        max_tool_rounds: int = 30,
    ):
        self.exit_stack = AsyncExitStack()
        self.session: Optional[ClientSession] = None
        self.is_session_active = False

        self.model = os.getenv("LLM_MODEL", "gpt-5-mini")
        self.client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY"),
            base_url=os.getenv("OPENAI_API_BASE_URL") or os.getenv("API_BASE"),
            timeout=float(os.getenv("LLM_TIMEOUT_S", "180")),
        )

        config = load_config()
        self.config = config
        self.base_dir = get_path(config, "base_dir")
        self.result_dir = get_path(config, "result_dir", "auto_repair_results")
        self.temp_work_dir = get_path(config, "temp_work_dir", "temp_workspace")
        self.log_dir = get_path(config, "log_dir", "auto_repair_log_files")
        os.makedirs(self.result_dir, exist_ok=True)
        os.makedirs(self.temp_work_dir, exist_ok=True)
        os.makedirs(self.log_dir, exist_ok=True)
        self.validator_backend = get_validator_backend(config)

        self.server_script = "server.py"
        self.max_retries = max_retries
        self.max_build_attempts = max_build_attempts
        self.max_tool_rounds = max_tool_rounds
        self.max_completion_tokens = int(os.getenv("LLM_MAX_OUTPUT", "16000"))
        self.max_model_calls = int(os.getenv("EVIDENT_MODEL_MAX_CALLS", "30"))
        self.model_finish_reserve = int(os.getenv('EVIDENT_MODEL_FINISH_RESERVE', '8'))
        self.max_tool_calls = int(os.getenv("EVIDENT_TOOL_MAX_CALLS", "120"))
        self.model_call_count = 0
        self.tool_call_count = 0
        self.latest_model_error = None
        self.latest_build_result = None
        self.last_actual_build = None
        self.last_tool_feedback = None

    def _request_completion(self, messages: List[Dict], tools: List[Dict]):
        count = getattr(self, "model_call_count", 0)
        limit = getattr(self, 'max_model_calls', 30)
        if count >= limit:
            raise ModelCallBudgetExceeded("Model call budget exhausted")
        remaining = limit - count
        reserve = min(getattr(self, 'model_finish_reserve', 8), max(1, limit // 3))
        if remaining <= reserve:
            # Keep local reads/edits/packing/build feedback, but end optional research.
            research = {'history_case_tool', 'arch_knowledge_search_tool', 'get_failure_solution'}
            tools = [t for t in tools if t.get('function', {}).get('name') not in research]
            if not getattr(self, '_finish_notice_sent', False):
                messages.append({'role': 'user', 'content':
                    f'{remaining} model requests remain. Finish the smallest justified candidate, recompress verified extraction, run local validation, and use its feedback for correction. Optional research is closed. Return the report directly; the program saves it.'})
                self._finish_notice_sent = True
        self.model_call_count = count + 1
        return self.client.chat.completions.create(
            model=self.model, messages=messages, tools=tools,
            max_completion_tokens=getattr(self, "max_completion_tokens", 16000),
        )

    # --------------- Infrastructure ---------------
    def _log(self, tag: str, msg: str):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        path = os.path.join(self.log_dir, f"{tag}.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
        print(msg)

    async def connect(self, attempt: int = 1) -> bool:
        self._log("global", f"Connecting to server... (attempt {attempt})")
        try:
            params = StdioServerParameters(
                command="uv",
                args=["run", self.server_script],
                env=os.environ.copy(),
            )
            stdio_transport = await self.exit_stack.enter_async_context(
                stdio_client(params)
            )
            stdio, write = stdio_transport
            self.session = await self.exit_stack.enter_async_context(
                ClientSession(stdio, write)
            )
            await self.session.initialize()
            self.is_session_active = True
            self._log("global", "Connected to MCP server.")
            return True
        except Exception as e:
            self._log("global", f"Connect failed: {e}")
            if attempt < self.max_retries:
                await asyncio.sleep(3)
                return await self.connect(attempt + 1)
            return False

    async def list_tools(self) -> List[Dict]:
        assert self.session is not None
        resp = await self.session.list_tools()
        tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.inputSchema,
                },
            }
            for t in resp.tools
        ]
        return tools

    # --------------- Core Process ---------------
    async def process_all_packages(self):
        """Process all packages and switch to your own package name as needed"""
        if not self.is_session_active and not await self.connect():
            self._log("global", "Cannot connect to MCP server, exit.")
            return

        assert self.session is not None
        # Get the pending package from the server (keep it consistent with the original tool)
        pkg_resp = await self.session.call_tool(
            "get_packages_to_process", {"base_dir": self.base_dir}
        )

        pkg_info = json.loads(pkg_resp.content[0].text)
        if not pkg_info.get("success"):
            self._log("global", f"Get packages failed: {pkg_info.get('message')}")
            return

        packages = pkg_info.get("packages", [])
        package_filter = os.getenv("EVIDENT_PACKAGES")
        if package_filter:
            wanted = {p.strip() for p in package_filter.split(",") if p.strip()}
            packages = [pkg for pkg in packages if pkg in wanted]

        run_cfg = self.config.get("run", {}) or {}
        allowlist = run_cfg.get("package_allowlist") or []
        if allowlist:
            packages = [pkg for pkg in packages if pkg in set(allowlist)]

        limit_value = os.getenv("EVIDENT_PACKAGE_LIMIT") or run_cfg.get("max_packages")
        if limit_value:
            packages = packages[: int(limit_value)]

        self._log("global", f"Found {len(packages)} packages.")

        tools = self.model_tools(await self.list_tools())

        for idx, pkg in enumerate(packages, 1):
            self._log("global", f"\n=== [{idx}/{len(packages)}] {pkg} ===")
            try:
                await self.process_one_package(pkg, tools)
            except Exception as e:
                self._log(pkg, f"Fatal error: {e}\n{traceback.format_exc()}")

    def model_tools(self, tools: List[Dict]) -> List[Dict]:
        """Expose repair tools to the model, keeping orchestration tools private."""
        blocked = {
            "init_package_environment_tool", "get_packages_to_process",
            "check_repeat_tool_call", "check_tool_cache", "cache_tool_result",
            "reset_package_cache_tool", "record_tool_call_history",
            "track_file_modification_tool", "parse_build_result_tool",
            "update_prompt_with_history_tool",
        }
        if getattr(self, 'validator_backend', 'docker') != 'obs':
            blocked.add('modify_file_tool')
        return [t for t in tools if t["function"]["name"] not in blocked]

    async def process_one_package(self, package_name: str, tools: List[Dict],
                                  baseline_verified: bool = False):
        """Single package repair: several build attempts + several tool calls"""
        assert self.session is not None
        self.latest_build_result = None
        self.latest_model_error = None
        self.last_actual_build = None
        self.last_tool_feedback = None
        if self.validator_backend != "obs" and not baseline_verified and not self._reproduce_original_failure(package_name):
            return

        # 1) Initialize the temporary environment (copy the server to the temp directory)
        init_ret = await self.session.call_tool(
            "init_package_environment_tool",
            {
                "base_dir": self.base_dir,
                "package_name": package_name,
                "temp_work_dir": self.temp_work_dir,
                "result_dir": self.result_dir,
            },
        )
        init_data = json.loads(init_ret.content[0].text)
        if not init_data.get("success"):
            self._log(package_name, f"Init failed: {init_data.get('message')}")
            return

        package_path = init_data["package_path"]
        result_file = init_data["result_file"]
        self.latest_build_result = None
        self.latest_model_error = None
        self.model_call_count = 0
        self.tool_call_count = 0
        self._finish_notice_sent = False
        self._optional_unavailable = set()
        self._edit_failures = {}

        # 2) Read the system prompt word template
        with open("utils/prompts/merged_prompt_loop.txt", "r") as f:
            system_prompt_tpl = f.read()

        # 3) Multiple build attempts
        build_succeeded = False
        final_text = ""
        for attempt in range(1, self.max_build_attempts + 1):
            self._log(
                package_name,
                f"--- Build attempt {attempt}/{self.max_build_attempts} ---",
            )
            # clear per-attempt cache on server side
            try:
                await self.session.call_tool(
                    "reset_package_cache_tool", {"package_name": package_name}
                )
                self._log(package_name, f"Cache cleared for new attempt {attempt}.")
            except Exception as e:
                self._log(package_name, f"Cache clear failed on attempt {attempt}: {e}")

            # The server concatenates historical changes + the context of the current attempt and returns messages
            upd = await self.session.call_tool(
                "update_prompt_with_history_tool",
                {
                    "package_name": package_name,
                    "package_path": package_path,
                    "build_attempt": attempt,
                    "formatted_prompt": system_prompt_tpl.format(
                        package_name=package_name,
                        file_name=result_file,
                        temp_dir=package_path,
                    ),
                },
            )
            messages = json.loads(upd.content[0].text)["messages"]
            previous = self.latest_build_result
            if previous is not None:
                feedback = json.dumps(previous, ensure_ascii=False)
                log_path = previous.get("log_path")
                if log_path and os.path.isfile(log_path):
                    with open(log_path, "r", encoding="utf-8", errors="replace") as log_file:
                        feedback += "\nLatest local build log:\n" + log_file.read()[-30000:]
                messages.append({"role": "user", "content": feedback})

            # 4) LLM—Tools Closed Loop (Sequential Loop)
            content, build_ok = await self._llm_tools_loop(
                package_name, package_path, messages, tools
            )
            if build_ok:
                build_succeeded = True
                final_text = f"Build succeeded on attempt {attempt}.\n{content or ''}"
                break
            else:
                final_text = f"Build failed on attempt {attempt}.\n{content or ''}"
                result = self.latest_build_result
                feedback = getattr(self, 'last_tool_feedback', None) or result
                if self.latest_model_error or feedback is None or feedback.get("status") in {"environment_error", "timeout"}:
                    break
                if feedback.get("reason") in {"No candidate edit to rebuild", "Local build budget exhausted"}:
                    break

        # 5) Save the result
        with open(result_file, "w", encoding="utf-8") as f:
            f.write(final_text)
        self._log(package_name, f"Final saved to {result_file}")
        if not build_succeeded:
            self._log(package_name, "Max attempts reached without success.")

    def _reproduce_original_failure(self, package_name: str) -> bool:
        """Gate direct client use on an immutable, comparable local baseline."""
        profile = str((self.config.get("docker", {}) or {}).get("profile", "smoke"))
        if self.validator_backend == "docker" and profile != "strict-docker":
            self._log(package_name, "Repair requires strict-docker; smoke is toolchain-only.")
            return False
        if self.validator_backend not in {"docker", "osc-local"}:
            self._log(package_name, "Repair requires a local RPM validation backend.")
            return False
        source = Path(self.base_dir) / package_name
        info = inspect_package(source)
        if info["status"] != "ready":
            self._log(package_name, f"Input is {info['status']}: {info['reason']}")
            return False
        original_logs = sorted(source.glob("obs_log_*.txt"))
        if len(original_logs) != 1:
            self._log(package_name, "Exactly one original OBS log is required.")
            return False
        original_status = check_original_failure(original_logs[0])
        if original_status["status"] != "ready":
            self._log(package_name, f"Original OBS build is not failed: {original_status['reason']}")
            return False
        if self.validator_backend == "docker":
            environment = check_local_environment(self.config)
            if environment["status"] != "ready":
                self._log(package_name, f"Environment error: {environment['reason']}")
                return False
        baseline_root = Path(self.temp_work_dir) / "_baselines" / package_name / uuid.uuid4().hex
        snapshot = snapshot_package(source, baseline_root)
        output = baseline_root / "build"
        if self.validator_backend == "docker":
            built = run_docker_build_result(snapshot, package_name, self.config, output)
        else:
            built = run_osc_build_result(snapshot, package_name, self.config, output)
        comparison = compare_baseline(original_logs[0], built)
        (baseline_root / "baseline.json").write_text(json.dumps(
            {"build": built, "comparison": comparison}, ensure_ascii=False, indent=2), encoding="utf-8")
        if comparison["status"] != "match":
            self._log(package_name, f"Original failure is not locally comparable: {comparison['reason']}")
            return False
        return True

    async def _llm_tools_loop(
        self,
        package_name: str,
        package_path: str,
        messages: List[Dict],
        tools: List[Dict],
    ) -> Tuple[str, bool]:
        """Process LLM tool calls sequentially; enforce validation fallback at the end."""

        def _txt(x):
            # Compatible with MCP content which may be list[str|{text}]
            if isinstance(x, str):
                return x
            if isinstance(x, list):
                parts = []
                for it in x:
                    if isinstance(it, dict) and "text" in it:
                        parts.append(str(it["text"]))
                    elif hasattr(it, "text"):
                        parts.append(str(it.text))
                    else:
                        parts.append(str(it))
                return "\n".join(parts)
            return str(x)

        # The model call
        try:
            resp = self._request_completion(messages, tools)
        except Exception as e:
            summary = safe_model_error(e)
            self.latest_model_error = summary
            self._log(package_name, f"Model call failed: {summary}")
            return f"Model call failed: {summary}", False

        choice = resp.choices[0]
        rounds = 0
        latest_text = choice.message.content or ""

        did_upload = False
        did_check = False
        candidate_changed_since_check = False

        while rounds < self.max_tool_rounds and choice.finish_reason == "tool_calls":
            rounds += 1
            self._log(package_name, f"== Tool round {rounds}: ")

            messages.append({
                "role": "assistant",
                "content": choice.message.content,
                "tool_calls": [t.model_dump() for t in choice.message.tool_calls],
            })

            for tc in choice.message.tool_calls:
                tool_count = getattr(self, "tool_call_count", 0)
                if tool_count >= getattr(self, "max_tool_calls", 120):
                    self.latest_model_error = "ToolCallBudgetExceeded"
                    latest_text = (latest_text + '\nTool call budget exhausted; validating the latest completed candidate.').strip()
                    break
                self.tool_call_count = tool_count + 1
                tool_name = tc.function.name
                tool_args, argument_error = validate_tool_arguments(tool_name, tc.function.arguments, tools)
                if argument_error:
                    tool_ret = json.dumps(argument_error)
                    self._log(package_name, f'Tool argument rejected: {tool_name}: {tool_ret}')
                    messages.append({'role': 'tool', 'tool_call_id': tc.id, 'content': tool_ret})
                    continue
                self._log(package_name, f"Tool call: {tool_name}({tool_args})")
                unavailable = getattr(self, '_optional_unavailable', set())
                if tool_name == 'get_failure_solution' and package_name in unavailable:
                    messages.append({'role': 'tool', 'tool_call_id': tc.id, 'content': json.dumps({
                        'available': False, 'reason_code': 'analysis_material_missing',
                        'reason': 'This optional material is unavailable. Use the supplied build log instead of repeating the lookup.'})})
                    continue
                failures = getattr(self, '_edit_failures', {})
                edit_path = tool_args.get('file_path')
                if tool_name == 'apply_text_edits_tool' and failures.get(edit_path, 0) >= 2:
                    messages.append({'role': 'tool', 'tool_call_id': tc.id, 'content': json.dumps({
                        'success': False, 'reason_code': 'refresh_snapshot_required',
                        'reason': 'Repeated edit mismatch: read_file_snapshot_tool must read this file again before another edit.'})})
                    continue

                if tool_name in ["log_anomaly_detection_tool", "dependency_constrain_tool"]:
                    tool_args["input_dir"] = package_path
                if tool_name == "log_anomaly_detection_tool" and self.latest_build_result:
                    tool_args["log_path"] = self.latest_build_result.get("log_path")

                # Enforce upload-before-check for the OBS backend: checking
                # without a prior upload would validate the stale remote
                # state on OBS instead of the local changes.
                if (
                    tool_name == "check_build_result"
                    and self.validator_backend == "obs"
                    and not did_upload
                ):
                    try:
                        up_res = await self.session.call_tool(
                            "upload_file_to_obs_tool",
                            {"package_path": package_path},
                        )
                        up_txt = _txt(up_res.content)
                        self._log(
                            package_name,
                            f"[auto] upload before check => {up_txt[:300]}",
                        )
                        did_upload = up_txt.startswith("Upload successful.")
                        if not did_upload:
                            return f"OBS upload failed: {up_txt}", False
                    except Exception as e:
                        self._log(
                            package_name,
                            f"[auto] upload before check failed: {e}",
                        )
                        return f"OBS upload failed: {e}", False

                args_key = make_args_key(tool_name, tool_args)
                # Avoid repeated calls
                repeat_check = await self.session.call_tool(
                    "check_repeat_tool_call",
                    {
                        "tool_name": tool_name,
                        "args_key": args_key,
                        "max_repeat": 5,
                        "package_name": package_name,
                    },
                )
                repeat_allowed = json.loads(repeat_check.content[0].text).get(
                    "allowed", True
                )

                if not repeat_allowed:
                    tool_ret = json.loads(repeat_check.content[0].text).get(
                        "message", "repeated call blocked"
                    )
                else:
                    # Use cache mechanism to save call path
                    cache = await self.session.call_tool(
                        "check_tool_cache",
                        {
                            "call_key": args_key,
                            "tool_name": tool_name,
                            "package_name": package_name,
                        },
                    )
                    cache_data = json.loads(cache.content[0].text)
                    if cache_data.get("hit"):
                        tool_ret = cache_data["result"]
                    else:
                        try:
                            res = await asyncio.wait_for(
                                self.session.call_tool(tool_name, tool_args),
                                timeout=self._tool_timeout(tool_name),
                            )
                            tool_ret = _txt(res.content)
                            self._log(
                                package_name, f"Tool return text: {tool_ret[:1000]}"
                            )

                            if tool_name in [
                                "log_anomaly_detection_tool",
                                "get_structure_of_files",
                            ]:
                                if "error" not in tool_ret.lower():
                                    await self.session.call_tool(
                                        "cache_tool_result",
                                        {
                                            "call_key": args_key,
                                            "result": tool_ret,
                                            "package_name": package_name,
                                        },
                                    )
                        except asyncio.TimeoutError:
                            if tool_name == "check_build_result" and self.validator_backend in {"docker", "osc-local"}:
                                tool_ret = json.dumps({"status": "timeout", "build_executed": False,
                                    "reason": "Build tool response deadline exceeded; candidate validation is inconclusive"})
                            else:
                                tool_ret = f"Error: Tool {tool_name} timed out"
                            self._log(package_name, f"Tool return text: {tool_ret}")
                        except Exception as e:
                            tool_ret = f"Error: Tool {tool_name} failed: {e}"

                    await self.session.call_tool(
                        "record_tool_call_history",
                        {"call_key": args_key, "package_name": package_name},
                    )

                # Mark whether the build has been uploaded/verified
                if tool_name == "upload_file_to_obs_tool":
                    did_upload = tool_ret.startswith("Upload successful.")
                    if self.validator_backend == "obs" and not did_upload:
                        return f"OBS upload failed: {tool_ret}", False
                try:
                    body = json.loads(tool_ret)
                except (TypeError, ValueError):
                    body = {}
                if not isinstance(body, dict):
                    body = {}
                if tool_name == 'check_build_result' and body.get('build_executed') is not False:
                    did_check = True
                    candidate_changed_since_check = False
                if tool_name == 'get_failure_solution' and body.get('reason_code') == 'analysis_material_missing':
                    self._optional_unavailable = unavailable | {package_name}
                if tool_name == 'read_file_snapshot_tool' and body.get('success'):
                    failures.pop(edit_path, None)
                if tool_name == 'apply_text_edits_tool':
                    if body.get('success'):
                        candidate_changed_since_check = True
                        failures.pop(edit_path, None)
                    elif body.get('reason_code') in {'snapshot_stale', 'fragment_not_unique'} or any(
                            s in str(body.get('reason', '')) for s in ['match exactly once', 'SHA-256 changed']):
                        failures[edit_path] = failures.get(edit_path, 0) + 1
                self._edit_failures = failures
                if tool_name == 'compress_to_archive_tool' and tool_ret.startswith('Success:'):
                    candidate_changed_since_check = True

                # Feed back the tool result
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": tool_ret}
                )

                # If it's a build verification, parse the result immediately
                if tool_name == "check_build_result":
                    feedback = self._record_build_feedback(tool_ret)
                    if build_stop_action(feedback) == "finish":
                        return latest_text, True
                    if feedback and feedback["status"] in {"environment_error", "timeout"}:
                        return latest_text, False

            if getattr(self, 'latest_model_error', None) == 'ToolCallBudgetExceeded':
                break
            # Continue to the next round of models
            try:
                resp = self._request_completion(messages, tools)
                choice = resp.choices[0]
                latest_text = choice.message.content or latest_text
            except Exception as e:
                self.latest_model_error = safe_model_error(e)
                self._log(package_name, f"Model continuation failed: {self.latest_model_error}")
                break

        if getattr(self, 'latest_model_error', None) not in {None, 'ModelCallBudgetExceeded', 'ToolCallBudgetExceeded'}:
            return latest_text, False

        # ---------- Fallback: If the model does not explicitly perform upload/verification build, it is enforced by the client ----------
        if self.validator_backend == "obs" and not did_upload:
            try:
                up_res = await self.session.call_tool(
                    "upload_file_to_obs_tool", {"package_path": package_path}
                )
                up_txt = _txt(up_res.content)
                self._log(
                    package_name,
                    f"[fallback] upload_file_to_obs_tool => {up_txt[:300]}",
                )
                # Feed the results back (for subsequent prompts/records)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": "fallback_upload",
                        "content": up_txt,
                    }
                )
                if not up_txt.startswith("Upload successful."):
                    return f"OBS upload failed: {up_txt}", False
            except Exception as e:
                self._log(package_name, f"[fallback] upload failed: {e}")
                return f"OBS upload failed: {e}", False

        if not did_check or candidate_changed_since_check:
            try:
                if self.validator_backend in {'docker', 'osc-local'} and (Path(package_path) / 'extracted').is_dir():
                    packed = await self.session.call_tool('compress_to_archive_tool', {'package_path': package_path})
                    packed_text = _txt(packed.content)
                    self._log(package_name, f'[fallback] compress_to_archive_tool => {packed_text[:1000]}')
                    if not packed_text.startswith('Success:'):
                        self._record_build_feedback(json.dumps({'status': 'failed', 'build_executed': False,
                            'reason': 'Candidate packing not completed: ' + packed_text}))
                        return latest_text, False
                chk_res = await asyncio.wait_for(
                    self.session.call_tool(
                        "check_build_result",
                        {"input_dir": package_path, "package_name": package_name},
                    ),
                    timeout=self._tool_timeout("check_build_result"),
                )
                chk_txt = _txt(chk_res.content)
                self._log(
                    package_name, f"[fallback] check_build_result => {chk_txt[:300]}"
                )

                feedback = self._record_build_feedback(chk_txt)
                if build_stop_action(feedback) == "finish":
                    return latest_text, True
            except asyncio.TimeoutError:
                feedback = self._record_build_feedback(json.dumps({"status": "timeout", "build_executed": False,
                    "reason": "Fallback build tool response deadline exceeded; candidate validation is inconclusive"}))
                self._log(package_name, f"[fallback] check failed: {json.dumps(feedback)}")
            except Exception as e:
                feedback = self._record_build_feedback(json.dumps({'status': 'environment_error', 'build_executed': False,
                    'reason': f'Fallback build response failed: {type(e).__name__}'}))
                self._log(package_name, f"[fallback] check failed: {json.dumps(feedback)}")

        # Default failure, return to the upper layer to continue the next attempt
        return latest_text, False

    async def cleanup(self):
        try:
            await self.exit_stack.aclose()
        except Exception as e:
            self._log("global", f"Cleanup error: {e}")
        self.is_session_active = False
        self.session = None
        self._log("global", "Cleanup completed.")


async def main():
    cli = AutoRepairClient()
    try:
        await cli.process_all_packages()
    finally:
        await cli.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
