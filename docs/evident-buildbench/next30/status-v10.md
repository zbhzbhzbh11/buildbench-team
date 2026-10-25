# EvidenT当前验收与持续执行状态 v10

更新：2026-10-16 22:22:42（北京时间）。当前[handoff.json](handoff.json)对应[不可变v10](handoff-v10.json)，逐例状态为[scoped-status-v10.json](scoped-status-v10.json)。v9报告、原回执及早期404观察保留，不能将旧可用性判断覆盖最新材料。

## 已继续完成的工作

上次在阶段报告后结束执行过早，不是预算耗尽或缺少继续授权。继续执行后，从Launchpad官方历史文件入口新增取得3628个去重精确DEB，共3269986836字节；逐个核对SHA、Package、Version、Architecture。实际生产verify_materials再次对官方24例去重池4911个DEB、7339条Case引用核验通过，未安装依赖或重编译Case。完整回执official24-complete-locked-pool-verification-v1.json。

从官网公开目录找到模型接入model-access-v0.1-20261016和Starter Kit v0.1.0-rc.4-timeouts-20261016。模型指南/示例四项和SDK53文件均匹配发布校验和。旧链接404是链接问题，不能推出材料不存在。当前协议由Chat Completions、三个BB_MODEL配置、store=false、n=1、最多32768输出及16MiB请求体等约定组成，Hosted Smoke没有额外模型HTTP次数上限。具体时间边界与功能范围已归档matrix-protocol-update-v3.json。

独立EvidenT0.2.3已增加托管协议适配，保留单控制循环和原工具边界；注入缺项即失败，不回退个人模型，超时/HTTP错误/截断不自动重试，凭证及请求响应正文不进入托管trace。托管用量独立记录，人民币费用未知，不填零，不动个人账本。模型失败非零退出、不标completed。本地DeepSeek Responses及原共享累计账本继续保留。先有7项RED，再8项托管协议测试及完整73项Python3.11回归通过，包含实际本地HTTP读文件、受保护编辑及真实finish。全部为离线/模拟服务，不能称官方模型成功。

rc.4 bb check/package通过，17文件干净解包逐项相同。ZIP SHA为ac00614fdf9994489037a69174c803f0994d26b9dbae58014b3428de133b13b3。首次输出路径未挂载而失败的日志保留，只修打包输出位置后继续，未重跑已通过的check。尚未运行bb ready或Hosted Smoke，不称比赛就绪。旧9例模型成绩继续绑定各自0.2.1/0.2.2冻结，不冒称0.2.3修复率。

## 当前放行与硬阻塞

环境放行仍9/30：官方libunwind/core/popgen三例locked-local，本地RISC-V六例verified-local-materialization。其余21例虽然依赖已齐，仍缺精确buildconfig；kdsoap/xsimd还缺原manifest。对两例根据原始DSC/control及发布元数据扩展有界还原仍未命中SHA，不接受近似内容。已核查的官网环境发布目录只有JSON/CSV/环境说明/SHA清单，环境包目录只有已核验digest与10例包；原数据集不带这些Case配置，本地33份可读配置只有四种字节身份，仍只匹配现有三例。未放行项不启动模型修复。缺失SHA见[missing-materials-v10.md](missing-materials-v10.md)。

digest的361包、manifest和lock已匹配；当前Mantic buildconfig期望2a868804...，旧包实际cbd6a5ef...。当前原件未取得，不能用Noble模板内容或格式假设代替它。依赖没有重装。官网四小时包含环境准备已知，但本地整任务计时、资源、仿真与精确编排仍有差异；历史回执和计时澄清不覆盖。

定向修复仍5认可、3待审、1构建失败，属不同冻结，不是统一30例结果。当前没有新增官网提交或确认。原24例新网页验证和完整同版本30例尚未完成；不因下载/包检查通过扩大放行。接下来的新Case执行需要清单中的精确配置，已询问是否有额外官方材料地址；这不是重新申请执行授权。

共享账本当前累计36.56158948元，预留0元，上限100元，余63.43841052元；本次依赖获取、离线协议测试和打包没有新个人模型付费调用。当前host115项有效证据保留，未重跑已有效的原树或Case构建。
