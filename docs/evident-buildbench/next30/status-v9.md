# EvidenT当前验收与修复状态

更新：2026-10-16T13:29:28.628883+00:00。当前完整交接为[handoff.json](handoff.json)，对应追加快照[handoff-v9.json](handoff-v9.json)。逐例机器记录见[scoped-status.json](scoped-status.json)及[CSV](scoped-status.csv)。历史环境handoff和v2至v8均保留。此报告不是全部环境对齐或统一30例评估完成声明。

## 验证链与环境范围

在放行范围内，源码身份、最终源包导出/干净解包、锁定依赖、实际入口、目标产物和声明的运行检查已有可追溯证据。环境失败与模型失败分开。宿主115项回归通过，Agent0.2.2既有65项及Python3.11证据有效；bb check/package通过。没有重跑有效Case对照或微型构建。审查为单执行者自审，缺独立复核。

环境放行9/30：官方3/24（libunwind、libbpp-core、libbpp-popgen）为locked-local；本地RISC-V六例为verified-local-materialization。RISC-V均包含签名rootfs/索引、精确DEB、安装闭包、原树预期失败、实际Runner入口、源包/ELF64 lp64d及目标检查，放行依据不是单独微型构建。其余21例官方Case不发模型，具体缺口见[missing-materials.md](missing-materials.md)。

## 定向修复结果

| Case | 当前结论 | 主要证据与限制 |
|---|---|---|
| libunwind | 有本地修复证据 | ARM64关闭LTO，未改原测试；32 PASS、5 SKIP、2 XPASS；原包已有忽略check返回规则，保持不变 |
| wlrctl | 有本地修复证据 | ASCII函数两种char模式穷举各65536输入；完整Wayland会话未测 |
| asmixer | 有本地修复证据 | 去伪造__i386__，保持功能代码；帮助返回1按原合同验证，完整X11/OSS未测 |
| rust-hexyl | 有本地修复证据 | 跨架构测试样例不strip，四个样例包内字节相同；实际程序仍strip并执行 |
| R RandomFieldsUtils | 有本地修复证据 | 非x86走原通用路径；新增目标数值检查通过，原断言/容差未改 |
| libayatana-appindicator | 待审，不认可有效修复 | 缺Mono时仍把显式ON置OFF，受限修订没有解决功能语义 |
| libbpp-core | 构建和产物通过，质量待审 | 仅改symbols；现有ABI探针不能证明历史二进制兼容 |
| libbpp-popgen | 构建和产物通过，质量待审 | 首轮宿主审计中断保留；新宿主14次续跑未改候选、未重复构建，仍不认可有效修复 |
| liboqs | 模型构建失败 | 两次新候选均失败；SIKE检查保持，不关闭测试换成功 |

以上为不同明确冻结的定向开发证据：5例认可、3例待审、1例构建失败，不能拼成同一版本30例修复率。libunwind使用0.2.1，其余0.2.2。宿主也分阶段冻结，每例包/提交/DSC/源Bundle/环境/模型配置均见scoped-status。

## 新增源包协议修正

宿主提交6196a66c8d4ed71e13279a8e30bd78836b9527d8正确处理dpkg-genchanges省略未变orig归档；DSC全部附件、源格式及完整解包树仍须一致。core/popgen既有产物读验通过，不重新编译。core Debian tar解压后字节相同，差异为XZ编码。旧invalid_artifacts和中断回执保留，追加证据说明新分类。详见validation.md的v8段落和外部source-changes-verification-v2。

popgen续跑结束后的外部归档脚本错指后端回执，source_identity字段缺失；追加派生交付回执和离线恢复记录，原控制器结果不变，未伪造finish、未重跑模型或构建。其raw model_status为build_failed，实际后端已成功、当前阻塞是quality review_required，二者在逐例记录中分列。

## 与当前官网的差异

本次重新获取matrix八份当前页面/版本化材料。environment.json与冻结SHA一致，环境说明、两份环境包README及Development Validation页面字节未变。digest单例和10例包已完整下载核验，匹配材料继续复用。digest的manifest/lock及361包匹配，当前Mantic buildconfig仍缺精确原件；旧配置与现有Noble模板有实质差异，不能当作格式差异，也没有盲目重装依赖。

新建Development任务四小时包含环境准备、旧任务保留已存预算，这是已知官方政策。OBS本地watchdog在子进程启动后计时，未覆盖宿主源身份/复制/前检/后验；本地RISC-V也不包括预先镜像物化。尚未证明与官网整任务计时边界相同。资源、仿真、精确生产编排代码差异仍保留。

提交页本次新增rc.4、平台注入模型接入v0.1、Hosted Smoke成功官方模型调用及独立修复验证、最终确认不可更改等要求。但下载仍链接rc.2，公开发布列表当前只见rc.1/2/3，新增模型指南直链404。现有本地SDK为已验证rc.3；未猜测新配置字段，未声称已符合新Hosted Smoke协议。该差异追加matrix-protocol-update-v2.json，不影响已冻结本地Case证据，阻止官方提交就绪结论。

## 官网确认与费用

本轮新官网提交/确认均0例。历史回执保持原样。原24例新网页验证、同一冻结完整30例、Hosted Smoke及bb ready均未执行，原因和范围分别记录，不能称ready。

同一本DeepSeek账：累计36.56158948元，未结算预留0.00000000元，剩余63.43841052元，上限100元。原1957条历史记录未重置；新增157次付费调用共3.83522564元。实际deepseek-flash/Responses/reasoning none，无HTTP总数硬上限。当前价格页新增Search/Fetch计费章节，模型token费率未变；本轮只用本地工具的Responses，没有使用这些新增接口。

## 继续条件

公共机制已提交并推送evident-baseline，执行宿主为上述SHA；最终文档提交及远端核验见外部final-push-receipt.json。当前无付费任务运行。取得21例精确缺失材料后，先逐例复现原树失败并更新handoff，再启动对应模型。取得可用的当前官方模型/SDK材料后，按新协议做Hosted Smoke及官方24验证；不自动确认最终参赛版本，不强推或合并main。
