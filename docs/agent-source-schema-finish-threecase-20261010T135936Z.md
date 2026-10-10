# Agent 0.4.9 固定三例准备与冒烟停止报告

本轮在同 B 真实 DeepSeek 冒烟门槛处停止。首次源码读取、合法诊断和独立 finish 已实际发生，但未执行编辑，`disk_check=false`、`interface_passed=false`。准备6 HTTP上限已用满，不能借用三例额度追加冒烟。三个固定 Case 的原树、模型和候选构建均未启动，不能据此启动24例或声明自动修复成功。

## 代码与验证

仍在 `feature/fullfile-evident-success-first`。正式功能提交为 `b67239f4b237857617c74db15a7b8697a4f3555e`；提交清单同步后的最终受测代码为 `252b9a78074cceb0db9664e16568600b4466ddc7`，Python版本和`agent.yaml`均为0.4.9。演示 Agent 不代表正式 Agent。

首次读取提示只使用已观察合法路径；schema拒绝增加准确字段和本地合同纠错，未登记gap不生成观察；Token/CNY规划用当前正常请求和真实finish子集，在副本上尝试三层联合压缩，再决定是否提前收尾。过期诊断、未解决纠错和目标未验证限制保留。正式Agent没有shell或构建工具；原Case、测试、知识库和固定24例/200例未改。

新增29项正式回归完成RED/GREEN。初次全量的3失败/1错误均保留并修正。最终停编后的新四套全量均退出0：Windows Python3.11.7正式318/跳过4、宿主58/跳过1；Docker Linux Python3.11.9正式318/跳过1、宿主58/无跳过。真实测试HEAD为b67239f，Git快照、工作树和52个受测文件已与最终252b9a7逐字节绑定。统一POSIX摘要为 `5875951fd6dbc6956da654f6f7a8a33c073c09cea5e10f5517f8e21002fa4fe4`。

实际官方`bb check`、`bb package`均退出0。52文件ZIP为172148字节，逐字节匹配且凭据扫描通过，SHA256为 `81b2a9e0170b64ef818ada67f429e7dd6a1ef9303ac9efca872c6d0b1261f921`。此前一次输出到未挂载目录的打包失败、旧快照和标记完整保留；修正使用官方可写dist，再按提交隔离复制核验。官方`bb ready`此前未通过，本轮未执行，不能称正式包已就绪。

## 真实冒烟轨迹

固定使用DeepSeek `deepseek-flash`、Responses/native、`reasoning.effort=none`、RAG=true，正式冻结controller/Provider/SourceTools/schema。只在合成接口冒烟使用明确before→after任务，未给真实Case替换生产instruction。

| HTTP | 实际行为 | 结果 |
|---:|---|---|
| 1 | 读取`input/probe.txt`和日志1行 | 源码全文`before\n`及当前SHA实际可见 |
| 2 | 提交带候选计划的诊断 | `candidate_plan.risks`类型不符，严格拒绝并反馈字段 |
| 3 | 再读同一源码和日志 | 已有证据，缓存回执，没有新事实 |
| 4 | 纠正诊断并提交候选计划 | 合法接受，进入candidate，预期`apply_edits`或`finish` |
| 5 | 带未登记gap ID再读源码和日志 | 两次`active_gap_required`拒绝，从未调用编辑 |
| 6 | 独立finish | 诚实报告无已应用修改，候选净修改为空 |

第5次请求确实包含全部8个工具，包括`apply_edits`；候选计划、源码全文/哈希/范围0–7、日志行1均完整可见，`rehydration_reads=0`。SYS和工作流明确要求已有候选且无open gap时编辑或finish，待办schema纠错已于第4次清除。模型收尾声称“apply_edits从未暴露”与实际wire矛盾，不能作为控制器阻断编辑的证据。

第5次正常请求与压缩后的真实finish联合预留45733，剩余45781，Token/CNY均满足。第6次仅finish原因是`last_call`，不是Token容量不足。本轮不能用该轨迹证明真实Case的Token提前收尾效果；相关边界仅有离线回归证据。

6个实际正文SHA与wire记录一致；9个工具调用ID均有配对回执。一次非法参数拒绝、两次读取前置条件拒绝；无传输错误、截断响应或重复调用ID。6个原生HTTP账本记录均已知结算，未知usage为0，原始ID和预留历史不改。

## 时钟、固定样本与费用

一次30秒有限准备观察通过。WSL全过程最大单次阶跃83.752毫秒，Windows2.123毫秒，均低于100毫秒。冒烟全过程WSL最大0.00263毫秒、Windows1.900毫秒，均通过。此次没有真实目标容器构建，因此没有本轮Docker完整构建时钟验证；有限窗口结果不代表永久根治。

模型请求前固定以下三例，选例只用可信归档首次终止故障。全部保留在固定分母3，未择优替换或重跑。

| 固定顺序 | Case与方向 | 初始故障 | 本轮结果 |
|---:|---|---|---|
| 1 | cysignals，focal arm64→amd64 | help2man读取`--help`失败 | 因冒烟门槛失败未运行 |
| 2 | libbpp-raa，jammy arm64→amd64 | dpkg-gensymbols缺符号 | 因冒烟门槛失败未运行 |
| 3 | r-cran-digest，mantic amd64→arm64 | C++找不到`xmmintrin.h` | 因冒烟门槛失败未运行 |

可信归档SHA、各输入/初始日志/源树SHA、原生预算、镜像和宿主/正式工具哈希在冻结记录中保留。归档SHA为 `94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d`。

本轮封顶为准备6 HTTP/3元；三例合计36 HTTP/3元，每例12 HTTP/80000 Token/600秒，三个真实原生Ledger各1元、余额不转移；完整构建合计6次（原树3、候选最多3）、串行、每例至多各一次。实耗为准备6 HTTP、46743输入+2514输出=49257已知Token、保守0.113598元、16.016秒；三例HTTP=0、完整构建=0。

旧累计66 HTTP/9完整构建/保守1.247970元保持。加入本轮后累计为 **72 HTTP/9完整构建/保守1.361568元**。费用按冻结的2/8元每百万Token保守计，不是实际发票。所有旧失败、本轮失败、初次离线失败、两代通过证明与打包失败均保留；无账本重置、退款、增加请求或候选构建。

## 结论与后续

`real_threecase_status=not_run_smoke_gate_failed`，`real_candidate_verified=false`，`local_case_tests_can_start=false`。实际关卡阻止了未通过接口门槛的真实Case运行。

后续应先离线重放本次“字段类型纠错后仍重复读取”和“有效候选到编辑”轨迹，再评估更明确的纠错/收敛反馈。不能自动执行候选，不能放宽非法参数、注册虚构gap、删除测试、伪造finish或构建成功。新版本必须重新冻结和同B冒烟；此次准备阶段已结束，不能恢复其调用数或借三例剩余额度。本轮未push、未合并main、未官方上传。

完整证据已封存到仓库外 `测试结果/source-schema-finish-threecase-20261010T135936Z`，包括原始实验、原生材料、所有相关RED/GREEN/全量日志、最终审计和精确SHA索引。独立交付核验通过：547个文件/符号链接与索引完全一致，原实验、原生材料和六个补充目录的字节映射未变，2057个旧历史文件SHA未变，52个正式文件仍与受测快照一致。索引SHA256为 `a053359cc21de15b5731238c93cbcf4991aa3d844bc7714f22729d644143d914`。6次请求已结算，无未知usage或残留账本锁，目标构建记录为空。

导出器首次把正常的`requirements.lock`误判为运行锁，失败记录保留。修正只检查13个实际账本/运行预算锁位置，依赖锁文件原样保留；18项纯离线回归通过，再次实际导出成功。未因此追加模型请求或目标构建。独立核验记录保存在仓库外 `tmp/source-schema-finish-final-check-20261010T145000Z/verification.json`。受测正式代码保持252b9a7，报告提交单独记录。
