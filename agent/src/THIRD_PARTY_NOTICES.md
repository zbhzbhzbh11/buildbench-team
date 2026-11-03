# 来源与许可

2026-10-20 运行集成选择性改编了用户提供的 `buildbench-team-evident-cross-architecture-20261016.zip`（SHA-256 `581f589391e4abc7c4a90bd6293c735ac8f6d23a125c6345289d8150e601fee8`）中的托管请求合同、Linux Deadline、缓存计价方法、跨架构环境配置与 ELF 只读校验。参考文件为 `agents/evident-buildbench/src/{hosted_chat,deadline,provider,architecture}.py`、`tools/evident_eval/{environment,elf,validator,runner}.py`。该包声明来源 EvidenT 提交 `5eb128f95159edd91aa86ec0c02c7828f03b70ac`，MIT。保留现有局部编辑、证据控制器和事务实现，未复制案例答案、历史补丁或运行密钥。宿主工具随源码一起发布，正式提交包只包括 Agent 自身依赖。

FullFile 协议代码选择性改编自本项目 `57e04d777027c3a5f41d933211bdfa0cf2b49152` 的 `baselines/paper-fullfile/src/provider.py` 和 `capabilities.py`。本轮改成注册工具合同，不运行或 import 仓库外代码。

证据管理、局部编辑、检索与绑定反馈的机制参考 EvidenT，固定参考提交 `d425622465d831af8d8813eec950921378783924`。本轮实现为 Python 标准库代码，不复制 EvidenT MCP 控制器、模型分析调用或原始知识 CSV。为保留参考版权与许可信息，附原代码 MIT 声明。知识条目是自行编写的通用提示，来源、原创说明、许可与版本逐条保存；不能由 MIT 代码许可推断 CSV 资料许可。

MIT License

Copyright (c) 2026 EvidenT authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
