# onloop

**AI 编程代理团队的可视化编排工具。项目自己往前走，你在回路之上掌舵。** <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

[English](README.md) · 简体中文 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

![onloop 的工作方式：你定目标、只做一次决定；onloop 控制层负责排计划、派工、查证和监看；代理（Claude Code）每一轮都在规矩之内干活；所有事情都记进同一份事件日志](docs/img/architecture.zh-CN.png) <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

<sub>图里画的是完整设计。其中里程碑路线图、证据关卡、共用预算、多项目并行和看门狗的自动重启属于 0.8，正在测试中；其余部分 0.7.1 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
已经发布。哪些现在能用、哪些还在测试，见[下文](#现在能用的v071)。</sub> <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 要解决的问题 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

AI 编程代理没法监督自己。周末让几个代理跑着，回来常常发现：一个在等一个没人看到的问题，一个停了却没说原因， <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
还有一个说"做完了"，但没有任何东西检查过。每一步都盯着，就失去了用代理的意义；完全不管，周末就白白过去了。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

onloop 站在你和代理之间：让工作持续推进，检查交回来的结果，只把真正需要人来定的事交给你，而且只问一次， <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
附上做决定所需的事实。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 工作方式 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

1. **目标**：用一句话说清你要什么。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
2. **计划**：目标变成一份里程碑路线图，每个里程碑都有 onloop 能检查的终点线。你修改后再确认。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
3. **派工**：某项任务的前置工作完成后，onloop 把它交给负责的代理。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
4. **回报**：每个代理在每一轮结束时说明结果：完成、卡住、已交接，或在等你。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
5. **查证**："完成"要有证据才算：onloop 亲自运行的测试和检查，加上审查者的签字。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
6. **只问一次**：同一件事只问你一次，说明它能解开什么，并附上建议答案。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
7. **监看**：代理停了、长时间没动静，或某一轮没有回报，onloop 都会发现。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

第 1、2 步，以及按证据查证里程碑，属于 0.8（测试中）；其余已在 0.7.1 发布。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

![onloop 首页（通用演示数据）：本周简报、与上周对比的三个数字、等你决定的事项和一键回答、本周异常，以及每个代理的状态](docs/img/home.png) <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 现在能用的（v0.7.1） <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

- **首页、决定、代理、时间线**：就是上图这个页面，由你本机上的 onloopd 提供。历史、回放、地图、审计等放在"详情"下， <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
  点一下就到。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **只问一次**：代理问你的所有问题，同一主题不管问了几次都合并成一个决定，附上代理给出的选项。一键回答，可撤销； <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
  代理在下一次提示时就能拿到你的回答。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **AI 撰写的简报**：用你自己的 Claude 订阅写的一周小结。里面每个数字都和计算出的数据核对，核对不过就不显示。可以关闭。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **回报与监看**：onloopd 记录每一轮、每次交接和每个定时任务；没有结果行的一轮、没人会结束的等待、失败或没运行的任务都会被标出。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **派工（需要你打开）**：会话载体把消息送进代理的 Claude Code 会话，每个代理只拿到你给它的工具，并有紧急停止开关。默认关闭。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **回放**：谁在什么时候做了什么、花了多久、用了多少，数据来自 Claude Code 自己的遥测。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **GitHub 上的查证**（针对合并请求）：绑定到确切提交的合并关卡、对每次合并的审计、由策略生成的 CODEOWNERS， <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
  代理以 GitHub App 身份操作，从不冒用你的账号。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **一份事件日志**：每一轮、交接、等待和决定，都记在你本机的同一份记录里。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 0.8 即将推出（测试中） <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

- **目标与计划**：一句话目标变成一份路线图草案，你修改后确认；团队角色可以自己定义。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **自己往前走的项目**：onloop 挑出下一个准备好的里程碑，交给负责的代理。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **证据关卡**：里程碑只有在 onloop 亲自跑过检查后才算完成，每次变更都留快照；之后的变更如果把它弄坏，会重新打开。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **多个项目并行**，彼此隔离，共用一份预算，接近套餐上限时自动放慢。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
- **会重启的看门狗**：代理运行器停了会重启，间隔逐次拉长，几次不行就告诉你；每次等待都说明原因。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

0.8 还在测试，尚未发布，最终内容可能与这里不同。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 快速开始（v0.7.1） <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

需要 Python 3.11 或更高版本。要运行代理，还需要登录你自己订阅的 [Claude Code](https://github.com/anthropics/claude-code)； <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
onloop 从不使用 API key。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

安装发布页上的 wheel（自带界面；目前还没有 PyPI 版本）： <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install "onloop @ https://github.com/Zhihua-Zhong/onloop/releases/download/v0.7.1/onloop-0.7.1-py3-none-any.whl"
onloop --version              # onloop 0.7.1
```

在一个团队文件夹里启动 onloopd，然后打开页面： <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

```bash
mkdir my-team && cd my-team
onloop daemon run             # serves http://localhost:8790 on the loopback address only; Ctrl+C stops it
```

打开 <http://localhost:8790>。首页是空的，并会说明怎么填满它。在同一文件夹的第二个终端里，像代理那样问自己一个问题： <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

```bash
onloop ask --from builder --title "Pick the cache store" --effect "choose the cache store, so the import can start" --goal none
```

它会立刻出现在首页和"决定"里。接着为某个角色打开一个 Claude Code 会话，onloopd 会记录它： <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

```bash
onloop open builder           # add --dry-run to see the command and its settings first
```

下一步：让 onloop 把消息送进会话（[docs/carrier.md](docs/carrier.md)），以及把 GitHub 仓库纳入合并关卡和审计 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
（[docs/governance.md](docs/governance.md)）。简报通过你的订阅运行 `claude -p`；设置 `ONLOOP_SMART=off` 则只显示数字。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 现状 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

onloop 目前是 alpha 版本。最新发布是 0.7.1（[CHANGELOG.md](CHANGELOG.md)），0.8 正在测试中。文档为英文， <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
从 [docs/index.md](docs/index.md) 开始。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

## 许可证 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->

Apache License 2.0，见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。 <!-- scan:allow: the Simplified-Chinese README, at the lead's request -->
