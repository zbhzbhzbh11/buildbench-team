# 12f158d：davs2、blis 定向 LongCat 验证

两例从各自干净原始源码各运行一次，均在1200秒内交付；确切最终源包干净重放后的目标包构建和本轮定向功能检查均通过。本轮限时包通过2/2、定向有效修复2/2。完整ABI、完整编码格式与源RISC-V回归未完成；这不是官网成绩或整体成功率提高的证明。

## 固定身份与实际入口

- Agent及执行宿主：`12f158de78ec76cbf085905b08b594f8fa2767d5`。称0.1.8派生实验；历史0.1.8参照为`ade50d0923319daf6c87a8d30636b3d4442ef501`，不能因yaml版本字符串相同就混称。
- 本轮ZIP：`f435ecba1da51c4321f77357480ace50ea640255c23e91522e7df00f4956bf27`。18个Agent文件与免费回归冻结逐项匹配；相对历史ZIP仅`src/file_tools.py`变化。Controller、prompt、Provider、工具协议和30轮/最多3次构建/2次重试参数未改。本轮没有新的生产代码改动。
- 使用显式development与`controlled_runtime.delivery_policy=candidate_first`。首次修改后验证请求触发程序导出、核验DSC附件和干净解包，再终止Agent；不等待模型finish，不执行同步构建。本轮两例同步反馈耗时均0。该反馈条件区别于旧轮，分别冻结统计。
- Agent整体墙钟1200秒，包含模型、工具与交付。完整请求实际限制取已配置180秒、授权上限600秒和Agent剩余时间的最小值。独立最终构建上限1800秒，在Agent退出后开始，结果不再交给Agent修改。真实Linux取消/慢请求证据沿用[免费回归](riscv5-free-regression-20261020.md)；本轮正常退出，不冒称实际触发了超时取消。
- 实际模型请求及响应均为个人`LongCat-2.0`、Responses、`https://api.longcat.chat/openai/v1/responses`，reasoning=none、stream=false、输出16000。temperature/top_p未显式发送，不猜默认采样值。27个请求均有完整响应usage并结算，0接口错误。
- 费率冻结为每百万token未缓存输入2元、缓存输入0.04元、输出8元，来自[LongCat公开价格页](https://longcat.chat/platform/docs/pricing/longcat-2.0)，账单以平台为准。凭据只经既有本地加密配置和stdin传递；未调用官方模型或回退其他Provider。

## 逐例结果与旧轮对照

|Case ID／方向|旧轮结果|本轮首次编辑／Agent耗时|独立验收墙钟|本轮包／定向功能|本轮模型／费用|
|---|---|---|---|---|---|
|lp-noble-davs2-8fcc395af2／RISC-V → ARM64|204.352秒，0编辑，stalled；包仍原错|145.142／213.373秒|132.740秒（包本身132.525秒）|通过／100帧真实解码及API定向检查通过|16轮、16HTTP／0.39756608元|
|lp-noble-blis-a1eb50121a／RISC-V → x86_64|388.421秒形成最终候选，400.266秒起同步构建，1200.014秒超时；退出后salvage包通过，不是限时成功|111.646／196.104秒|1085.234秒（包本身1083.401秒）|通过／六变体原测试、库与数值检查通过|11轮、11HTTP／0.30647880元|

两例均真实修改、交付verified、正常程序收尾，无超时、未修改或交付错误。`controller_returned=false`及`complete_history=false`如实记录程序在验证工具中止的位置，不伪造未完成工具返回或额外finish。blis首个工具用空路径触发一次ValueError，之后纠正；这不是接口失败。

### davs2：有效读取后形成编辑

本轮实际读取`primitives.h`、`mc.cc`、`intra.cc`、`predict.cc`四个非UTF-8文件，均返回带可还原字节转义的完整内容及只读警告，无旧编码异常；搜索也返回非UTF-8文件提示。随后两次编辑`build/linux/Makefile`，仅在AARCH64分支对本输入缺失的`source/common/aarch64/*`加存在性条件，保留原C解码初始化、公共头文件、API及其他架构分支。未删除存在的测试或功能。

实际arm64 CLI和共享库ELF/SONAME、6个必需导出、原公共头一致、外部consumer动态链接和生命周期/坏前缀检查通过。原包`dh_auto_test`未观察到有效测试套件，不能写“原全面测试通过”。

额外使用PKUVCL公开AVS2样本，固定[上游提交96065ae3](https://github.com/pkuvcl/avs2stream/tree/96065ae3d3f940ebad5a0b84251b3cf27ecf201c)，在同一arm64固定镜像、只读候选产物、离线环境中单次解码：100/100帧、416×240 YUV420p8、14,976,000字节，独立计算MD5 `095fb60d8c2be3442c9d3b5a1c7d8231`与上游重建YUV参考一致，耗时2.398秒。样本只在Agent退出后用于质量验收，未注入Agent输入。真实流覆盖CLI，公共共享库另测动态链接/生命周期；未扩大为共享库完整解码、10-bit、多线程、性能或完整codec/ABI批准。

初次外部consumer检查因镜像ENTRYPOINT把gcc当shell脚本而失败，原失败回执保留；只修正质量检查器entrypoint后通过，候选和镜像没有修改，不将该检查器故障归为Agent失败。

### blis：候选交付与慢构建分离

仅修改`debian/rules`，过滤与手写汇编使用frame pointer冲突的两个CFLAGS选项；230条原测试文件及顶层Makefile核验未变，六个LP64/ILP64与openmp/pthread/serial变体保留，未删symbols或静默关功能。

新旧候选仅说明注释不同，去注释后的有效rules一致，但候选树和DSC哈希不同；旧salvage不是本轮产物，也未作为Agent答案。本轮确切新源包重新完成构建与全部检查。

原make check会忽略checker非零退出，因此额外核对78份原输出的完整性和失败标记：六变体各2740条BLIS PASS，6条BLIS及6条BLAS checker成功，0失败。12个共享库ELF/SONAME/必需符号及加载检查通过，6个实际runtime DEB与最终构建SHA绑定；36个额外DGEMM/DDOT数值样本、LP64/ILP64、线程能力与自动/Haswell派发检查通过，最大绝对误差0。

全局去除frame-pointer选项比仅改受影响汇编对象更宽，profiling/stack-unwinding影响仍未回归；定向符号/数值检查不等于完整ABI、并发、性能或源RISC-V包回归批准。旧轮1200秒超时结果完整保留，不追溯改为成功。

## 真实环境与身份闭环

|Case|目标环境／固定镜像|原始源码与日志ZIP SHA256|最终DSC SHA256|
|---|---|---|---|
|davs2 1.6-1build1|Ubuntu noble arm64；b1fb371801e7abb40132c8f28e2dd2ad70477e8d1ef1b464454ab7f2efc848cf|fa16339ae4736ce9f77df28e19b6caecc9dc1bdc81176823f1a216502400c914|6ebfd053c4e86686d047b2843a106edb42bbf056fad6421424b15c584ac6d48d|
|blis 0.9.0-1build1|Ubuntu noble amd64；b813dbf996246947468acf66d585b2ea349e2daaf4dab79b9fd2b5baff5cf071|d55a7f649515e69d2385875c9bea0884ee87bf2d40783db15e2c8092f5341344|b4924e38d60d3826c5b2e3f2bffc027e85731eb8ccb0d534185d4acca5798bc7|

两例沿用先前已经自然复现相同源码故障的固定本地环境；版本、Case、原树/源包、镜像与依赖证据逐项匹配后复用，没有重复原树构建。网络关闭、2CPU/4GiB。它们是本地受控前后比较，不宣称完整还原历史依赖或官网环境等价，也不把问题都归为RISC-V指令集根因。

Agent工作树修改→预算内DSC及附件→干净解包→独立Builder实际只挂载该候选树→目标包及ELF身份均核对。davs2导出时只允许明确记录的quilt元数据变化，代码内容未被宿主修补。全部日志、请求/工具轨迹、原/候选库存、diff、DSC和产物保留于独立结果目录；机器摘要给出完整hash及证据索引。

## 费用、结论与续接

本轮新增0.70404488元，上限5元，无新增未知预留；累计结算54.18600672元、历史未知预留29.222300元，100元上限下可用16.59169328元。原3133条账目逐项不变，包含旧27.067658元及后续历史未知预留，没有清零。费用是按已冻结价格与usage的本地账估算，不冒充平台最终发票。

免费修复对应的障碍在本轮得到实际方向证据：davs2工具能读到内容并形成修复；blis在慢构建前完成预算内交付。旧轮blis还含180秒请求超时而本轮无通道错误，单次模型采样也有变化，不能把全部耗时改善单独归因于代码，或推广为24例整体能力提升。

本轮worker、只读观察器和所属任务均结束，无新队列。ggml仍完整验收阻塞、paid_ready=false、0新增模型；wlrctl/uhub本轮只复用已完成免费成功轨迹兼容证据，没有新实测成绩。保留12f158d作为实验版本，不替换稳定evident-baseline。稳定替换仍须与0.1.3＋LongCat原24例逐例官网回归，包构建不少于历史14/24，功能/ABI另外审查。本轮不调用官方模型、不上传、不运行Smoke。

证据根目录：`D:/竞赛/build-bench/测试结果/evident-riscv2-candidatefirst-12f158d-longcat-20261020T140041Z`。优先读取`handoff.json`、`final-summary.json`、`candidates/*/evidence-index.json`、`offline-preflight/final-audit.json`和`quality/*/quality-summary.json`。远端报告提交在发布后写入本轮`publication.json`；它与受测12f158d分开。后续仅在另行授权与明确假设后安排更大样本，本轮到此停止新增付费调用。
