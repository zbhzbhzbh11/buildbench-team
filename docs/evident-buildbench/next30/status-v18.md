# EvidenT 官网续验 v18

|本轮问题|结论|
|---|---|
|哪些状态变化|原libunwind官网任务从排队变成1/1通过，尝试1次；固定24例源码官网新确认从0增至1。已追加反馈稿和缺料附件。|
|libunwind结果|DV-20261016T145519Z-5ceb3e61，Bundle intake、规范修复、目标架构构建、产物验证四阶段通过。没有重提或取消任务。|
|029自身Smoke资格|仍未取得；当前已上传记录最新仍028失败。没有新恢复说明或新增请求诊断支持新调用，因此未上传029或创建Smoke，不重试旧Run。025确切ZIP成功保留。|
|精确材料缺口|仍缺21份buildconfig及kdsoap/xsimd两份manifest；依赖DEB缺0。环境放行仍9/30，不能由一例网站通过扩大到其他Case。|
|新定位代码问题|本轮未发现新的可复现Agent/验证链缺陷，没有改代码或消耗模型重复尝试。029同源93项既有证据复用，不重复回归；core/popgen历史ABI与ayatana显式Mono ON继续待审。|
|需外部信息|组织者提供精确公开开发材料路径；提供028请求序号、脱敏502原因及通道可用性说明。反馈稿已准备，未发送。|
|费用及提交|同一本账2185条，已结算38.60007468元、预留0、余额61.39992532元，上限100元。无新模型调用、构建或依赖下载；文档变更普通提交push并核远端。|

实际执行版本仍为a6c37e7a522c4661c04d0e8599e2906dfaf75385的EvidenT0.2.9，ZIP SHA9c21b9f5e5c86337b1beb78f57db3b1fe15786b883c982dbdfb15fb573b54213；本轮重新核对18文件和已提交源码一致，不重打包，不继承025资格。bb ready未运行，不能称ready。正式比赛Agent与演示Agent未改。6个有效本地候选来自混合历史冻结，不算029统一修复率。

libunwind上传链：ZIP SHA9656b569c60004196b42bfb33cb4cabb9d2815e094dd0a4d1ea3341fa3048a9c；DSC c20572096ee62010e1819b1ef8e104cc1ce3693231c4ef7db4c2e9a1241dcee5及3附件重新核对一致，复用931文件干净解包证据，原TaskID/文件名吻合。官网未公开服务器输入SHA或产物SHA，不能声称独立重算服务器包或二进制字节相等。该确认归于历史021修复候选。

官网诊断：运行镜像593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641与本地实际镜像一致；依赖预检283/283且缺失、校验、架构、冲突均0，backend为deb-obs-build、target aarch64。官方39项为35PASS、2SKIP、2XFAIL、0FAIL/XPASS/ERROR；本地旧摘要32PASS、5SKIP、2XPASS不同。SVE用例在官网预期失败，不能据此推定具体仿真或CPU配置。

可见事件从2026-10-17T00:47:03.113986Z到00:52:34.332925Z，间隔331.218939秒；Case显示337秒、任务338秒，二者不是此前排队时间。官方四小时含环境准备的政策已确认，但事件区间不包含未展示的bundle/canonical步骤，不能证明完整计时边界等价。本地历史执行1461.457768秒、receipt总1464.272768秒；原manifest3600秒、派生effective14400秒及宿主外层阶段并存，保留差异，不以耗时对比声称性能相同。官方日志Memory limit175577442KB只是可见值，不是已核实cgroup配额；本地2CPU/8g/pids2048/networknone和官网资源/仿真仍有未知差异。

本轮公开资料核查：官网三入口、动态model-access与下载脚本、environment.json字节与旧快照一致；已核查版本化目录链接集合不变。官方BuildBench/Baseline HEAD与已检查本地公开只读仓库一致；Release HTML仍是rc1/2/3，Baseline无Release。GitHub元数据API403，已保留限制并用git与HTML补查；未重下digest单例或10例大包。rc4已取得的实物和验证仍有效，不因旧公共链接陈旧而撤销。

digest措辞澄清：2a868804…7778期望文件仍未取得。已知Order/Preinstall/t64/发行宏差异，只来自旧Mantic cbd6a5ef…b9b与现有Noble模板53a5a822…f1b7的比较；不能把Noble视为期望文件，也不能判断未知期望配置只是格式变化。旧记录保留，新澄清追加。

502调查：当前028原Run仍显示hosted_http_error (HTTP502)、退出1、最终未运行。失败在首次请求还是工具续轮、准确网络发生时间、成功/总请求数、usage结算均未知。提交ID时间不等于HTTP发生时间。029保留assistant字段的修复与该502无已证实因果关系；源码DV成功也不证明模型通道恢复。

可发送反馈与附件：[缺料反馈稿](feedback-v18-feedback-materials.zh.md)、[502反馈稿](feedback-v18-feedback-model502.zh.md)、[21配置CSV](feedback-v18-missing-buildconfigs.csv)、[2manifest CSV](feedback-v18-missing-manifests.csv)、[公开来源](feedback-v18-checked-public-sources.csv)、[Smoke对照](feedback-v18-smoke-history.csv)、[脱敏日志](feedback-v18-model502-sanitized.log)。外部结果目录另有可一次附送的organizer-feedback-v18-corrected.zip。Git提交SHA列与内容SHA256分列，原始草稿包保留。

续接触发：精确材料取得并匹配SHA后，按原Runner原树故障验收，逐例放行后进入修复；组织者恢复说明或新增诊断支持模型可用后，对已冻结029做一次独立Smoke。现有有界质量失败没有新证据时不再付费重复。当前不是全部对齐、不是30例完整运行、不是24例官网全部验证。无邮件发送，无最终参赛确认。单执行者作者自审。
