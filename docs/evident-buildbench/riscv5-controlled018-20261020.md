# EvidenT 0.1.8固定五例：受控本地修复评估

本轮可执行实验已结束。5例精确源包和归档日志齐备；4例原树完整复现对应失败后，各执行一次LongCat；ggml完整验收时长受阻，未调用模型。

实际4例中，独立包构建3/4通过，1200秒内有效修复2/4（50%）。5例总体为2例限时有效、1例未修改、1例Agent超时但保存候选包通过、1例环境阻塞。环境阻塞不记模型失败，不称官网通过率，也不与旧24例或官网14/24拼接。

|Case ID|方向|Agent秒／首次编辑秒|模型结算／未知预留（元）|独立最终验收|限时及质量结论|
|---|---|---:|---:|---|---|
|lp-noble-wlrctl-dce14ac1e8|x86_64 → RISC-V|74.33／23.66|0.03271688／0|通过，48.58秒|有效；CLI/loader及256字节语义检查通过|
|lp-noble-uhub-6d84782cad|ARM64 → RISC-V|163.70／44.41|0.05664440／0|通过，116.93秒|有效；CLI/配置及额外运行原744项测试通过|
|lp-noble-davs2-8fcc395af2|RISC-V → ARM64|204.35／未编辑|0.42219344／1.187542|原错失败，69.45秒|未修改、stalled；同三份aarch64文件仍缺失|
|lp-noble-blis-a1eb50121a|RISC-V → x86_64|1200.01／328.06|0.28976584／0.967100|通过，1117.04秒|Agent超时，宿主恢复源包后通过；不能计限时成功，保留frame-pointer等审查限制|
|lp-resolute-ggml-4c144b6f6b|ARM64 → RISC-V|未启动|0／0|原树1800.763秒超时|材料齐；完整预检超时，环境阻塞，不计Agent失败|

## 冻结与真实路径

Agent源码ade50d0923319daf6c87a8d30636b3d4442ef501、0.1.8、ZIP SHA a92d7eeccb62d8826c2c900eb722645070978c3257b90f413f5de09c81702a8e。18文件与实际执行快照逐字节一致，未修改修复策略。宿主冻结c2673464509acacf212068a89f2822532afcebce，独立工作树tmp/evident-riscv5-controlled-host；后续报告提交不改变执行版本。evident-baseline本地及远端仍31e7d002c6d27dc6d8861c9e6f43951359cd4ab7，未替换稳定基线。

个人LongCat-2.0，https://api.longcat.chat/openai/v1/responses，reasoning none、非流式，显式development。费率在本轮启动时核对官方页面为2／0.04／8元每百万未缓存输入／缓存输入／输出。原30工具轮/attempt、最多3次构建反馈、2次重试、输出16000保留；实际57次逻辑请求、61次HTTP。没有新HTTP总次数硬上限。

从独立Linux Agent进程启动计单调墙钟，总1200秒，初始化、模型、重试、等待、工具、同步构建和Agent交付均计入。完整请求取现有180秒、600秒及Agent剩余时间的最小值。前置宿主准备与原始失败复现独立计时；Agent退出后独立源包验收独立计时，无额外修复机会。构建脚本预算1800秒，宿主启动/清理另记。

新增14项控制测试通过，工具53通过+2项原有可选跳过，Agent90通过；独立代码审查无Critical/Important发现。真实blis请求180.000786秒触发完整请求超时；Agent于1200.014秒被watchdog终止，旧构建容器清理正常。独立审计核对原3072条账本和全部旧27.067658预留未变。

正常两例最终验收复用预算内同DSC和附件，重新核验SHA及完整干净解包树后构建。davs2虽源包重新序列化字节不同，源代码树未修改，不能称修复。blis明确为post_Agent_salvage，候选与超时前相同，无Codex手工补丁，最终包通过不改Agent超时。

## 环境与质量范围

5例源包逐件匹配原清单SHA、DSC附件及版本，独立目录准备，不覆盖原数据，不向Agent提供failure-review、历史补丁或答案。wlrctl复用已有RISC-V镜像；uhub、davs2、blis和ggml的控制环境均独立锁定image/compiler/依赖，离线实际构建。前四例自然复现历史对应首错；路径、引号等必要归一化及完整错误集合差异均保留，不以同为失败宣称环境等价。

ggml真实出现同一GGML_F16_STEP编译首错，但另一Vulkan shader任务未在1800秒结束，整体exit124。CPU_ALL_VARIANTS、BLAS、Vulkan、tests保持ON，测试未到达；源码未改，paid_ready=false。当前parallel2与历史parallel8、依赖快照和仿真条件不同，QEMU具体版本未知。不因部分同错放行，也未另起无界实验。

wlrctl仅一处signed-char转换，warning/tests/功能未删除；最终RISC-V ELF、loader、version/help及256字节语义检查通过。未执行完整Wayland交互或x86_64回归。

uhub仅补__riscv CPUINFO宏，SSL/SQLite保持ON；最终ELF、loader、CLI和配置检查通过。原CMake没有注册CTest，包dh_auto_test未自动执行单元测试；本轮额外从同交付树执行744项原有单元测试，全通过。未执行完整ADC/TLS或ARM64回归。

blis只过滤全局frame-pointer冲突参数；六变体、测试、七份symbols模板保留。六变体原BLIS/BLAS检查均通过，78份输出完整归档；不能只凭上游本就忽略checker返回值的包命令退出码判断。22项包产物通过验证，12共享库的架构/SONAME/符号/加载及36个数值样本通过。原symbols要求缺失0。全局参数比局部内核范围宽，栈回溯/采样可观测性、源RISC-V回归、完整ABI/并发/性能及安装autopkgtest尚未全面验证，质量状态为passed_targeted_checks_with_limitations。它仍不是限时有效修复。

## 费用与续接

本轮按冻结费率结算0.80132056元，新增未知预留2.154642元，合计占用2.95596256元，低于新增10元；该组余额7.04403744元。累计结算53.48196184元、总预留29.222300元、100元上限下可用17.29573816元。没有模型在途；旧27.067658及新未知预留全部保留。davs2两次429；blis一次429、一次180秒完整请求超时，在原重试内恢复，没有按零费用清除。

本轮不重跑四例，不新增付费调用。ggml须先取得能够完成完整验收的独立冻结环境/时长证据；源码不再缺。后续可免费分析davs2未编辑/finish终态及blis构建预算分配，任何新策略或环境变化另建冻结，不把本轮最好结果拼接。未调用官方模型、上传官网、运行Smoke或确认正式版本。

完整结果、源码、源包、轨迹、计时、测试原始输出、环境差异及handoff：D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z。逐例确切源包见candidates/<Case ID>/source及evidence-index.json；完整工作树和模型轨迹由native-root.txt定位。最终发布SHA见同目录publication-final.json。旧阶段记录和原始失败均保留，仓库只提交小型汇总，不提交密钥、账本、环境或数据集。
