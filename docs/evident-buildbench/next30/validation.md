# 本轮已执行验证

RUN：`evident-next30-20261016T091107Z`。原始证据保存在仓库外同名测试结果目录。本文记录阶段结果，不是完整30例成绩。

## 公共机制与提交包

- M1/M2/M3已实现并分别提交。最新宿主80项、Agent61项离线测试通过；宿主包含真实Docker源包交付集成，无跳过。测试数不能作为修复率。
- Agent版本0.2.1。官方StarterKit CLI为0.1.0-rc.3，实际`bb check`及`bb package`通过。`bb ready`未运行，不能称比赛就绪。
- ZIP有15个文件、18,724字节，SHA256为`c35f7b8a950d389287653aa39ba601c32a5a3ac691f2ce44b574e19ffa5b7edb`。由提交71f3488的Agent源码打包，解包干净目录逐文件核对一致。
- 首次打包输出路径在StarterKit挂载范围外而失败，保留日志；改用其dist目录后成功，复制后的ZIP字节相同。
- 从只有解包提交内容的隔离Python容器运行真实Provider冒烟。实际加载的src模块均在提交包内，异常类身份一致；外层宿主启动器另记SHA，没有替换Provider类。
- 合成长文件完成读取、`apply_edits`、合法结束，其他1200行逐字保留。4次真实调用，新增费用0.03104568元。结果为completed/modified/**unverified**，不是选定Case成绩。

证据索引：`package-identity.json`、`provider-smoke-launch.json`、`provider-smoke-receipt.json`、`m3-agent-tests.log`、`post-smoke-host-tests.log`。提交包、运行模块、模型参数及账本对应关系均保留。

## 原树对照与回归发现

libunwind原树在当前官方runtime及283个锁定依赖下真实运行，后端1405秒到达package_build并链接失败。首个链接错误为libgcc的隐藏符号`__aarch64_cas8_acq_rel`被DSO引用。原树不是“不修改也通过”。旧候选已在环境阶段成功构建，但其本地资源及超时profile不同，暂不作严格同条件修复贡献证明。

此次真实失败暴露了宿主分类缺陷：公开后端的通用`failed`被误记为环境错误。已增加依赖预检、真实构建阶段及退出码联合判定；缺少证据仍归环境错误，超时优先。六项回归先失败后通过。旧receipt原样保留，新增`libunwind-original-control-classification-v2.json`关联原始回执及诊断SHA，不重复编译。

另修复通用冻结镜像路径的缓存证据缺口：此前只记录receipt，未记录该路径的二进制产物。真实微型集成回归已证明构建后替换DEB必须拒绝复用；现在同时记录DEB与changes。OBS路径原有产物检查保留。

## 环境范围

原环境handoff保持为历史验收记录：官方24例仅libunwind放行，其余23例未放行。当前matrix的10例环境包、digest单例、环境说明及两类提交协议均已核对；worstwoof预览站不覆盖当前协议。新材料或放行变动写追加记录，不回写旧证据。

core的215个依赖已齐，现从补充包仅恢复timeout值后得到与当前官网manifest SHA完全相同的原始字节；这是材料恢复，不代表其真实构建或Agent验收已通过。digest依赖361个字节齐全，但buildconfig/lock原始文件身份差异仍保留。

RISC-V进一步取得Ubuntu官方Jammy22.04.5及Noble24.04.5 rootfs，gpgv验证发布签名、SHA匹配，两个动态rootfs均实际运行。Noble原生GCC微型程序编译并执行；35个新增DEB逐项匹配签名索引。完整Case依赖、源包到产物链路及六例原树复现尚未验收，因此不扩大发布范围。Debian trixie虽有riscv64 OCI入口，未替代Ubuntu Case环境。

M4尚未完成；M5只完成打包/合成真实冒烟部分。未启动完整30例评估，未创建本轮24例官网任务，未改历史计数。环境受阻项不是模型修复失败。
