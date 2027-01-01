# Agent Chaos Matrix 中文上手

给一个预约 Agent 同时加上七个故障。它只收到一份请求，却预约了两次。旧版和修复版都返回 `scheduled`，怎么知道是哪一步出了问题？

[打开中文交互实验](https://lukiiiz22.github.io/agent-chaos-matrix/booking.html) · [GitHub 项目](https://github.com/lukiiiz22/agent-chaos-matrix) · [完整工作台](https://lukiiiz22.github.io/agent-chaos-matrix/)

[![选择故障，比较两个版本实际写入的预约记录](booking.png)](https://lukiiiz22.github.io/agent-chaos-matrix/booking.html)

## 先猜，再看证据

逐个关闭故障，试试只留下两个开关，原版仍然多出一份预约。点击「对照每一步的回执」查看两个版本分别写了几次。这个页面回放的是预先执行的 128 组模拟实验，选项只在浏览器中使用。

<details>
<summary>揭晓这两个故障</summary>

旧路由策略和预约回执丢失。第一次预约已成功，调用方却只看到了超时。旧策略给重试请求换了幂等键，服务端把它当成新请求。修复版先用原键查回执，发现已经成功就停止重试。

程序用 17 组实验缩小了范围。另一个[验证脚本](../scripts/verify_reduction.py)逐项核对七个条件的全部 128 种开关组合。原版恰好在两项同时开启的 32 组中重复预约。修复版没有重复预约。这些数字描述的是这个可复现实验，不能用来推算真实系统的故障率。

</details>

## 一条命令打开自己的工作台

安装 [uv](https://docs.astral.sh/uv/) 和 Git 后运行下方命令。核心程序只用 Python 3.11 及以上版本的标准库，内置实验无需模型密钥。

```sh
uvx --from git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0 agent-chaos-matrix serve
```

打开终端显示的本地地址。选 **New run**，再选 **Start experiment**。点击矩阵中的红格看原版的失败案例，切换到 **Candidate** 检查修改后的结果。**History** 保存本机的实验记录。按 Ctrl+C 停止。

命令行也可以直接测试一次发货流程。第一条保留旧版的缺陷，预期退出码为 1。第二条比较两个版本，预期退出码为 0。

```sh
uvx --from git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0 agent-chaos-matrix demo --original --case dispatch --faults stale-route,lost-receipt
uvx --from git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0 agent-chaos-matrix demo --case dispatch --faults stale-route,lost-receipt
```

## 接入自己的代码

- [普通 Python 或异步工具](integration.md)可以替换读操作的返回值，将写入接到独立的模拟服务，再用 JSON 声明允许的结果和写入次数。
- [Pydantic AI 与 MCP](../examples/mcp/) 示例在内存中调用真实工具接口，检查拿到旧版本文档后是否还会继续发布。
- [LangGraph 恢复测试](recovery.md)会终止真实工作进程，把同一份 SQLite 状态交给两个版本恢复，比较审批与写入。[查看历史回归的三次对照](https://lukiiiz22.github.io/agent-chaos-matrix/#rollback)。在这组实验里，1.2.15 和 1.2.16 的返回值一样，但前者重新执行了已经完成的预览任务。上游已在 1.2.16 修复该问题。

只运行可信的测试适配器，自己替换真实外部接口。进程有本地账号的权限。报告中的耗时和 token 数来自测试配置。

[反馈试用中遇到的问题](https://github.com/lukiiiz22/agent-chaos-matrix/issues/new?template=feedback.yml)。欢迎中文，写明试到哪一步、期望和实际结果即可。请勿粘贴密钥、私人日志或客户数据。
