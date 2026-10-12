# 新宿主离线部署与固定三例续跑

本阶段按2026-10-12新增授权执行：准备冒烟最多6HTTP/3元。三例36HTTP/3元、每例12HTTP/1元/80000Token/600秒和完整构建总6次不增加，24例另行确认。

## 已完成

- 继续feature/fullfile-evident-success-first。旧停止报告52983bd提交后已独审；正式Agent0.4.10的55文件与f2fd178完全相同。正式验证器、构建函数和配置未变。
- 新宿主为`tmp/wsl-host-resume-threecase-20261012T071230Z`。部署已受测的只读加载和平台镜像身份修复，再接入显式续账及旧原树证据绑定。旧停止封存index8552542f不改，旧smoke不授权新宿主。
- 新准备账本单独6HTTP/3元；旧prep6IDs及0.114992元只加入累计。Case账本保持原0记录/12次/1元，合计36次/3元。meter明确携带原树attempt一条，保持max6，剩5；重复首例原树在调用前拒绝。
- 依据原根因提示词第304/309行，条件完全绑定时可复用原树、不重复构建相同原树。旧原树源码/输入/实际Result/工具/配置/平台/全部计时与停止封存绑定。实际候选仍必须与原树验证环境摘要相同，依赖或工具链漂移不能计verified。
- 新宿主Windows162项（跳过1）、WSL157项（跳过2）全通过，27源SHA前后相同。旧fixture适配及全部RED保留。实际只读核验1360停止文件、103旧native来源文件和两个完整源码/输出库存通过，随后实际prepare安装显式carry。
- 新smoke必需绑定新commit、generation及lineage。真实read→edit→finish和全程100ms门禁通过后才创建生产case-ready。生产instruction=None，仅可信归档源码和初始日志，旧候选和宿主反馈不喂模型。
- 公共差异`docs/wsl-host-resume-threecase-20261012.patch` SHA为`de50ee7a6782ba58815221ab99ff86af1fcda976257411ba34dd92942a5e1cff`。实际git apply --check/apply退出0，29个代码与fixture文件与受测源全字节一致。
- 独立实施审查通过，无剩余重大P1/P2。其结论只授权进入实际计时/冻结准备，不能冒称真实冒烟或案例成功。

## 进行中

新宿主已在f78a944338004c3d492a6c133fb6a149aceb7fe3提交上完成实际部署、预冻结、prepare、官方check/package、freeze和冻结后clock-check。本阶段在新冒烟未通过、准备HTTP用满的明确停止条件处结束，已完成纯停止封存，不继续付费。

- 预冻结WSL内层、全程和Windows最大偏差分别约1.493、1.492和2.097毫秒。冻结后clock-check分别约1.106、1.420和1.835毫秒。完整首末样本和100毫秒阈值保持。
- 冻结SHA为`0bf0f66532c3d3e54cd63e10cc49f240e0ac117ba8fe1c81d12534de90a6ecf5`。正式55文件ZIP SHA仍为`2bf001df1ad46f7eb45f9f943935aa3409df40a27561a7f8b078a7c9783fa533`，正式Agent0.4.10未改。
- 新唯一DeepSeek冒烟已正常结束。启动器退出0仅说明进程与时钟观察正常结束；`interface_passed=false`、`typed_diagnosis_observed=false`、`disk_check=false`，不能称冒烟通过。
- 模型第二次请求提交apply_edits的内嵌诊断，把`diagnosis.candidate_plan.risks`写成数组，字段要求字符串。实际拒绝后连续请求读取，受待纠错门禁阻止。第六次请求按finish预留收尾，没有净修改；候选保持原树，目标验证not_run。
- 独立审查确认第3至5次实发请求仍暴露全部8个工具；读取工具执行时受待纠错状态拒绝。record_diagnosis当时可用，模型没有选择它。这是需要收束纠错请求工具范围的具体问题。最后finish-only由last_call触发，尚余31213Token，不是Token耗尽。
- 使用同六组原生动作、内存Provider和level2压缩完成离线复现。第3次请求工具范围期望record_diagnosis/finish，实际仍8工具，RED保留。新增实际HTTP/目标构建均0，正式源未改；合成Provider调用不能计作真实DeepSeek测试。
- 已定位到具体状态链：`agent/src/repair_workflow.py`的observe把未写入源码的非法apply_edits也置为pending_recovery；`agent/src/request_planner.py`的correction_scope遇此状态直接返回None，跳过已有诊断纠错范围。应区分参数/诊断拒绝与真正需要源码恢复的编辑失败，再针对本次链做回归。
- 冒烟6个真实HTTP全部known/settled，48787个实际Token，保守估算0.110258元，未知预留0。内层390、WSL全程2717、Windows2182个原始时钟样本全部复算，最大偏差分别约1.034、1.412和1.485毫秒。此结论仅适用于实际完整观察，不称永久修复。
- 实际失败独审退出0，确认冒烟FAIL、所有实际计时PASS，原生ID/wire/Token/usage绑定和累计一致。审查为`tmp/resume-freeze-caps-independent-review-f78a944/failed-smoke-review-v2.json`。独审脚本首次误用Agent fingerprint算法计算候选摘要的RED保留；修正为CandidateStore实际算法后核验通过，生产源码未改。
- 纯停止导出实际退出0，耗时137.709秒，没有模型HTTP或目标构建。目的地`测试结果/wsl-host-resume-threecase-20261012T071230Z`，690个索引条目/共692文件，索引SHA为`0579e9eb49c072af9092af1078d20c0869143d99209f6ff0916867c34e75c046`。实验140文件、原生382文件和6份闭合补充目录全部保存。
- 导出后实际字节复核退出0，8对来源/副本的完整库存、字节/SHA和索引封条均相同。原准备6IDs、三例0账本、唯一继承原树和清理状态保持，未知usage/未结算均0。补充预检的超时和误用内部map自项的RED保留；已冻结manifest核验snapshot全部68文件一致，没有改原封存。

## 未完成

新准备6HTTP额度已用满，不能再冒烟或借用Case预算。三例仍各0HTTP/0元；本世代新增完整构建0次，旧原树1次显式占用总6次上限，剩5次。累计84HTTP/10完整构建/保守1.586818元，旧失败和旧原生ID全部保持。

新smoke未通过，生产case-ready/B和三例候选均未启动。官方ready此前未通过，本阶段未运行；不能称就绪或扩大24例。

## 下一步

先保留这次实际失败并查诊断纠错约束为何未有效收束后续请求。后续正式Agent若有修改，须离线回归、新冻结和新同B冒烟；本次已耗尽的准备额度不自动恢复。三例原预算不变，须新的真实冒烟通过后才继续，24例另行确认。
