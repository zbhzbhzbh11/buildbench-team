# Ectrans R1 恢复验收：首错静态分析

恢复构建确实失败，但首错来自冻结依赖 `libfiat-dev` 导出的模块路径与包内模块位置不一致。R1 改动没有解决这个原始首错。现有证据不支持把它简化为新 Runner 环境故障，也不能仅凭 `failure_attribution=source` 断言是 ectrans 自身源码错误。

本次只读日志、候选 diff、官方本地 ZIP 与 DEB tar 流；未构建、安装、调用模型、SSH 或 Engine。机器证据见同目录 `ectrans-R1-restored-analysis.json`。

## 绝对路径别名

- `V`：`D:\竞赛\build-bench\测试结果\runner-posix-return-20261025T105148Z\Ectrans-R1-recovered-acceptance\validation\output\vm-094852aac95c4f14ad9da310d76dcade`
- `CASE`：`D:\竞赛\build-bench\数据集\buildbench-local-development-v1\cases\launchpad-noble-amd64-arm64-ectrans-50e45e72102d`
- `ORIGINAL`：`D:\竞赛\build-bench\数据集\buildbench-development-cases-v0.1.zip` 内成员 `buildbench-development-cases-v0.1/cases/x86_64-to-aarch64/launchpad-noble-amd64-arm64-ectrans-50e45e72102d/logs/target-failure.log`。
- `DIFF`：`D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z\vm-agent\ectrans\round-1\tar-only-reconciliation\candidate-source.diff`

JSON 引用均指同目录 JSON，数组下标从 0 开始。

## 已确认事实

1. 恢复验收 check=0、build=1、Validator 1726 秒、宿主验收 1775 秒，未超时；必需 `libectrans-0_*_arm64.deb` 未生成。`V/artifacts/build-result.json` 的 `/artifact_validation_passed=false`，三个正式条目均为源包。候选为 `53483ef3d2b7b54247581793627ee8bb3bab45fde58cbfdfe81796895fd3a339`，DSC 为 `b43ed89af23bf5f0bcd922a4eb7ee7d89e2d8b95ee36847106e711b9c7df4639`。工作树 hash `f33e6f…` 与导出后含 quilt 元数据的 hash `53483e…` 区别已记录在 `result.json#/source_admission`，不能混当候选被替换。
2. `V/build.log:1801–1815` 的第一个 CMake Error 是 imported target `fiat` 的 `INTERFACE_INCLUDE_DIRECTORIES` 包含不存在路径 `/usr/lib/aarch64-linux-gnu/fortran/aarch64-linux-gnu-gfortran-13/fiat`。`:1674` 已找到 fiat 1.2.0，`:1908` 为 CMake Generate step failed。未进入 ectrans 正常编译、测试和二进制打包。
3. 精确官方原始 target 日志 SHA256 为 `e0b62004655acdfa7dea0ff3cc85ac0bc2ca2b2d6fd6f2aebd31c6e15a0c4849`，210835 字节；`:2191–2205` 是相同首错和相同不存在路径。原日志 `:1306–1307,1318` 下载 fiat 1.2.0-1；`:1687–1689` 解包 libfiat-dev 同版本。恢复日志 `:654–657,1234–1235,1587–1590` 同样读取、解包、配置该版本。原日志与本次首错一致，不能将这个失败点说成本机新引入。
4. `CASE/config/dependency-lock.json#/dependencies/171` 的 `libfiat-dev_1.2.0-1_arm64.deb` 实包为 114512 字节，SHA256 `a6ef0c8ff2439e9050112b1465c869d7cbe50205dc346525a67470db36100ef7`，与锁一致。其 `control.tar.zst!./control:2–4` 为 Source=fiat-ecmwf、Version=1.2.0-1、Architecture=arm64。
5. 该包 `data.tar.zst!./usr/lib/aarch64-linux-gnu/cmake/fiat/fiat-targets.cmake:79` 硬编码上述不存在的 `/usr/lib/.../fortran/compiler/fiat`；`:87,94` 对 parkind_sp、parkind_dp 有同类路径。该 CMake 成员 SHA256 为 `0b8dfce4a66407a5bb74dfbc8a8c6f6a5ce1ded0b498be89c91f75405883e39a`。
6. 实际 `.mod` 文件却位于包内 `data.tar.zst!./usr/include/aarch64-linux-gnu/fortran/gfortran-mod-15/fiat/`，另有相邻 parkind_sp、parkind_dp 目录。`control.tar.zst!./preinst:47–56` 只在 `/usr/lib/$multiarch/fortran` 创建 `aarch64-linux-gnu-gfortran-13 -> gfortran-mod-15` 链接；没有把 `/usr/include` 下的 fiat 模块映射过去。preinst SHA256 为 `5aa1f4a2365401a56b0ccec966522da95ab26352d733002b71062be28c0f8db6`。本次只读取，未执行该脚本。
7. 静态扫描冻结的全部 339 个 DEB payload，哈希全部匹配锁；没有包提供上述 `/usr/lib/.../compiler/fiat` 或 `/usr/lib/.../gfortran-mod-15/fiat` 树。详见 JSON `/all_frozen_payload_scan`。这证明冻结包内容与导出路径存在不一致，尚不是安装后完整文件系统证明。
8. `DIFF:1–91` 显示 R1 改了 ectrans 自身 CMake、安装头文件目录及 Fortran 模块安装清单，共五个文件；没有修 imported fiat target 的这一依赖路径。故本轮可确认“候选未解决原始首错”，不能确认这些安装改动在后续阶段正确或错误。diff SHA256 为 `92a568245143865233e6e6fc80ab02cced0b48f4705f963a8dfe0a66d6181409`。

## 归因与缺证

- **候选范围问题：已确认。**R1 修改没有触及实际阻塞点。不是候选完全没应用；只是仍在原始首错前停止。
- **冻结依赖内容不一致：已确认。**导出 include 目录与实际模块 payload 分在 `/usr/lib` 和 `/usr/include`。这是 Case 触发条件，可作为修复诊断；不等于需要或允许改冻结 DEB。
- **本机新增安装/环境故障：未证实。**依赖检查 339/339、校验无错，日志报告 libfiat-dev 配置完成，且原始官方日志同错。没有安装后目录快照、维护脚本逐条执行跟踪，不能断言所有安装动作都正确，也不能把包内容问题直接写成 Runner 安装错误。
- **未知：**原始日志没有当时 DEB 完整哈希；同版本和大小不足以证明全部原始依赖字节完全相同。Fortran 模块 ABI、后续编译、测试和打包均未验证。静态路径对照不保证某个源码侧修复一定通过。

`/lib/.../cmake/fiat`（恢复日志）与 `/usr/lib/.../cmake/fiat`（原日志）差异本身不能证明错误来源；包内 config/targets 文件包含对 usr-merge 跨前缀加载的处理，实际报错始终是同一 `/usr/lib/.../fortran/.../fiat` 路径。

## 是否可向未来 R2 提供反馈

**可以提供可信且可行动的失败反馈。**应绑定恢复后的 R1 候选、DSC 与完整日志，给出 CMake 首错、依赖实际模块目录及导出目录不一致的事实。未来修复应在允许的候选范围内验证如何正确消费已存在的模块；不能通过改冻结依赖、创建空目录、删除测试或关闭功能制造通过。

本审计不启动或授权新一轮。未来 R2 仍需单独满足剩余轮次、预算、时限及运行授权。若把本次人工包内容分析发给 Agent，应标为“人工辅助开发反馈”，不能冒充原始无人干预上下文。Runner 的 source_failure 字段保持历史原样，同时附上述细分归因。

## 证据哈希

- `V/build.log`：`9036247ab2b6bd336b0573350888cb613c6a746e37c87e3f608ffe4ccad92c11`。
- `V/receipt.json`：`0708bd90a3a61a6396022b45567687a74974d97a3d76cda18607c8247fcdce3b`。
- `V/artifacts/build-result.json`：`e0b926093f07eba74870c43f9f2348e26c284526ea34ee695fc44553c9384b00`。
- `V/artifacts/build-diagnostics.json`：`6de4ddf4c4febb2a8a6798841e049e2cab57798e7faa4f7fa2600de15f4f7c35`。
