# Core＋r-cran-digest 两例三轮试验：启动门禁报告

**官网已确认成功0/2；本轮已取得官网终态0例，未送验2例、待返回0例。两例均未进入R1，不是官网失败或最终成绩。**

## 已完成

采用agent.md提交149339b，文件SHA c1897d700cd5a2747b4df110f550e2b0c496ab9f1a484d3366ac22cdac90e8cd。实际受测包已按字节锁定：源码42b3326893e0652e641293b78d571880548af097，0.1.12 ZIP bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769，33665字节。122项源码对Git42b、18个生产ZIP成员对清单和Git blob全部一致。当前主checkout9cc4339中的Agent生产文件仍对应旧0.1.9，不能拿它冒充本包；未切换分支。

自身Smoke提交20261023T020409Z-1847613e，任务hosted-20261023T020409Z-1847613e-a35352639a6b，原始passed；模型接入、Agent执行、独立最终验证三项passed。12份原始证据SHA和大小全部核验，可复用精确bc95包资格，无需重Smoke。服务端只展示ZIP摘要前缀，未独立下载服务端ZIP；未确认最终参赛版本，未执行bb ready，不称ready。

北京时间2026-10-24 23:18重新核对独立VM/SSH/Engine及资源：Engine a753db3b-e459-4c71-83da-b10b1b552e16，运行/暂停容器0，12停止探针保留，Case进程和串行锁占用均空，来宾约134GiB空间、宿主约31.85GiB可用内存。原POF和两固定镜像保留。该快照不是未来任务的原子准入证明，恢复前仍须重查。

## 未通过的Runner门禁

现有冻结Runner已实现每例最多3轮、每轮1200秒、退出后独立验收、候选/日志身份绑定、同候选树去重、环境故障停该例和共享账本请求前预留。这些通用能力不等于已接入当前VM。

1. local_rounds.frozen只接受无factory或固定practical_bridge。免费AST合成探针以原表达式证明：旧桥控制被接受，新VM factory被拒绝。未导入Agent或验证器、未触发真实执行；首次探针仅因fixture漏SOURCE而NameError，修正fixture后通过，原错误保留，Runner未改。
2. practical_bridge仍只加载冻结八文件v29，直接运行旧Docker/配方，未调用新VM SSH、官方run.sh或Core native-x86 composite。旧v29的3600秒诊断封套也不能冒充Core已校准的本地14400秒合同。
3. 旧catalog两例均指向59301332镜像，Digest仍借用旧模板；不能只替换一个image字段就声称接入独立5d官方Case。
4. local_rounds CLI未实现本次冻结的最终候选选择及打包动作；旧once封装硬编码cys/eeg。需在独立Runner修复中完成，不能热换进本次试验。

两条环境工具本身具有候选输入合同：Digest复制Case，仅替换完整DSC及全部附件，通过原run.sh --input/--output运行；Core通过已校准composite的--case/--input/--output运行。缺的是冻结Runner到这些工具的可信通路，不是把尚未覆盖的Digest成功阶段判为环境故障。

## 预算、模型与余额

继续复用唯一共享200元账本，5350条。已结/保守记账83.75356980元，76项历史未知预留38.901192元，本地剩余77.34523820元；账本SHA542ecc1e6cc955934a14f6fb71e4d3ab9028c6d586480770cc41ea704a59d6f6。未重置、清除未知项、创建新账本或修改记录。固定8例收尾明确新未结0，不能凭空lock/lease文件判断在途。

冻结接口为Responses https://api.deepseek.com/responses，请求模型deepseek-flash。2026-10-24重取[官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)确认文档后端DeepSeek-V4.1-Flash-1017；当前周末空闲费率每百万输入未命中/命中/输出为1/0.02/4元。旧固定8配置使用2/0.04/8保守峰价，不能冒称实际账单。当前没有新认证模型列表或付费响应，历史模型观察仅标历史，权重指纹未知。

实际账户余额未知。冻结Runner的凭据路径位于Linux用户目录；Windows没有对应配置/Key或相关环境变量。本轮未访问或启动旧WSL，不搜其他私密数据、不输出凭证。已核官方只读余额接口GET /user/balance及模型GET /models，尚未发认证请求。本地账本剩余额不能代替账户余额，故模型门禁仍关闭。

最多六外轮×30模型turn=180turn；每turn最多3次HTTP尝试，即540次。冻结provider按((请求UTF8字节B+8192)×输入单价+16000×输出单价)/百万预留。B尚无冻结上界，完整六轮实际估算/最坏成本未知。B=0且全部尝试全额累加预留的包络为谷价38.98368元、峰价77.96736元；它不是实际最低支出或invoice，不能据此断言必然超支。逐请求硬门禁能保护累计200元，不保证所有轮数都执行完。

## 本轮逐例结果

| 顺序与精确Case | 修复轮数 | 候选/本轮独立构建 | 官网 | 新费用 | 下一步 |
|---|---:|---|---|---:|---|
| 1 launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f | 0 | 未产生；不重复原包 | 未送验，无任务 | 0元 | 新Runner接入独立5d ROOT后重新冻结 |
| 2 launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280 | 0 | 未产生；不恢复历史R3 | 未送验，无任务 | 0元 | 接入冻结native-x86路线后重新冻结 |

Agent耗时、候选构建耗时、首错和产物均为不适用，不编造0秒或原包替代。Digest此前原包1670秒同xmmintrin.h首错仅作环境基线复用；Core已有历史正负对照复用。没有当前合法候选，因此没有官网上传材料或原始终态，不能把旧候选成绩填入本版本分子。

最终候选规则已预先固定：优先最早合法本地完整通过且必需产物齐全的候选；没有通过则选择至多3轮中的最后合法候选作失败对照；没有合法候选不上传。额外ABI/硬件未覆盖只作备注，不新增无限门槛。

## 收尾与独立修复任务

本轮停在R1之前，不更换Agent/Runner/配置，不启动模型或Case构建，不上传官网。没有新增构建路径验证，也没有本地/官网同候选结果可比较；目前没有扩大其余22例的新增依据。任务已另列“Runner新VM接线修复任务.md”，限定宿主适配、免费离线验收、新冻结；不修改Agent修复策略、不启动付费模型或官网任务。

本报告按用户要求归档到既有feature/evident-closing-reminder实验分支，复用其干净checkout；保留主分支现有两份未跟踪工作。仅提交本次两份报告，不切分支，不改生产文件。handoff和外部开发进度在仓库外更新，不加入Git。旧WSL/Docker Desktop、迁移备份、原始Case/manifest/config/锁/镜像保持。所有新增证据在D盘；Windows未重启。

完整私有运行证据目录：D:\竞赛\build-bench\测试结果\evident-core-digest-vm-3round-20261024T151824Z。关键入口为receipts/tested-package-identity.json、Runner-gate-audit.json、runner-VM-gate-probe.json、budget-gate-readonly.json、vm-preflight.json以及reports/preflight-terminal.json。这里的“私有”表示本地保留完整身份材料，不含密钥，也不把原始账本记录发布到Git。
