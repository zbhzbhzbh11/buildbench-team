# Agent 0.5.8 运行集成补充

版本号保持 0.5.8，方法为 `initial-evidence-direct.4`。本次吸收队友压缩包中有用的运行与验证机制，保留当前自主取证、局部编辑、多文件事务、问题/失败记忆、静态保护和候选复核。旧源码包和旧八例测试记录保持不变；本次不恢复付费测试。

## 两种运行方式

正式入口 `python -m src.main`：平台提供初始日志和工作区，模型读取/修改源码，退出后平台独立构建。正式 Agent 不执行构建、生成器、Shell 或安装依赖，也不从宿主接收新日志。

开发入口 `python -m tools.development_runner`：由本地宿主组织同一控制器的多轮修复，新日志经候选/环境/目标/哈希校验后进入下一轮。构建只由宿主执行。

```mermaid
flowchart TD
    A[原始工作区和初始失败日志] --> B[同一 0.5.8 取证与修复控制器]
    B --> C[候选源码与实际修改记录]
    C --> D[干净重放和源码包往返校验]
    D --> E[目标完整构建与包清单 / ELF 校验]
    E -->|通过且在总时限内| F[开发验证成功]
    E -->|代码失败：绑定新日志| G[失败指纹 / 历史修改 / 假设]
    G --> B
    E -->|环境错误 / 超时 / 不完整| H[停止并保留证据]
    I[共同费用 / HTTP / Token / 时间账本] --- B
    I --- D
    I --- E
```

## 正式托管模型通道

平台完整注入 `BB_MODEL_BASE_URL`、`BB_MODEL_NAME`、`BB_MODEL_TOKEN_FILE` 时自动选择托管通道。使用平台地址下 `/chat/completions`、完整 assistant/tool 历史、`max_completion_tokens`、`store=false`、`n=1`，非流式且禁止自动 HTTP 重试。配置不完整、响应不完整或 usage 无法确认时返回失败回执，不回退个人凭据。工具参数继续经过当前 Agent 的合同和源码权限校验。

平台用量记录在 `output/runtime-state/platform-usage.json`，人民币费用为 null。默认托管总期限为 1200 秒、单次响应 600 秒，可通过 `BB_AGENT_MAX_SECONDS` 和 `BB_AGENT_MODEL_TIMEOUT` 设置；单次不得超出归档合同的 600 秒。默认不叠加个人 1 元、固定累计 token/HTTP 小门槛；显式配置的容量限制仍生效。Linux 绝对期限包括初始化、响应读取和工具执行。

官网页面目前未能通过检索工具读取；实现以压缩包中的 `model-access-v0.1-20261016` 适配合同为参考。离线合同测试不代表官网 Hosted Smoke 已通过，也不代表当前官网允许修改后的构建反馈进入正式 Agent。

## 开发闭环使用

在 `development/fullfile-agent` 目录执行：

```powershell
python -m tools.development_runner --help
```

真实运行要求预先准备正常 `input/case.json`、`input/initial-build.log`、`input/source/` 和 `work/repo/input/`，以及宿主 Docker、Git、dpkg-source、dpkg-deb。先完成环境准备和原始失败复现，再提供已批准的模型配置与预算。例如，下列路径和金额均需替换为实际批准配置：

```text
python -m tools.development_runner \
  --workspace /absolute/prepared-case \
  --output /absolute/new-development-session \
  --environment /absolute/validation-environment.json \
  --build-profile /absolute/pinned-build-profile.json \
  --ledger /absolute/shared-model-ledger.json \
  --budget-cny APPROVED_TOTAL \
  --seconds APPROVED_TOTAL_SECONDS \
  --max-http-attempts CONFIGURED_HTTP_LIMIT \
  --token-limit CONFIGURED_TOKEN_LIMIT \
  --build-timeout CONFIGURED_BUILD_SECONDS
```

`--seconds` 是整个开发会话期限，包含源码回包和构建，必须为构建留足时间；不是只给模型的时间。`--max-iterations` 可选，不设置时没有固定三轮上限，由共同容量、时限及进展决定停止。每轮不重置费用、HTTP、token 或时间。`--budget-cny` 为共享账本总上限，不再叠加逐例 1 元限制；同一 ledger 可以服务多个显式开发会话。共享账本恢复只能收紧既有上限。

模型额度耗尽后不再发起请求，但已有实际修改且总时限仍充足时，仍会独立验证该候选；通过可记录开发构建成功，失败则保留结果并停止。构建计数器不再将显式配置限制在旧的 9 次以内，仍保留持久计数和单构建运行槽。

`validation-environment.json` 至少提供已知 `target_arch`，推荐包含实际固定构建配置、架构、发行版、镜像身份。三架构构建 profile 示例：

```json
{
  "image": "sha256:REPLACE_WITH_ACTUAL_64_HEX_IMAGE_ID",
  "architecture": "riscv64",
  "distribution": "ubuntu",
  "release": "24.04",
  "series": "noble",
  "network": "none",
  "timeout_seconds": 7200
}
```

固定 profile 会使用本地不可变镜像、`--pull never --network none`，核对架构与发行版，缺依赖直接报环境问题。镜像必须预先装好目标 Case 的依赖。省略 profile 的原 apt 构建后端仍属未锁定近似环境，不得称为官网精确环境；跨轮实际环境指纹变化会停止并报告环境错误。ELF 检查支持 amd64 / arm64 / riscv64，检查 ELF64、小端和 e_machine，不证明所有 ISA 扩展、ABI 或静态库成员正确。

固定镜像内的 Python 仅用于额外的文件系统/执行探针，缺少时记录 `unavailable_optional_probe`；已有 Python 但探针执行失败仍会停止。软件包声明的 Python 及其他依赖仍由 `dpkg-checkbuilddeps` 严格检查，不会因该可选探针而忽略。发行版名称、版本号分别独立检查，任一不匹配立即停止。

真实 Linux 源码包往返样例发现：dpkg-source 按解包 umask 将未改字节的 `debian/rules` 从 0755 规范化为 0775。往返检查现只允许并明确记录这种“仅组写权限位变化”；源码字节、可执行位、特殊权限、链接及其他模式差异仍必须符合原检查，不放宽源码事务或测试保护。

恢复会话绑定原始输入、源码快照、环境、Provider、配置以及持久费用/容量账本的身份和路径；不能换空账本重置预算。存在没有完成记录的 attempt 时拒绝自动重发，先保留并检查日志。已成功或环境未完成的会话不会自动再次运行。

## 路径和费用策略

正式 manifest 的 `patch_policy.allowed_paths` / `forbidden_paths` 约束实际写入，禁止优先；新建、事务和恢复均使用同一策略。manifest 身份变化和恢复时策略变化会拒绝，元数据不能通过改写自身放宽权限。旧无 manifest 的 Case 保留原策略。

个人模型通道仍要求显式 Provider、匹配端点、价格与凭据。可选 `BB_AGENT_CACHED_INPUT_CNY_PER_M` 仅影响有效缓存 token 的结算；缺失/非法缓存信息按未缓存价，预留仍按未缓存上界。`BB_AGENT_LEDGER` 可配置跨 Case 账本，`BB_AGENT_MAX_CNY` 此时代表总额。未指定共享账本的旧个人单次入口保留默认 1 元以兼容现有调用器，该值可配置，不影响上述开发 CLI 的显式总预算。旧账目不重估；改变计价身份会拒绝继续混写。

## 验证口径

离线单元测试、脚本模型的两轮反馈测试、托管接口本地 HTTP 合同、真实目标构建和官网成绩分别记录。脚本模型不是 DeepSeek 实测。开发构建成功不等于单次正式 Agent 修复成功；没有原始同环境失败对照时，也不能断言通过完全由补丁带来。

当前补充不保证达到 60% 修复率，也不能保证任意未知包都可运行。交付以完整回归输出、Python 3.11 兼容/运行证据、源码包清单和 SHA-256 为准。`.3` checkpoint 不自动迁移到 `.4`，应保留旧审计并为新批次使用新输出目录。
