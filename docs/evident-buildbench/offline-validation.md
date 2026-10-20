# M1 独立适配离线验收

已实现 Python3.11 标准库 Agent，基于原始 EvidenT 唯一决策循环。保留四类证据、全文修改、候选绑定反馈和跨轮历史。历史答案库关闭，知识允许空命中。首版不移植有评测重叠风险的知识数据，不新增局部编辑。

Agent 测试32项：文件越界/链接/输入保护、长文件与重复读取、hash版本、真实写入回执、失败回滚、缓存失效、最新反馈、Debian元数据、真实多工具配对、非法JSON、截断不写入、未知用量、超时、累计HTTP超过110不终止、原子并发预留、停滞合法finish。Windows31通过、1项链接权限测试跳过；Linux32通过。

宿主5项通过，包括真实dpkg-source双次quilt导出、完整树往返、可执行位和干净diff重放；正式冻结缺失/包变更拒绝、已完成Agent仅恢复导出、未完成Agent不自动重跑。

一次独立只读审查发现2项Important已修复：正式evaluate强制冻结和包/commit/清单/参数身份；完成后导出中断恢复，不重复模型调用。宿主JSON改为原子替换。原始RED与后续GREEN由会话工具记录；运行原始证据在本轮测试目录。

实际官方 rc.3 ./bb check、./bb package 已通过。当前标准包SHA256为6c9b55545816d2c1d28a4e7a1fddd7be236410c69bdaaa8338d65ded1ed111cc，15文件，14422字节。官方目录不允许tests，README实际必需，因此构造只含agent.yaml/requirements.lock/src/README.md的独立提交树；未修改旧正式入口。官方容器只挂载Starter Kit根可写，故ZIP生成到其独立dist文件后复制核SHA。

包不含旧EvidenT外部引用、MCP/SDK安装要求、宿主工具、数据集、密钥或账本。未运行bb ready；不称比赛就绪。真实模型/Case及网页成绩仍待M2—M4。

当前官方团队已登录“西电构智”，历史6次验证均终态，无活动任务。数据集显示v0.1-target-evidence-20260912T1308Z，与历史验证一致。网页当前接收manifest.json和各Case的worktree/input完整Debian源包。


## 2026-10-20 跨架构分支 0.1.5 官方接口与 Hosted Smoke

本节是新一轮结果，不覆盖以上历史记录。分支为 `evident-cross-architecture-20261016`，代码提交 `bfbaabdd6ab0e569a14b9883b827ccde555c770b`。

### 修改

正式入口使用 `BB_MODEL_BASE_URL`、`BB_MODEL_NAME`、`BB_MODEL_TOKEN_FILE` 调用 Chat Completions。保持完整 assistant/tool 消息，发送 store=false、n=1、max_completion_tokens，关闭自动重试。错误返回失败回执和非零退出。平台用量独立于个人人民币账本。

兼容 task.json/manifest 工作区及其修改路径规则。默认 Linux Agent 初始化至控制器执行1200秒，单次模型完整响应600秒且受剩余总预算约束。最终回执序列化跟在控制器预算之后，不将其描述为绝对覆盖全部进程生命周期。

个人 LongCat/DeepSeek 仍可在显式 development 模式使用。本地 Smoke 启动器同步传入开发模式。原控制器轮数、修复策略、提示词和全文编辑方式保留，未迁入0.2.x的symbols/ABI限制。

### 验证

- WSL Python3.12：82/82通过，无跳过。
- Docker python:3.11.9-slim，关闭外网：82/82通过，无跳过。测试中的HTTP服务仅为容器内合成服务，没有真实模型调用。
- 宿主验证工具：41项中39通过、2跳过；不把跳过计为通过。
- 官方 Starter Kit rc.4 下载SHA256核对一致。执行 runner.check_agent 与 runner.package_agent（bb check/package对应实现），检查通过。
- 提交ZIP含18文件，23592字节。SHA256：`7264eed24a71e5bb67d33cfeea2d471a18544400beea9ee1314010365e6fb4ce`。18个文件与代码工作树逐字节一致。

### 官网结果

提交ID：`20261020T072145Z-5fd9a470`。Run：`hosted-20261020T072145Z-5fd9a470-b2614719c7f1`。

官网静态检查通过，公开hello初始构建失败复现通过。Hosted Smoke最终 **0/1**：模型接入失败，Agent执行失败，最终构建未运行。Agent日志明确显示 `model_error: hosted_http_error (HTTP 502)`，退出码1。页面说明“响应或用量未完整确认，已阻止继续调用”。

这是本次新运行的实际结果，不引用历史0.2.5的通过记录。现有证据不能确认第几次请求失败、上游原始错误或用量结算；也不能据此认定 Agent 修复能力下降，或者声称适配已经端到端成功。本实现使用 stream=false，页面通用的流式处理建议本身不证明客户端流式逻辑有错。

未自动重试或切换个人接口。没有确认最终参赛版本，没有执行24例评估，没有运行bb ready，不能称为ready。个人账本未变；官方用量由平台计量，不将未知官方消耗写成0元。

完整回执见 [cross015-hosted-receipt.json](cross015-hosted-receipt.json)。外部证据目录：`D:/竞赛/build-bench/测试结果/evident-cross015-hosted-20261020`，含ZIP、官方可见日志、截图、静态检查和文件哈希。原始附件下载未完成，不冒充已取得原始运行产物。

下一步：凭上述提交ID和Run获取组织方502的脱敏原因、失败请求位置及通道恢复信息。若确认平台恢复，可对同一个冻结ZIP再做一次Smoke；若诊断指出客户端具体参数问题，再定向修改和回归。无需无依据改变修复策略。


## 2026-10-20 0.1.6提示词与可见诊断、独立分支验收

按用户要求，后续改造转入 `feature/evident-official-model-adapter`（EvidenT官方模型接口适配）。主目录已切换，代码提交 `83d964b020c7129d7c17335f1b9270c24cf92192`。此前已推到cross分支的提交保留，不强制重写远端历史。

修改仅包括：从已通过的0.2.5恢复Debian/RPM实际recipe、三架构和patch_policy指导；在官网可见回执及stdout中添加请求总数、已确认成功数、失败序号及首次/续轮位置。保留整文件编辑、原修复循环与轮数，不声称提示词修复能解决HTTP502。

新增两个真实本地HTTP入口测试先复现诊断缺失再修正通过。Docker Python3.11.9离线84/84通过，无跳过。官方rc.4 check/package通过，18文件与源码一致，ZIP23969字节，SHA256 `05e3c736e95ac0eead9c306a1724e69f87ef8f9af0a5067ef23635acfebe7a0a`。

官网提交 `20261020T074701Z-de43e734`，Run `hosted-20261020T074701Z-de43e734-eb9a01dea636`。静态检查、初始构建失败复现通过；Hosted Smoke最终0/1，Agent退出1，最终构建未运行。官网实际日志：

```text
model_error: hosted_http_error (HTTP 502); model_requests=3; model_successes=2; failed_request=3; request_phase=continuation
```

这次证实前两次请求完成了客户端响应及用量校验，第3次续轮收到HTTP502。说明本次基础配置与至少两次模型调用可用，但整个Run未满足模型接入资格。不能从502确定是续轮消息兼容问题还是平台上游异常；未获得第三次请求/响应细节及完整模型轨迹。不能推断前两次具体工具动作或是否已经产生修改。未自动重试、未确认最终版本，未运行bb ready或24例评估，个人账本未变，官方用量由平台结算。

下一步应获取该Run第三次请求的脱敏诊断，并与0.2.5成功版本的消息转换对照。保留当前冻结ZIP，不靠连续重跑凑通过。完整回执见 [cross016-hosted-receipt.json](cross016-hosted-receipt.json)，外部日志与截图在 `D:/竞赛/build-bench/测试结果/evident-cross016-hosted-20261020`。

## 2026-10-20 0.1.7 脱敏诊断与一次 Hosted Smoke

代码 b2e7321，分支 feature/evident-official-model-adapter。新增请求耗时、消息结构/大小、工具名称及有界错误诊断，模型输入与修复策略不变。Linux Python3.11.9离线88/88通过，无跳过；官方rc.4 check/package通过，18文件与源码一致。

提交20261020T081110Z-d256099d最终0/1。首次请求27.331秒后HTTP502，服务端code=upstream_rejected、type=buildbench_gateway_error。13267字节请求仅2条system/user消息，尚无assistant/tool续轮；错误JSON完整读取142字节，未取得追踪头。Agent退出1，独立构建未运行。

本轮证明首请求也会被网关报告上游拒绝，不能归因于回传assistant扩展字段。但上游拒绝细因仍未公开，不能据此宣布全部客户端兼容性已排除或断言平台整体故障。0.1.6第三次502的内部原因仍未知。无自动重试、无最终版本确认、无个人模型调用，不称ready。详见[cross017-diagnosis.md](cross017-diagnosis.md)和[cross017-hosted-receipt.json](cross017-hosted-receipt.json)。
