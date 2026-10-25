# EvidenT第二阶段 v12

环境仍只放行9/30：官方3例locked-local，本地RISC-V6例verified-local-materialization。其余21例精确buildconfig及kdsoap/xsimd manifest未取得，精确DEB缺口为0。计时/资源/仿真差异继续保留。

0.2.4真实新版Hosted Smoke已执行，提交20261016T144434Z-6d750c35，结果0/1失败：Agent退出1，最终验证未运行，模型成功没有证据。平台日志仅报ValueError。检查真实rc.4 Runner后，本地复现其task.json布局与旧case.json入口不匹配，不能将平台失败称为通过。

0.2.5支持两种输入布局，从manifest读取实际目标、recipe和写入策略；未声明源架构时保留unspecified。禁止修改配置和manifest。没有hello专用补丁。新增3项布局/策略测试红灯后通过，另增真实入口子进程适配测试；完整88项通过、无skip，rc.4 check/package成功，18文件一致。ZIP SHA为d9bf3632420b64bc4b39131e3dd7c962c1991a6e02e4574a4689eae02f492453。新版Smoke须对应025另测，bb ready未运行。

libunwind最终源包重新检查DSC和全部附件，干净解包931文件与候选树一致，沿用本地真实构建输入包；构建输出DSC只少detached signature引用的差异单独记录。已创建单例官方任务DV-20261016T145519Z-5ceb3e61，数据集版本v0.1-target-evidence-20260912T1308Z，当前排队，Case总数1。0%不是终态。此源包来自原0.2.1修复，不计作025新成绩。

A：21例仍外部缺材料。B：025离线通过，继续真实Smoke。C：历史5认可、3质量待审、1OQS失败保留，继续定向首因。D：单例官网验证已提交，当前新增通过0，完整24/30未完成。

个人账上限100元，已结算36.56158948元，预留0元。官方模型无用量诊断，不编造零费用；没有扣个人账。单执行者作者自审，不声称独立复核。不自动确认最终参赛版本。
