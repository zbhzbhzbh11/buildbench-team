# my-agent 0.4.2 — 通用修复开发基线

这是开发原型，尚不是合格的正式比赛提交包。使用 Python 3.11 标准库，无需安装第三方依赖；实现和自测均位于 `src/`。仓库中的 `examples/hello-agent/` 保存已通过官方 Hosted Smoke Test 的 rc.3 快速开始示例，仅作为协议回归基准，不参与本 Agent 的通用修复决策。

## 架构与实现范围

- `case_loader.py`：复制已解压公开源码和失败证据，记录文件摘要与模式，拒绝已有目录或重叠路径。
- `log_analyzer.py`、`evidence.py`：限制日志扫描量，排序根因候选，提取带行号的日志与源码证据，按需搜索和读取文件。
- `llm_client.py`、`prompts.py`：调用可配置的 HTTPS Chat Completions 兼容接口，解析 JSON，校验本地结构，并限制重试、时间、调用次数及 Token 预算。
- `repair_controller.py`、`policy_guard.py`、`edit_tools.py`：统一诊断、预览与事务应用；检查已读取源码、文件摘要、唯一替换、路径和测试保护，最多修改 3 个文件、150 行；事务失败时回滚。
- `dev_driver.py`：开发命令入口；`main.py`：比赛协议入口。

仅进行 L0 策略检查及 Python AST 语法检查，不执行软件包代码。模型提供方、地址和名称均在运行时指定，未设置默认已验证模型。Prompt 版本为 `repair-dev.0.4.2`；每次运行记录 Prompt 摘要、模型标识、请求 ID 和接口报告的 Token 用量。生成结果可能不确定，不使用推理缓存或预置 Case 修复答案。只读取证最多进行 7 轮，之后必须给出补丁计划或无修改诊断，避免无限检查循环。开发模式可接收本地验证器传入的跨轮修复状态，参考上轮构建失败和已试过的候选。

## 运行环境

在 Linux/WSL 中进入本仓库的 `agent/` 目录，推荐使用 Python 3.11。此前离线准备和证据分析也在 WSL Python 3.10.12 上验证，完整自测在 Python 3.11.9 镜像中验证。

准备和后续运行必须使用相同的绝对路径与文件系统视图。工作区标记绑定准备时的路径，不能在容器内以 `/workspace` 准备后换用另一宿主路径继续运行。

## 准备独立工作区

源码必须提前解压；当前版本不支持源码归档的解压与重新打包。请将示例路径替换为实际绝对路径。

```bash
python3 -m src.dev_driver --phase prepare \
  --source /absolute/path/to/public-case/baseline \
  --log /absolute/path/to/public-case/inputs/target-failure.log \
  --case-json /absolute/path/to/public-case/inputs/case.json \
  --workspace /absolute/path/to/new-dev-workspace

python3 -m src.dev_driver --phase evidence --workspace /absolute/path/to/new-dev-workspace
```

`evidence` 完全离线。每次调用创建独立的 `output/run-...` 目录。修改应用后如需再次尝试，应准备新工作区；加载时会拒绝偏离基线的源码。

## 配置在线模型

```bash
export BB_DEV_ALLOW_NETWORK=1
export BB_DEV_MODEL_PROVIDER=openai-compatible
export BB_DEV_MODEL_BASE_URL='https://你的模型服务地址/v1'
export BB_DEV_MODEL_NAME='你的模型标识'
read -r -s -p 'Model API key: ' BB_DEV_MODEL_API_KEY
export BB_DEV_MODEL_API_KEY
printf '\n'
```

基础地址通常以 `/v1` 结尾，不要重复添加 `/chat/completions`。使用你获准访问的服务；公开 Case 的证据和相关源码片段会发送到该接口。密钥只通过进程环境提供，不写入命令参数、源码、README、项目 `.env` 或提交包。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `BB_DEV_MODEL_TIMEOUT_S` | 60 | 每次请求超时，范围 1–180 秒 |
| `BB_DEV_MODEL_MAX_OUTPUT` | 4000 | 输出预算，范围 128–16000 Token |
| `BB_DEV_MODEL_TOKEN_FIELD` | `max_completion_tokens` | 仅在服务要求时改为 `max_tokens` |
| `BB_DEV_MODEL_JSON_MODE` | 1 | 服务不支持 `response_format` 时设为 0；仍执行本地结构校验 |
| `BB_DEV_MODEL_TOKEN_BUDGET` | 80000 | 单次运行的保守 Token 预留预算，范围 1000–2000000 |
| `BB_DEV_MODEL_MAX_CALLS` | 10 | 单次运行模型调用上限，范围 1–50 |
| `BB_DEV_TOOL_MAX_CALLS` | 40 | 单次运行只读工具调用上限，范围 1–500 |
| `BB_DEV_RUN_TIMEOUT_S` | 600 | 单次运行总时限，范围 30–3600 秒 |

不自动切换付费模型。拒绝重定向；HTTP 仅允许用于回环地址开发测试。接口未返回用量时保持空值，预算使用保守的 UTF-8 字节数、输出限额和额外开销进行预留，可能与实际账单不同。凭证及传输错误响应正文不记录到日志。模型偶发返回无效 JSON 时最多有限重试两次，每次仍计入调用与预算上限，原始无效正文不会持久化。

## 开发流程

```bash
python3 -m src.dev_driver --phase ping --workspace /absolute/path/to/new-dev-workspace
python3 -m src.dev_driver --phase diagnose --workspace /absolute/path/to/new-dev-workspace
python3 -m src.dev_driver --phase edit --dry-run --workspace /absolute/path/to/new-dev-workspace
python3 -m src.dev_driver --phase repair --workspace /absolute/path/to/new-dev-workspace
```

1. `ping`：不发送 Case 内容，仅验证连通性及最小 JSON 响应。
2. `diagnose`：允许只读分析源码和日志，生成有证据支撑的诊断。
3. `edit`：预览经过校验的候选修改，不修改源码。
4. `repair`：在副本中应用一次通过检查的事务；被拒绝的方案最多修正三次，接受候选后停止。

`repair` 会重新请求模型，无法保证与此前预览产生相同补丁。

### Docker 联网开发封装

仓库根目录的 `tools/run-networked-development-case.sh` 可在与正式 managed
runtime 一致的 `python:3.11.9-slim-bookworm`、`linux/amd64` 容器中准备一个全新
工作区并执行指定阶段。Agent 和公开 Case 只读挂载，开发工作区单独可写；脚本仅将白名单
内的 `BB_DEV_*` 模型配置转发给临时容器，不挂载 Docker Socket。

先加载本地 Provider 配置，再从仓库根目录运行：

```bash
source "$HOME/.config/buildbench/novacode-env.sh"

bash tools/run-networked-development-case.sh \
  --case /absolute/path/to/public-case \
  --workspace /tmp/new-buildbench-workspace \
  --phase ping
```

每次调用必须使用不存在的新工作区路径。脚本兼容公开数据集的
`source/input`、`logs/target-failure.log`、`case.json` 布局，以及旧版的
`baseline`、`inputs/target-failure.log`、`inputs/case.json` 布局。失败工作区会保留
以供检查，但不得作为下一次尝试的输入。

输出包括 `evidence.json`、`history.json`、`diagnosis.json`、`events.jsonl` 和 `agent-result.json`；编辑阶段另有 `edit-plan.json` 和 `candidate.diff`，应用时在 `backups/` 保存原始字节。它们均为 Agent 包外的运行产物。变更路径由实际文件摘要与模式计算。

退出码 0 表示开发阶段完成，2 表示配置、预算、策略或提供方阻塞，1 表示意外内部错误。`candidate_unverified` 表示未执行功能测试或目标构建。

## 验证与已知限制

```bash
python3 -m unittest discover -s src/tests -v
```

Agent 自测及官方 rc.3 结构检查用于检验程序行为；实际测试数量以本次运行结果为准。测试使用合成临时 Case 和本地 HTTP 模拟服务，不证明在线模型可用性或真实修复效果。公开 lua-struct Case 已完成离线分析，不属于保留集评估，源码不含参考修复。

Agent 内部尚未实现 L1 可执行测试、隔离构建工作器、目标架构完整重建、归档与补丁文件编辑、任意文件增删、非 UTF-8 文件处理及全仓语义分析。仓库根目录的开发工具可在 Agent 外部进行最多三轮隔离重建和状态反馈。Agent 不执行软件包命令，不访问 Docker Socket，不调用官方 Validator。静态绕过检查是启发式策略，不能证明语义正确；路径检查假定没有恶意并发写入，不能替代操作系统或容器隔离。

## 比赛协议入口

`python -m src.main` 读取 `BB_WORKSPACE`，遵循 v0.1 输出结构，并仅在显式提供完整 `BB_RUNTIME_*` 配置时执行通用 `repair` 流程。`BB_DEV_*` 只供 `src.dev_driver` 的联网开发流程使用，不会被比赛协议入口复用。未配置运行时 Provider 时会记录阻塞和无修改结果后正常退出；不会回退到 Hello 固定答案。当前 Hosted Runner 不会注入这些变量且禁用网络。正式参赛前仍须按组委会公布的接口接入允许的模型提供方，再重新运行协议检查和干净目标构建验证。

实现时参考的接口文档：[Chat Completions](https://developers.openai.com/api/reference/resources/chat)、[结构化输出与 JSON 模式](https://developers.openai.com/api/docs/guides/structured-outputs)。JSON 模式本身不保证结构有效，Agent 会在本地继续校验。
