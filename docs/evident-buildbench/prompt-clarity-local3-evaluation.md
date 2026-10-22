# 提示词澄清版初始 5 例最终阶段报告

生成时间：2026-10-22T11:38:27.316135+00:00。冻结 398 的初始 5 例执行阶段已关闭；7 次 Agent、6 次独立构建均已终态，无 R3。关闭指本阶段停止执行，seq/gnome 的待审和未知仍保留，不表示 5 例全部合格。

固定总分母 24；19 例未启动，完整 24 例扩大仍暂停。core 最小补丁格式合法性检查与脱敏交付诊断将进入独立新版本；本轮坏候选、失败成绩、旧样本和原始日志全部保留。

本阶段 4/5 Case 有合法源包交付（逐轮 6/7）；6 次独立构建中 4 次通过、2 次失败。cys/eeg 共 2 例已登记限定目标与检查范围内的本地有效修复；未修改通过 0。eeg R1 是唯一 unchanged 候选，其构建失败。上述结果不是完整 24 例修复率或官网最终评分。

冻结 Agent/宿主 398ca0415e8d87a767a6a4a690ad66582285fc5e；配置 SHA256 8f8b2fc06b28d0aa383cfff2a9e1b3950ec9f5467c0da4810ee6bd2b82a65a3a；Agent ZIP SHA256 1c5a2e72d9c1326fab5cb57d5ddba196ff512c593c0e12981abf1b66adb1c815。原提示词 9e2839c15292fae950a61be788944142632daa33、局部编辑 472d50e627bbad0d41fb5ef29adab138776720c9 对照各自保留。

自身 Smoke：submission 20261022T085252Z-6899bd2b，runtime hosted-20261022T085252Z-6899bd2b-a082983687fc，模型访问、Agent 执行、独立最终验收三阶段 passed。只证明该包 Smoke 资格，不代替各 Case 修复效果。正式最终参赛版本未确认。

个人模型 DeepSeek Responses / deepseek-flash，reasoning none、stream false，temperature/top_p 省略；16000 输出、30 工具回合、1200 秒 Agent、180 秒请求及现有预算/重试守卫不变。本阶段在已核验谷值窗口执行，输入1 / 缓存输入0.02 / 输出4元每百万 token。当前与旧实验的模型别名相同，不能证明底层服务版本相同。

## 逐 24 例旧 / 新对照

旧列取封存 rounds.json，列旧官网末次已知状态与逐轮构建秒；旧尾三例本地补充失败另列，不替代官网回执。新版为本地 practical-v29，资源、反馈和计时边界不等价。所有累计是逐轮相加，不是并发墙钟；未知/未启动不填0。发行版和方向用于区分两例 python-reportlab。

|Case / 发行版 / 方向|旧轮 / 末次已知状态|旧Agent累计秒 / 元|旧官网构建秒逐轮|旧R3本地补充|新轮 / 终态|新Agent累计秒 / 元|新本地构建秒逐轮|
|---|---|---|---|---|---|---|---|
|cysignals / focal / arm64→amd64|2 / success|91.051375 / 0.20185228|2394/2924|无|2 / succeeded|58.542025 / 0.20874360|620.380064/663.594382|
|libbpp-raa / jammy / arm64→amd64|3 / queued|131.394252 / 0.40098248|未知/1229/未知|build_failed / 55.715s（官网未替代）|0 / not_started|未启动 / 未发生|未启动|
|libbpp-popgen / jammy / arm64→amd64|2 / delivery_failed|184.134458 / 0.69111228|2018/未知|无|0 / not_started|未启动 / 未发生|未启动|
|libbpp-seq / jammy / arm64→amd64|1 / delivery_failed|118.031770 / 0.35148068|未知|无|1 / quality_pending|50.307806 / 0.19473760|600.261080|
|libgnomecanvasmm2-6 / focal / arm64→amd64|1 / success|30.900328 / 0.04282704|3780.0|无|1 / quality_pending|14.564626 / 0.02145392|796.702242|
|pyfftw / focal / arm64→amd64|1 / timeout|54.897632 / 0.08499444|14400|无|0 / not_started|未启动 / 未发生|未启动|
|python-pysam / focal / arm64→amd64|1 / success|25.502302 / 0.03606248|13139.0|无|0 / not_started|未启动 / 未发生|未启动|
|libbpp-core / jammy / arm64→amd64|1 / delivery_failed|127.209810 / 0.35901212|未知|无|1 / delivery_failed|33.218808 / 0.11793844|未构建|
|pyml / jammy / arm64→amd64|2 / delivery_failed|183.233427 / 0.54725488|1115/未知|无|0 / not_started|未启动 / 未发生|未启动|
|python-reportlab / jammy / arm64→amd64|2 / success|80.507137 / 0.21379424|1596/1977|无|0 / not_started|未启动 / 未发生|未启动|
|python-reportlab / mantic / amd64→arm64|1 / success|49.845362 / 0.14957344|252.92431|无|0 / not_started|未启动 / 未发生|未启动|
|eegdev / noble / arm64→amd64|2 / success|57.937496 / 0.09522440|2028.0/3299|无|2 / succeeded|137.887138 / 1.85900056|502.826817/556.269367|
|golang-github-evanw-esbuild / kinetic / arm64→amd64|1 / environment_error|38.873157 / 0.07097096|1181|无|0 / not_started|未启动 / 未发生|未启动|
|golang-v2ray-core / jammy / amd64→arm64|2 / success|119.041408 / 0.38609504|400/450.949971|无|0 / not_started|未启动 / 未发生|未启动|
|rust-blake3 / jammy / amd64→arm64|1 / success|39.928906 / 0.04463128|197.182588|无|0 / not_started|未启动 / 未发生|未启动|
|node-re2 / jammy / amd64→arm64|1 / success|8.181887 / 0.00942644|242.182279|无|0 / not_started|未启动 / 未发生|未启动|
|lib2geom / mantic / amd64→arm64|3 / queued|297.993140 / 1.40604420|614/556/未知|build_failed / 1375.007s（官网未替代）|0 / not_started|未启动 / 未发生|未启动|
|r-cran-digest / mantic / amd64→arm64|1 / success|21.042904 / 0.03290660|225.022491|无|0 / not_started|未启动 / 未发生|未启动|
|ocaml-sedlex / noble / amd64→arm64|1 / environment_error|28.244227 / 0.04446616|217.062824|无|0 / not_started|未启动 / 未发生|未启动|
|python-jellyfish / noble / amd64→arm64|1 / success|12.623032 / 0.01387484|273.115813|无|0 / not_started|未启动 / 未发生|未启动|
|lua-struct / oracular / amd64→arm64|2 / delivery_failed|147.018605 / 0.37339756|182.276664/未知|无|0 / not_started|未启动 / 未发生|未启动|
|libunwind / plucky / amd64→arm64|2 / delivery_failed|220.935271 / 1.17916548|342.773574/未知|无|0 / not_started|未启动 / 未发生|未启动|
|kdsoap / questing / amd64→arm64|1 / success|57.680007 / 0.29784800|570.867787|无|0 / not_started|未启动 / 未发生|未启动|
|xsimd / resolute / amd64→arm64|3 / queued|419.036754 / 3.08312096|1580.989504/1540/未知|build_failed / 3836.819s（官网未替代）|0 / not_started|未启动 / 未发生|未启动|

旧版官网已确认12/24通过（其中2例未修改通过）；本地补充与官网待返回分开保留，不称完整官网24例三轮成绩。

## 本轮 7 次 Agent 与 6 次构建明细

按 durable claim UTC 排序。claim/terminal 是调度与回执观测时刻，不冒充精确进程起止；Agent 秒为实测 agent_seconds，构建秒为独立反馈 independent_final_acceptance_seconds。源记录完整精度保存在 JSON。

|Case / 轮|claim UTC|terminal 回执 UTC|Agent 秒|费用元 / HTTP|交付|构建 / 秒|Runner / 独立质量|
|---|---|---|---|---|---|---|---|
|libbpp-seq R1|2026-10-22T10:00:17.436050+00:00|2026-10-22T10:01:10.561994+00:00|50.307806|0.19473760 / 20|verified|success / 600.261080|quality_pending / 通用 review_required|
|libbpp-core R1|2026-10-22T10:04:46.802804+00:00|2026-10-22T10:05:22.762557+00:00|33.218808|0.11793844 / 16|failed|未构建|delivery_failed / 未验收|
|libgnomecanvasmm2-6 R1|2026-10-22T10:07:51.458024+00:00|2026-10-22T10:08:08.788464+00:00|14.564626|0.02145392 / 7|verified|success / 796.702242|quality_pending / review_required|
|cysignals R1|2026-10-22T10:11:11.201205+00:00|2026-10-22T10:11:36.163936+00:00|22.048397|0.02856852 / 12|verified|build_failed / 620.380064|delivered / 通用 clean|
|eegdev R1|2026-10-22T10:13:11.778240+00:00|2026-10-22T10:14:25.720502+00:00|70.930612|0.81253120 / 30|verified|build_failed / 502.826817|delivered / 通用 clean|
|cysignals R2|2026-10-22T10:44:35.257167+00:00|2026-10-22T10:45:14.487743+00:00|36.493628|0.18017508 / 16|verified|success / 663.594382|succeeded / clean|
|eegdev R2|2026-10-22T10:50:56.279578+00:00|2026-10-22T10:52:06.539479+00:00|66.956525|1.04646936 / 13|verified|success / 556.269367|succeeded / clean|

7 次 Agent 均正常 finish、进程 exit0；114 次真实 HTTP 全部收到响应，传输错误0、在途0。Agent 累计 294.520404 秒；独立构建累计 3740.033952 秒；并行任务的累计值不等于阶段墙钟。

## 5 例质量与停止边界

- cys R2：2026-10-22T11:21:37.795131+00:00 已登记 scoped clean。仅改 help2man 打包 wrapper；R2 改为显式 python3，实际安装态 CSI help 通过；R1 help2man 的完整失败记录保留，不从概括报错推断其全部内部原因。实际 CSI 正文、库源码、测试及安装/文档规则未改。双变体原打包四文件 doctest 与 example 均执行；扩展/开发/tool/man/HTML/PDF/examples 实物有证据，锁内 Python3.8 隔离安装态真实 CSI --help、五扩展 import、同四文件 doctest 均通过。31 evidence 加完整复现日志共32引用已逐项核验哈希/字节/路径；这是回执一致性检查，不是功能测试数量。原初筛 failed 与误报文档引用证据保留，后续锁内共享 JS/PDF/安装态补证才支持 scoped clean。full autopkgtest/tests.pyx、安装 example 另行编译、GDB、长期压力、完整 dpkg 配置及全面历史 ABI 仍未知。
- eeg R2：2026-10-22T11:07:21.973924+00:00 已登记 scoped clean。只删除 debian/rules 的 hardening override，R1 gcc 非法选项错误消失；真实原5项 make check 与 saw 示例通过。22项实物/日志检查全真：SONAME、原13导出、开发头/链接/pkg-config、3插件、8示例、16手册、udev和t64安装元数据有绑定实包证据。真实 EEG 硬件、设备权限、长期运行、完整历史二进制 ABI 仍未知。
- seq R1：实际构建 success、CTest7/7；只同步 symbols.amd64 删3/增10，3350当前ELF导出与候选一致。原失败日志重建的目标导出集合也与当前ELF一致；C++源码/头文件未改，原有bpp公共符号仍满足，两种原始头消费端样例通过。消费端使用不同宿主工具链，历史同版本旧二进制/完整ABI兼容未知，不是已发现ABI缺陷。Runner保持 quality_pending，本阶段不计入2例 scoped valid。
- gnome R1：构建 success，但实包缺32张HTML引用图、31个usemap无映射，是已观察文档缺陷，维持 review_required / quality_pending。原始与当前日志都在候选修改的清理命令前已缺dot并图生成失败；候选未关闭图开关，仅容忍尾部清理失败，使带旧缺陷的文档进入包。共同缺依赖不能证明合格，不能把早先缺图归因为尾部清理改动。无同环境成功原包/反事实重建，不声称完全环境等价，不自动续轮。
- core R1：正常模型finish后 delivery_failed；hunk声明new12、实际new13，原补丁合法，候选与导出副本一致。dpkg-source完整日志与隔离解析证明malformed/corrupt，HTTP错误0；候选格式缺陷与宿主只包装ValueError的诊断可见性限制分别记录。没有有效DSC、没有独立Case构建、没有原包fallback冒充交付。当前失败样本和分数保留，最小检查及脱敏摘要另做独立版本。

cys/eeg 为旧版已有成功本地有效修复及官网R2通过证据的两个适用范围对照，本轮均依据真实R1失败进入R2并获scoped clean。它们是选定回归对照，不是全24随机样本。新旧局部编辑能力、提示词/宿主证据适配、反馈源、资源与底层服务版本不能完全控制，不作提示词单因素改进率归因。2例 scoped valid 取自注册receipt与local-rounds，case-ledger仍为null的 local_confirmed_effective_repair 未被改写；gnome通用 valid_repair=true 不覆盖独立 review_required。

## 费用、免费验收与最终源包

新增个人费用 2.40187412 元 / 114 HTTP，新增未知预留0；共享账本5021 records，settled 76.91975856 元、历史unknown/held 38.901192 元、available 84.17904944 元，上限200元。原4907记录逐项保持不变，新增114条均settled，历史未知预留不释放。

免费回归：Agent实际149项通过（12.761秒）；宿主修正WSL路径harness后实际139项、137通过/2skip（51.995秒）。首次139项中15个harness路径error、2skip（24.726秒）原日志保留，不能说首次全绿；另59项目标检查通过（2.114秒），与全套重叠，不相加。LongCat本阶段无新真实调用或策略改动。

合法最终源包 final-source-bundle/prompt-clarity-398-initial5-final-legal4.zip 已生成，1610746字节；SHA256 bc14cf1c9b2b21bc58ef8a32941eca8d1e2c7af551abf1847ce5b056d77c90c7。选中 cys R2/eeg R2/seq R1/gnome R1，共4个合法源交付，core排除，无original fallback。可提交源包集合不等于4例质量合格。

最新官网观察由root于2026-10-22 11:30UTC通过Chrome新tab只读取得：旧 DV-20261022T045459Z-39767fdc 仍排队第2，raa/lib2geom/xsimd均等待、尝试0；正文保存 old-official-observation-final-initial5.txt。此前旧tab reload60秒超时证据保留，新tab读取成功后状态已可核。平台one-active规则仍阻挡新版最终候选的开发验证提交；没有新上传/任务，也未抢占或终止旧任务。本报告生成器没有操作官网。

R2原生归档 cys317940695字节、eeg172503533字节，共490444228字节；逐成员哈希/gzip及前后清单一致的归档证据保留，完整外部dispatch/API质量引用索引为archives/first5-round2/complete-index.json，最终封存清单为sealed-index.json；后者SHA256 d7b55bf59bf071b2b3ee4ed6a8955beb9fa939adc88db468ee67e4afd43e50c7。R2两份原生归档加外部证据tar共490642948字节，全部74个归档输出共504382461字节。

## 证据与保留

完整7轮数值、逐24旧新对照、质量边界、注册回执与输入SHA256见 initial5-final-conclusions.json；生成回执另列两份输出哈希。原始日志、失败初筛、修正harness、旧样本、Smoke身份和stage2 hold全部保留。

最终报告在只读生成草案上完成审阅；草案及其原始回执继续保留。阶段关闭另更新外部HANDOFF和观察台账，只向原评估分支提交脱敏报告。没有重跑已有模型或构建，也没有改写旧实验、共享费用、源码候选或Runner。
