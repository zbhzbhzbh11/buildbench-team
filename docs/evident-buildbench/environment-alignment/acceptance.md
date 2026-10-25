# EvidenT 环境对齐验收与交接

可开始限定范围内的Agent离线公共机制修复；libunwind允许locked-local定向验证。未完成全部24例环境对齐，RISC-V六例不能源码构建。

- [x] 任务0：30例输入与原始ZIP一致，24/6及12/12/6不变；30DSC安全解包。
- [x] 任务1：24合同、6未覆盖记录，精确版本/字节/未知项分类。
- [x] 任务2：公开10例和digest单例归档及SHA核验；逐例材料缺口已列出。取得材料不等于执行通过。
- [x] 任务3：冻结入口、真实OBS微型构建、产物及目标程序执行；39项回归通过。
- [x] 任务4：libunwind导出修复、最终Bundle身份及运行模块记录。pyfftw损坏候选明确阻塞。
- [x] 任务5：libunwind真实锁定构建成功；sedlex最小包字节检查已执行；eegdev/esbuild具体材料阻塞，未写复现成功。
- [x] 任务6：30例逐例盘点；RISC-V实际预编译静态程序执行，rootfs/编译器仍阻塞。
- [x] 任务7：handoff分开记录measurement/official24/riscv6/next_agent范围。

## 实际结果

libunwind已有候选最终源包在官方runtime和已校验283包的OBS后端构建成功，1580秒。实际安装183包均来自锁，0版本偏差、0锁外包。6个二进制产物核验通过。微型ARM64包后端构建697秒，源包/changes/二进制身份及锁定libc下目标执行通过，不计入Case成绩。

## 30例环境范围

|Case|依赖字节|配置|实际构建|Agent Case放行|
|---|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|2/304|missing 302 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|213/223|missing 10 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|215/219|missing 4 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|169/215|missing 46 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|3/423|missing 420 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|7/274|missing 267 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|7/316|missing 309 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|215/215|manifest:mismatch|not_run|False|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|101/248|missing 147 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|87/321|missing 234 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|244/305|missing 61 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|77/250|missing 173 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|34/354|missing 320 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|32/304|missing 272 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|33/245|missing 212 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|42/315|missing 273 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|156/489|missing 333 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|361/361|buildconfig:mismatch; dependency_lock:mismatch|not_run|False|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|106/238|missing 132 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|170/286|missing 116 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|70/270|missing 200 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|283/283|齐全|succeeded|True|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|89/537|missing 448 exact dependency DEBs; manifest:unavailable|not_run|False|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|160/344|missing 184 exact dependency DEBs; manifest:unavailable|not_run|False|
|local-noble-x86_64-riscv64-wlrctl-5183d65fdbbc|-/-|no frozen riscv64 rootfs; no target compiler/ABI/dependency lock|not_run|False|
|local-resolute-x86_64-riscv64-asmixer-f901ce1ff1a4|-/-|no frozen riscv64 rootfs; no target compiler/ABI/dependency lock|not_run|False|
|local-jammy-x86_64-riscv64-libayatana-appindicator-be3a9fa69f9d|-/-|no frozen riscv64 rootfs; no target compiler/ABI/dependency lock|not_run|False|
|local-resolute-x86_64-riscv64-rust-hexyl-0956671a0751|-/-|no frozen riscv64 rootfs; no target compiler/ABI/dependency lock|not_run|False|
|local-jammy-x86_64-riscv64-liboqs-df7b6ca57151|-/-|no frozen riscv64 rootfs; no target compiler/ABI/dependency lock|not_run|False|
|local-jammy-x86_64-riscv64-r-cran-randomfieldsutils-ff260e110374|-/-|no frozen riscv64 rootfs; no target compiler/ABI/dependency lock|not_run|False|

## 已证实与未证实

libunwind忽略规则导致修改丢失已复现并修复。pyfftw候选patch格式损坏已证实，官网原包超时不能评价该候选。sedlex精确jane-street包的cma/cmxa魔数正确，不能凭此证明完整OCaml兼容；gcc/Go版本差异不等于已证明其导致失败。esbuild历史最早错误是lfstack，后续no Go files不是第一原因。

## 当前官网材料

最新matrix环境JSON未变。digest依赖361/361可用，但buildconfig/lock原始SHA不同，旧runtime不覆盖当前runtime。core215/215可用，但补充manifest有timeout覆盖且缺官网原manifest字节。其余21例仍缺依赖或配置，逐文件hash见materials-final.json。官网编排代码和资源未知，WSL/Docker Desktop/QEMU差异保留。

## 后续

已获用户授权：先在evident-baseline引入环境提交和合同，再执行候选审查、源包交付闭环、受保护局部编辑及环境反馈的离线回归。模型付费前核对有效60元授权范围、累计账本及当前价格，不重置预算。本环境阶段0调用、0元，无新官网任务，无bb ready成功声明。
