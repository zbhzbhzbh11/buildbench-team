# gnome-shell 回传符号链接断言修复

## 已完成

受测 Runner 基线为 7c63de67a6a289811509f0fe7be2fa9a6d6ebc61。
VM 回执使用 os.readlink 保存原始链接字符串；回传校验却用 Path.readlink().as_posix()，会删掉尾部斜杠。
gnome-shell 的 ../../shew/ 和 ../../ 因此被误判为改变，卡在归档之前。

生产修改只涉及 vm_link.py 的链接比较：改为 os.readlink 原文比较，类型和目标不匹配均给出具体路径。
不改路径范围、父目录链接、文件类型、文件大小、SHA、回执、已有归档或冻结 Agent。

新增3项测试先复现原断言失败，修复后与相关回传、归档、恢复测试一起执行：37项，35通过、2项原有跳过。
测试执行真实嵌入式归档脚本；Windows上只模拟操作系统链接读值，不伪称原生Linux链接集成。

另对原 gnome-shell 已完成现场执行修复后的只读归档验证前缀，5260项文件记录和24个链接全部通过。
回执SHA仍为207ddcb1d474f14db37bd5b701ac7f669e0242984bcc8b6f6d313c1c6831a9e0。
原 Agent 退出0、188.48秒、未超时，candidate_status=unchanged；不能将正常退出算成修复成功。

证据：D:/竞赛/build-bench/测试结果/runner-raw-symlink-target-20261027 下 red.log、green.log、real-case-readonly.json。

## 未完成

本侧对话未修改主实验配置、未部署 Runner、未创建原任务归档、未清锁或改评分，也未重新执行 Agent/模型。
主对话仍需集成提交，按原 attempt 身份恢复归档并对账；不要重跑付费请求，不要把 unchanged 候选当净修复。

## 工作区与来源

独立工作树为 D:/竞赛/build-bench/tmp/runner-raw-symlink-target-20261027。
主仓库两份未提交文件保持不变。原生worktree工具因项目根目录不是Git仓库而失败，采用独立D盘Git工作树。
GitHub fetch连接被重置，无法确认远端main最新状态；基于本机origin/main 26b5725创建后快进到实际冻结Runner 7c63de6。
未修改任何既有工作树或其分支。
