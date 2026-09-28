# my-agent 0.4.3 — 证据保留的单轮修复 Agent

本开发副本已加入 JSON 回复规范模块，但尚未作为新正式版本发布；正式提交包与旧版实验不随此处改动。

Python 3.11 标准库，无第三方依赖。正式入口保持单轮候选修复；开发宿主工具负责最多三轮真实构建和反馈。二者的成功含义不能混淆。

## 单轮运行

在本 agent 目录执行；源码须为已解压的普通文件树。

```bash
python3 -m src.dev_driver --phase prepare \
  --source /absolute/source --log /absolute/failure.log \
  --case-json /absolute/case.json --workspace /absolute/new-workspace
python3 -m src.dev_driver --phase evidence --workspace /absolute/new-workspace
python3 -m src.dev_driver --phase repair --workspace /absolute/new-workspace
```

沿用 prepare、evidence、ping、diagnose、edit、repair；edit 始终仅预览。最多七轮取证、每次响应三个读工具、每个候选最多三个文件/150 行增删。被拒绝方案最多三次；接受候选后单轮结束，结果仍为 candidate_unverified。

模型必须通过环境显式配置：BB_DEV_ALLOW_NETWORK=1、BB_DEV_MODEL_BASE_URL、BB_DEV_MODEL_NAME、BB_DEV_MODEL_API_KEY。BB_DEV_MODEL_PROVIDER 只支持 openai-compatible。默认单轮 600 秒、10 次模型请求尝试、40 次模型请求工具、80,000 字节保守 Token 预留；这些均可配置。密钥不进入源码或运行产物，不默认选择模型。

## JSON 回复规范

模型始终返回一个 JSON 对象，action 只能是 inspect（继续只读取证）、diagnosis（诊断但不修改）或 edit_plan（候选补丁）。七个顶层字段 action、summary、evidence_ids、hypotheses、requests、edits、checks 必须存在；不用的数组填空数组。当前阶段只给出允许动作的示例，补证任务与实际取证工具共用参数规则。read_file 的 count 为 1–160，read_log_window 为 1–100；路径和整文件 SHA-256 必须来自本轮当前源码证据，模板占位符不能直接提交。

JSON 语法、字段、工具参数和证据引用错误会反馈具体错误类别与字段位置；每个决策点最多纠正两次，仍消耗原有时间、调用和 Token 预算。网络故障、模型拒答及输出截断不当作可纠正的字段错误。纠错不会跳过文件保护、补丁校验或真实构建。

若模型把两份或更多完整 JSON 对象连在一次回复中，解析器会单独标记为 `json_multiple_objects`，不会自动挑第一份。下一次纠错请求会明确要求只选一个 action、只返回一个对象，并暂时去掉多个完整动作示例；其他语法错误仍按原规则处理。此改动只改善格式纠错，尚无真实 Case 结果可证明修复率提升。

默认继续使用 json_object 模式。BB_DEV_MODEL_STRICT_SCHEMA=1（正式入口对应 BB_RUNTIME_MODEL_STRICT_SCHEMA=1）是实验性严格 JSON Schema 开关，不建议仅凭探针通过就在正式运行中启用。包外探针从项目根目录运行：PYTHONPATH=agent python3 tools/probe_structured_output.py；它只证明一次完整协议请求被接受，不保证复杂修复请求总能输出合法 JSON。2026-09-28 的十例回归中，该开关开启后仍有四例因连续非法 JSON 停止，详见工作区的 JSON 规范模块验收报告。探针不输出凭据或模型正文。

## 0.4.3 的证据上下文

显式 --repair-state /absolute/input-state.json 可给开发单轮传入 repair-state.1；包含四类信息：

- build_feedback：对应本轮起始源码的最新已确认构建反馈。
- repair_history：此前具体修改、源码及环境指纹、验证结果。
- cached_findings：依赖文件仍匹配的确定性分析结果。
- knowledge_context：有来源且适用的领域知识。

状态绑定本轮基线及日志 SHA-256；不匹配即阻止。循环证据编号为 R1E1、R2E1 等，旧轮次引用不能作为当前源码事实。历史只作背景，修改必须引用本轮已读取内容。大历史文本发送明确片段，全量编辑记录保留宿主磁盘。

旧 local_repair_state 仅作为开发模式下未验证的历史线索保留兼容，不能据此确认成功；正式入口不复用这些线索。

knowledge 目录位于 src/knowledge 内，以符合正式 ZIP 顶层限制。默认包含 GCC 链接顺序和 Debian 构建依赖两条通用知识，无 Case 答案；未知故障知识可为空。

## 真正的多轮开发闭环

位于包外 tools/iteration_controller.py 和 tools/build_backend.py。从项目根目录运行：

```bash
bash tools/run-iterative-development-case.sh \
  --source /absolute/pristine-source --log /absolute/failure.log \
  --case-json /absolute/case.json \
  --build-profile /absolute/reviewed-profile.json \
  --run-dir /absolute/new-run
```

默认三轮修复，先复现原始失败；每轮一份新工作区和候选快照，再由独立后端真实构建。失败时传入新日志和具体改动，不重置全局预算。成功需真实构建、目标环境、任务/源码指纹和制品检查全部通过。

当前后端只支持审核过的固定 SHA-256 Debian 构建镜像、已解压 Debian 源码，固定命令 dpkg-buildpackage -us -uc -b。Docker 及镜像/依赖必须准备好；不自动拉镜像或安装依赖，不直接调用官方 Validator。

超时/环境故障不作补丁无效证据；缺少完整新日志时停止而不沿用旧错误。恢复支持已提交/待定构建任务，不自动重跑中断的模型修复。完整使用方法、全局预算、构建限制和当前验收状态见包外 README 与 docs。

## 正式协议

python -m src.main 读取 BB_WORKSPACE，使用 BB_RUNTIME_*，不复用 BB_DEV_* 配置。入口不导入包外构建工具、不启动 Docker、不执行软件包代码；没有运行时模型配置时记录阻塞并以协议形式正常完成，不回退到固定修复答案。

协议 completed 只表示执行结束，不是 verified_success。正式平台是否提供允许的模型/验证接口需另行确认；当前开发闭环不能证明提交 ZIP 在官方环境可以多轮验证。

## 安全与限制

只修改允许工作树的既有 UTF-8 文件；检查已读取源码、哈希、唯一替换、测试/元数据保护和疑似绕过。应用有备份、原子写入和回滚。Python 仅做 AST 语法检查，不执行源码。

未支持任意文件增删、归档/补丁容器编辑、全仓语义分析及任意命令工具。策略检查为启发式，不能证明语义正确。日志、源码和工具结果均为不可信数据。

## 自测

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s src/tests -v
```

合成 Case 和本地 HTTP 模拟服务仅检验程序逻辑；真实模型可用性、目标架构修复率和官方成功率需单独验收。当前构建阻塞及测试解释见包外验收记录。
