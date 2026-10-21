# EvidenT Build-Bench 0.1.3-official-profiles.1

## 官方十例的独立 DeepSeek 配置

宿主执行器 `tools.evident_eval.official_suite` 支持通过 `--model-profile` 为新批次选择
DeepSeek 官方 `deepseek-flash`，端点固定为 `https://api.deepseek.com/responses`。
新批次独立复制和冻结模型配置、Agent ZIP、宿主代码、源码及验证配置；不会修改旧 Luna 批次。
准备后保留 `STOP`。`--check-ready` 不调用模型或构建；`--preflight` 只核对冻结依赖，
不编译源码；真实案例执行必须另行明确启用。

DeepSeek 可通过 `DEEPSEEK_API_KEY_FILE` 读取私有凭据，或通过 `DEEPSEEK_API_KEY` 提供。
新批次显式设置 `DEEPSEEK_BILLING_MODE=usage_only`，只记录请求和 token，费用未知时不沿用
其他模型价格，也不使用旧金额账本。旧调用未设置该选项时保持原计费行为。
执行器只传递选定 Provider 的密钥文件路径，清除其他模型的环境覆盖；密钥不写入配置和 ZIP。
推理设置保持 `reasoning.effort=none`、输出上限 16000，DeepSeek 不自动重试。
可在独立配置中指定单例串行、2 CPU、CPU 集合和 8 GiB；官方原始材料保持只读。

## NovaCode gpt-5.6-luna

新增独立 Provider，保留 DeepSeek/LongCat 的选择方式和默认设置。选择方式：

```bash
export EVIDENT_PROVIDER=novacode
export NOVACODE_MODEL=gpt-5.6-luna
export NOVACODE_API_KEY_FILE=/home/wzy/.config/buildbench/novacode.key
export NOVACODE_BILLING_MODE=usage_only
python -m src.main
```

密钥也可由 `NOVACODE_API_KEY` 提供，优先于文件。模型及接口严格匹配
`gpt-5.6-luna`、`https://ai.novacode.top/v1/responses`，不自动改用其他模型或服务。
按照用户要求，NovaCode 默认只记录请求和 token 用量，不执行金额限制；账本记录
`status=unpriced`、`cost_cny=null`、`cost_complete=false`。已有 `spent_cny`
只表示已知费用，不代表此次请求免费。失败请求用量未知时同样保留记录。
旧 Provider 的金额预留和限制不变。

需要按金额计费时，显式设置 `NOVACODE_BILLING_MODE=metered`，并提供
`NOVACODE_INPUT_CNY_PER_M`、`NOVACODE_CACHED_INPUT_CNY_PER_M`、
`NOVACODE_OUTPUT_CNY_PER_M` 三项人民币每百万 token 单价；不会默认沿用旧单价。

WSL 可直接连接；如某次运行确需代理，可仅为该 Provider 设置
`NOVACODE_HTTPS_PROXY=http://可访问代理地址:端口`。不会修改系统代理或自动启动转发服务。
Responses 请求设置 `store=false`；NovaCode 沿用现有超时最多重试两次的策略，保留监督进程和时间预算。
本次验证为合成工具往返与离线回归，没有运行 libbpp-core、libunwind。

此版本在 `evident-baseline` 分支的 `31e7d00`（原 Agent 0.1.3）上增加运行时间限制。基于 zcyyc/EvidenT 上游提交 `5eb128f95159edd91aa86ec0c02c7828f03b70ac`，MIT 许可见 `src/LICENSE`。保留单一修复循环、四类证据状态和受保护的完整文件编辑。

## 启动与目录

使用 Python 3.11 标准库，正式入口为 `python -m src.main`。通过 `BB_WORKSPACE` 指定工作区，默认 `/workspace`；读取只读 `input/`，修改 `work/repo/`，结果和诊断写入 `output/`。正常完成写出 `agent-result.json`；构建是否成功仍依据独立验证，不能由 completed 推断。

## 时间限制

- 从入口模块加载开始统一计时，包含工作进程启动、初始化、模型请求、工具操作与收尾。
- 默认总预算 1200 秒；1140 秒停止新增工作，保留已应用的修改并写出结果，停止原因为 `time_budget_exhausted`，不再请求模型 finish。
- 1190 秒仍未结束时，由入口监督进程强制终止工作进程。Linux 同时终止该进程组；退出码 124，写出 `runtime-error.json`，不留下成功完成记录。强制终止可能无法保存完整轨迹。
- 单次模型请求默认最多 180 秒，并取剩余工作时间和 600 秒上限的较小值；墙钟等待覆盖完整响应，防止慢速持续收包绕过 socket 超时。超时或断流不自动重试，输出截断也不自动再生成，未完成的工具调用不执行。
- 文件遍历和搜索定期检查截止时间，阻塞 I/O 由监督进程兜底。已完成的文件修改仍采用原子替换与哈希保护。
- `EVIDENT_RUN_SECONDS` 只允许将总预算缩短为正数，不允许超过 1200 秒或使用 NaN/无穷大。两个停止阈值等比例缩短，适合快速测试。
- 必须通过正式入口获得进程终止保障；直接调用内部 `AutoRepairClient.run()` 或 `run_worker()` 不会创建监督进程。历史宿主多案例运行器尚未迁移到监督入口，不作为本次时间限制验收路径，也不得把其整例构建耗时等同于 Agent 运行时间。

上述数值针对已确认的 Hosted Smoke 时间策略，正式评测设置以组织方公告为准。

## 模型与费用

沿用 baseline 模型接口：默认读取 `DEEPSEEK_API_KEY` 使用 DeepSeek Responses；设 `EVIDENT_PROVIDER=longcat` 时读取 `LONGCAT_API_KEY`，使用 LongCat-2.0 Responses。未接入官方 Chat Completions；本次实现不能作为 Hosted Smoke 合规或通过证明。凭证仅在运行时提供，不写入提交包。

默认费用预算 30 元；`EVIDENT_LEDGER` 可指定共享账本。每次调用先预留费用，用量未知时保留全部预留，缓存费用只根据已验证用量结算。预算是保守估算，不是供应商账单。

## 修复与验证边界

完整文件替换拒绝清空非空文件，并拒绝对大文件进行缺失大半内容的可疑替换；这是片段防护，不是功能正确性证明。竞赛模式不启动 Docker，缺少外部验证时保持 unverified。开发模式使用绑定候选哈希的宿主构建回调；宿主不负责诊断或修改源码。

## 测试

在本 Agent 目录执行 `python -B -m unittest discover -s tests -q`。`tests/test_runtime.py` 覆盖累计超时、初始化共享预算、收尾保留修改、阻塞请求、禁止重试以及通过正式模块入口终止阻塞进程。

本次测试不调用真实模型、不运行真实软件包构建；未上传官网或运行 Hosted Smoke、bb ready。提交 ZIP 仅包含 agent.yaml、requirements.lock、README.md 与 src，不含测试、凭证、费用账本和案例源码。
