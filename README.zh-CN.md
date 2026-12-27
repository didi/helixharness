# HelixHarness

[English](README.md) | **简体中文**

> **Built to Adapt. Designed to Evolve.**
>
> 为适配而生，为进化而设计。让团队的工程 DNA，融入 AI 研发。

**HelixHarness 帮助团队在 Codex、Claude Code、Cursor、[OpenCode（macOS Stable）](docs/opencode-testing.md)、[Qoder](helixharness/hosts/qoder/installer.md)、[Pi Coding Agent（macOS 正式支持）](helixharness/hosts/pi/installer.md) 和 [Antigravity（Preview）](helixharness/hosts/antigravity/installer.md) 上构建专属的 AI Coding Harness。** 将你的业务知识、工程规范与研发工作流带入 Agent 的工作过程，从需求分析、实现、测试、评审到归档，让 AI 按团队的方式开展研发，并将经验证的经验留在项目中，供下一个需求复用。

从插件开始即可。当你希望改进 Harness 本身时，可选的 **helixharness-platform** 帮助框架维护者观测使用过程、对比框架版本，并在采纳候选改进前验证效果。

**9 个命令 · Codex / Claude Code / Cursor / [OpenCode（macOS Stable）](docs/opencode-testing.md) / [Qoder](helixharness/hosts/qoder/installer.md) / [Pi](helixharness/hosts/pi/installer.md) / [Antigravity (Preview)](helixharness/hosts/antigravity/installer.md) · 单仓 / 多仓 Workspace · Apache-2.0**

[快速开始](#快速开始) · [命名故事](#名字背后的故事) · [框架亮点](#框架亮点) · [框架迭代平台](#围绕-helixharness-框架的迭代平台) · [使用指南](docs/user-guide.zh-CN.md)

## 名字背后的故事

每个团队都有自己的研发方式：必须守住的业务规则、长期演进的技术架构、信赖的质量检查，以及一路积累的工程经验。它们共同构成了团队的 **Engineering DNA（工程 DNA）**。

**Helix，意为螺旋。** 如同 DNA 双螺旋承载遗传信息，它寓意知识的传承与持续演进。**Harness，则让这些知识参与执行**：通过上下文、工程约束和工作流，引导 Coding Agent 完成真实项目中的研发任务。

HelixHarness 起源于滴滴金融技术团队的真实研发实践，将这两个想法结合起来：用项目知识与规范适配团队，在归档中沉淀经验证的经验，为后续任务提供更好的起点；面向框架维护者，再通过观测与受控评测为下一次改进提供依据，由人决定是否采纳。

**交付代码，留下经验，演进 Harness。**

## 框架亮点

| 能力 | 对日常研发的价值 |
| --- | --- |
| **基于项目 Harness 的约束执行** | 将仓库原生说明与索引中的项目约束带入研发过程，让需求分析和实现有具体的工程规范可遵循。 |
| **知识复利** | 经验证的业务规则、接口边界和实现经验，可在归档时由你确认后沉淀，供后续需求继续复用。 |
| **按需加载上下文** | 通过 Harness 与知识索引，按当前需求、任务和归档范围读取相关文档，并随着工作推进重新判断所需上下文。 |
| **可检查的研发闭环** | Propose 明确范围与验收，Apply 完成实现、测试和评审，Archive 检查完成条件并归档；Spec、任务和证据留在仓库中。 |
| **跨会话、跨仓库协作** | 持久化工作流状态支持接着完成中断的任务；多仓 Workspace 记录各仓职责，协调跨服务研发。 |

这里的 **Harness**，指引导 Agent 工作的项目约束与执行规则：该读哪些信息、遵守哪些边界、达到什么证据要求才能完成。详见[上下文加载协议](helixharness/reference/loading-protocol.md)。

![研发流程：项目约束与知识指导 Propose 和 Apply，Archive 经确认后沉淀知识](docs/assets/readme-workflow-zh-CN.png)

### 让工程 DNA 参与执行

**把团队经验，变成 Agent 的工作上下文。** HelixHarness 将项目知识、工程约束、需求契约和检查机制组织在业务仓库中，与代码共同维护，让它们可以被评审、复用，并随项目持续更新。

| 组成 | 回答的问题 | 在业务项目中的位置 |
| --- | --- | --- |
| **Knowledge · 项目知识** | 系统如何运作？有哪些业务规则和历史决策？ | `docs/knowledge/` |
| **Harness · 工程约束** | 开发时应该遵守哪些规范与架构边界？ | `docs/harness/` |
| **Specs · 需求契约** | 这次要做什么，用什么证据证明已经完成？ | `docs/specs/` |
| **Hooks · 检查机制** | 在关键执行与评审节点，需要完成哪些检查？ | `docs/hooks/` 与宿主 hooks 配置 |

Knowledge 与 Harness 通过索引引导上下文加载，Specs 保存每个需求的范围、计划和验证证据。Hooks 包含宿主运行时钩子、工作流门禁和评审清单，具体执行方式由宿主与工作流配置决定。详见[上下文加载协议](helixharness/reference/loading-protocol.md)与 [hooks 配置说明](docs/installation.md)。

### 知识复利如何发生

例如，第一次开发退款功能时，确认了退款状态流转规则和跨服务接口边界。实现与验证完成后，Archive 提出值得保留的稳定知识，由你确认后写入项目知识文档。下一次开发退款相关需求时，Propose 和 Apply 就能通过索引读取这些知识，在已有项目事实的基础上继续工作。

知识以**可评审的仓库文档**持续积累，由你决定哪些经验成为项目的共享知识。

**先从插件开始即可。** 插件可以独立使用，无需部署平台。[任务筛选示例](examples/README.md)提供起始项目、需求和独立验收脚本，可直接上手。

## 快速开始

### 1. 安装插件

需要 Python 3.10+、Git，以及支持插件的 Codex、Claude Code、Cursor、OpenCode（macOS、2.3.2；见[支持矩阵](docs/opencode-testing.md)）、Qoder Desktop / CLI、Pi Coding Agent 或 Antigravity。先确保宿主已完成登录或模型配置，能够正常使用。

HelixHarness 正式支持 macOS 上的 Pi Coding Agent 1.7.0。准备好 Pi 所需的 Node.js、Python 3.10+ 和 Git 后，从源码的 `helixharness/` 子目录构建独立包到源码以外的新目录，再安装。

```sh
python3.12 hosts/pi/build_package.py --output /absolute/path/to/helixharness-pi-bundle
pi install /absolute/path/to/helixharness-pi-bundle
```

仅在当前项目使用时，在业务仓库运行 `pi install -l /absolute/path/to/helixharness-pi-bundle`。保留包目录，确认项目信任后新开会话或执行 `/reload`。输入 `/helix:` 可补全九个命令，`/helix:status` 无需调用模型。Windows 交互终端与真实模型工作流仍待实机验收。在同一系统账户混用 Pi 和其他宿主的统计时，Pi 可能导致其他宿主尚未上报的记录丢失。需要两边都上报时，请使用不同的系统账户。详见 [Pi 安装与能力边界](helixharness/hosts/pi/installer.md)。

macOS 与原生 Windows 的依赖、解释器探测及宿主要求见[跨平台说明](docs/platform-support.md)。Windows Codex 使用 PowerShell；Windows Claude Code 使用 Git for Windows Bash。Cursor 实机验收目前覆盖 macOS，Windows Cursor 不在本期已验证范围。Qoder 的 Host Kit 契约测试已进入 CI 矩阵，但 Qoder App 尚未完成 Windows 实机验收，且只提供 POSIX hook 启动器。

DpMap HelixHarness 在 [DpMap fork](https://github.com/royalzhao/helixharness) 的本地 `master` 分支维护。Codex 和 Claude Code 从该目录安装。Cursor 使用市场界面，Qoder 使用本地 ZIP。

```bash
# Codex
codex plugin marketplace add /absolute/path/to/dpmap-helixharness
codex plugin add helix@dpmap-helix-marketplace
```

```bash
# Claude Code
claude plugin marketplace add /absolute/path/to/dpmap-helixharness
claude plugin install helix@dpmap-helix-marketplace
```

Cursor 用户通过 **Customize → helix → Install** 从市场安装，随后重载窗口并新建 Agent。团队管理员需先将已发布的发行仓库导入团队市场。Cursor 使用 `/helix-init`、`/helix-propose` 等入口，详见[市场安装、可选 Local 安装及能力限制](docs/installation.md#cursor-preview)。

OpenCode 安装已在 2.3.2 验证：克隆本仓库后，在 `opencode.json(c)` 中配置 `helixharness/` 子目录的绝对路径。详见[本地目录安装步骤](docs/installation.md#opencode-local-directory-installation-verified-with-232)；本仓库不使用原生 `plugin add` 安装。

**Antigravity（Preview）** 克隆预览分支，合入主线后也可克隆 `main`。在仓库根目录执行 `python helixharness/hosts/antigravity/install.py`。进入业务项目新建会话，执行 `/helix-init`。[从 GitHub 安装的完整命令](helixharness/hosts/antigravity/installer.md)

**Qoder：** Qoder 的安装工具只消费插件 ZIP，需要先本地打包再安装。克隆本仓库后，在 `helixharness/` 内运行 `python3 scripts/package_qoder_plugin.py` 生成 `dist/helix-<version>.zip`，在 Qoder **扩展 → 安装本地插件** 面板选择该 ZIP（或让会话调用 `qoder-settings.install_extension`）。安装完成后须新开会话——插件清单、skills、agents 与 hook 都在会话启动时装载。Qoder 没有等价 marketplace CLI，`/helix:update` 声明为 `unsupported`，升级需重装新版 ZIP。打包细节、能力边界与验收清单见 [Qoder 安装说明](helixharness/hosts/qoder/installer.md)。

**OpenCode Stable 支持（macOS、2.3.2）：** 当前源码候选的支持范围与边界见[支持矩阵](docs/opencode-testing.md)。OpenCode 2.2.2、2.3.0 仅有自动化兼容覆盖。

插件注册原生 `helix:<command>` 命令、`helix-<skill>` 方法 Skill 和 `helix-<agent>` 角色。命令、原生 `skill` 工具结果、Skill mention 与原生 Skill 激活均按请求会话绑定仓库目录；会话查询或目录校验失败时阻断未绑定的 Skill 正文。2026-11-20 已在 OpenCode 2.3.2 + DeepSeek 上完成一次合成单仓 Init → Propose → Apply → Archive 真实模型闭环，包含操作者确认和一次受控合同修订；2026-11-23 又完成了 OpenCode 2.3.2 + DeepSeek 的操作者辅助合成双仓 Workspace 与独立 UT 验证；后续已修复 UT 分类校验与原子发布保护，并通过无纠正提醒的真实模型复验。[合成 Workspace 的专项真实模型验证](helixharness/opencode/tests/README.md#recovery-and-auxiliary-workflow-acceptance-2026-11-23)还覆盖了 Apply 与部分 Archive 原生取消后新会话恢复，以及注入原生 context hook 故障后阻断依赖派发。完整生产业务项目、无人干预时的协议遵守与完整 TUI/桌面 UI 验收仍未完成；已覆盖范围见[定向终端 UI 验收](helixharness/opencode/tests/README.md#targeted-terminal-ui-acceptance-2026-11-23)。Workspace Apply 的 `may_delegate` RepoJob 使用 `helix-worker`，需要 `experimental.subagent_depth >= 2`；独立 reviewer 保持只读 leaf。深度不足时阻塞该 RepoJob，不得绕过评审。

OpenCode 适配使用原生工具和会话 Hook，但未提供等价的 SessionStart/Stop/失败/会话结束业务保证。任务跟踪通过 `scripts/task_plan.py` 原子更新同一份 `tasks.md`。统计在明确授权后记录阶段事实和工作流轨迹，不采集原始会话，token 和未观察到的工具次数保持未知。`/helix:update` 对有明确 Git upstream 的干净源码安装执行既有确认协议，锁定 commit 并仅快进；有本地修改、游离版本或包管理安装时不自动更新。Init 合并 `AGENTS.md`，不创建 `.opencode/` settings；插件在原生 write/edit/patch 成功后执行已有项目巡检，shell 修改仍需显式检查。d-d2c 的 Claude skill-scoped Stop/PreToolUse guard 不执行。[OpenCode 显式门禁](helixharness/hosts/opencode/runtime.md) 将新检查点绑定到实际原生会话并校验完成证据，须在文档指定的流程节点主动调用；它不拦截任意停止，也不认证浏览器/MasterGo 的真实性。写入型命令的入口预检观察工具注册和会话移动 API 是否存在；权限仍须实际执行验证，有效委派深度在原生准入前保持未知。

绑定检查与手动更新步骤见 [OpenCode 安装说明](helixharness/hosts/opencode/installer.md)。

根市场会安装 `helixharness/` 插件，不会安装平台。发布前测试或修改插件时，使用[开发者安装（本地源码）](docs/installation.md#developer-installation)。详见[hooks 检查、更新与卸载](docs/installation.md)。

### 2. 完成一个小需求

在要开发的**业务仓库**新开 Agent 会话，Claude Code、Codex、Cursor 与 Qoder 通过宿主原生界面审阅插件 hooks；OpenCode 由插件包注册入口。然后在对话中输入对应宿主的命令。

在 Codex 对话中用 `$helix:…` 调用 Helix 技能。

```text
$helix:init
$helix:propose task-filter ./requirements/task-filter.md --loop
```

Claude Code / OpenCode / Qoder / Pi：

```text
/helix:init
/helix:propose task-filter ./requirements/task-filter.md --loop
```

Cursor / Antigravity：

```text
/helix-init
/helix-propose task-filter ./requirements/task-filter.md --loop
```

Codex 使用 `$helix:<command>`，Claude Code、OpenCode、Qoder 与 Pi 使用 `/helix:<command>`，Cursor 与 Antigravity 使用 `/helix-<command>`。各入口的参数相同。Qoder 的入口由插件的 `hosts/qoder/skills/` 提供。

[任务筛选示例](examples/README.md)提供起始项目、需求和独立验收脚本，可直接跟着操作。`--loop` 串联 Propose → Apply → Archive，遇到需要决策的问题或阻断时暂停，不包含代码发布或部署。

在 Codex 中也可依次调用 `$helix:propose <需求名> <需求或文件路径>`、`$helix:apply <需求名>` 和 `$helix:archive <需求名>`。详见[九个公开命令](docs/user-guide.zh-CN.md#命令参考)。

产品名称为 **HelixHarness**，插件 ID 为 **`helix`**。Codex 中使用 `$helix:status` 查看进度与阻塞，使用 `$helix:config` 查看或修改统计授权和上报地址。其他宿主按上面的前缀调用同名入口。

### 工作流插件

在 HelixHarness 仓库根目录运行一次 `python3 helixharness/scripts/install_cli.py`（Windows 用 `py -3 helixharness/scripts/install_cli.py`），将脚本输出的安装目录加入 `PATH`，并保留这份 HelixHarness。在任意目录运行 `helix workflow` 打开个人配置页，或运行 `helix workflow "/path/to/project"` 打开指定 Git 项目的配置页。 [各系统的安装目录与 PATH 设置](docs/installation.md#workflow-editor-terminal-launcher--工作流编辑器终端入口)

Workspace 的网页需求面板按按钮推进。点击「准备分支并生成方案」，审阅方案后点击「确认并开始实现」，验收结果后点击「确认并归档」。

在 Propose、Apply 或 Archive 前后添加 Skill，保存并启用。每个新建的单仓需求会冻结自己的流程和 Skill 资源。[工作流插件协议](helixharness/reference/workflow-plugins.md)

发行包提供一个基础工作流模板和可选的验收检查插件，支持离线配置和接入自己的本机 Skill。 [配置、验证与后台服务设置](docs/user-guide.zh-CN.md#本地工作流插件)

## 与 Superpowers、OpenSpec 的侧重点

这些项目都在探索如何更好地组织 Agent 研发，能力有所交集。这里对比各自的主要侧重点：

| 项目 | 主要侧重点 |
| --- | --- |
| [Superpowers](https://github.com/obra/superpowers) | 可组合的研发技能与方法，涵盖头脑风暴、计划、TDD、子 Agent 执行和代码评审。 |
| [OpenSpec](https://github.com/Fission-AI/OpenSpec) | 以规范驱动变更，通过 proposal、specs、design、tasks 对齐需求，再推进实现与归档。 |
| **HelixHarness** | 将项目 Harness 约束与可复用知识融入研发闭环，并提供可选平台，持续观测、评测和改进框架本身。 |

相关借鉴与归属说明见[第三方声明](THIRD_PARTY_NOTICES.md)。

## 围绕 HelixHarness 框架的迭代平台

**helixharness-platform 面向修改 HelixHarness 命令、工作流规则、技能和上下文加载策略的框架维护者。** 它将使用证据、受控版本对比和候选改进串起来，为框架迭代提供依据。

| 能力 | 要回答的问题 | 可以查看什么 |
| --- | --- | --- |
| **可观测** | HelixHarness 在实际使用中哪里容易卡住？ | 工作流执行记录、阶段状态、耗时与 Token 用量、返工和证据质量。 |
| **可评测** | 这次修改是否让 HelixHarness 框架变得更好？ | 冻结 Base 与 Candidate，在同一组 Case 下执行，对照结果、回归门禁和执行证据。 |
| **可自进化** | 下一步值得尝试怎样的框架改进？ | 基于证据形成假设，生成隔离的候选修改，冻结后进入实验，由人评审并决定是否采纳。 |

**评测对象是 HelixHarness 框架的版本或修改。** 开发场景用于驱动框架运行，场景中的结果是判断框架行为的证据。这套平台服务于框架自身迭代，不是通用的业务代码生成质量评测服务。

![框架迭代：观测、形成假设、候选修改、对照评测、人工采纳，再持续观测](docs/assets/readme-evolution-zh-CN.png)

### 三个视角看框架迭代

<table>
  <tr>
    <th width="33%">可观测</th>
    <th width="33%">可评测</th>
    <th width="33%">可自进化</th>
  </tr>
  <tr>
    <td><a href="docs/assets/platform-observability.png"><img src="docs/assets/platform-observability.png" alt="合成 Demo：HelixHarness 使用与阶段观测" width="100%"></a></td>
    <td><a href="docs/assets/platform-evaluation.png"><img src="docs/assets/platform-evaluation.png" alt="合成 Demo：框架版本评测与 Mock 结果" width="100%"></a></td>
    <td><a href="docs/assets/platform-evolution.png"><img src="docs/assets/platform-evolution.png" alt="合成 Demo：框架证据闭环与进化总览" width="100%"></a></td>
  </tr>
  <tr>
    <td>定位工作流卡点与资源消耗。</td>
    <td>查看受控的框架版本对比。</td>
    <td>查看证据闭环与进化总览。</td>
  </tr>
</table>

点击任一截图可查看大图。三张图均为真实平台界面，使用**合成演示数据**：评测采用 Mock 执行，自进化页面展示证据闭环与合成证据概览。它们用于展示功能，不代表实际改进收益或真实模型表现。

真实评测需要自己的模型服务和已校准 Case。自进化的假设与候选修改可供审阅，框架修改的采纳与发布由人决定。

### 体验平台 Demo

先下载或克隆源码，再从包含两个子项目的仓库根目录执行：

macOS / Linux（Bash / Zsh）：

```bash
cd helixharness-platform
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[server]"
python -m web_ui.demo --port 7860
```

Windows（PowerShell）：

```powershell
cd helixharness-platform
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[server]"
python -m web_ui.demo --port 7860
```

如果使用 Windows CMD，将 PowerShell 的激活命令替换为 `.venv\Scripts\activate.bat`，其余 Windows 命令相同。

打开 [localhost:7860](http://127.0.0.1:7860)。Demo 从随附的合成源码示例生成 Case、Mock Run 和遥测数据，默认在临时目录中生成各模块独立的运行数据库，并关闭后台自进化和模型分析。生成的数据库、验收测试 Run 和候选工作区不随源码或 wheel 分发。内置 Demo 默认不生成进化假设；上方自进化截图展示尚未生成假设和候选的总览页面。

## 仓库结构

| 目录 | 职责 |
| --- | --- |
| [`helixharness/`](helixharness/README.md) | Agent 插件、命令、宿主适配与运行时测试 |
| [`helixharness-platform/`](helixharness-platform/README.md) | 面向 HelixHarness 框架的可选观测、评测与自进化平台 |
| [`examples/`](examples/README.md) | 可复现的起始项目及可观察的验收要求 |
| [`docs/`](docs/user-guide.zh-CN.md) | 配置、工作流、故障排查与验证边界 |

做版本评测时，将平台指向源码 Git 仓库或其内部目录。平台会从每个冻结提交中独立定位插件，支持独立、组合及多层嵌套布局；存在多个插件副本时需显式指定相对 Git 根目录的路径，无需再初始化嵌套仓库。详见[评测配置](docs/user-guide.zh-CN.md#版本评测)。

## 数据与反馈

统计需要用户明确开启。异步上报和可选反馈功能**默认没有平台地址**；未配置目的地时保留入口，但不能发送反馈。配置地址不等于同意发送，每次反馈内容和实际目的地仍需授权。

公开发布后，普通社区问题直接提交到 [GitHub Issues](https://github.com/didi/helixharness/issues)，不需要先部署平台。漏洞按[安全政策](SECURITY.md)私密报告。详见[数据与反馈说明](docs/user-guide.zh-CN.md#问题反馈)。

## 路线图

接下来计划围绕两个方向，让更多团队按自己的研发方式使用 HelixHarness：

- **支持更多 Coding Agent**：在 Codex、Claude Code、Cursor、[OpenCode（macOS Stable）](docs/opencode-testing.md)、[Qoder](helixharness/hosts/qoder/installer.md) 与 Pi 的基础上继续扩展宿主适配，让团队能在更多熟悉的工具中使用 HelixHarness。
- **扩展阶段编排**：计划支持调整核心研发阶段的顺序。当前版本已支持在三个核心阶段前后添加本机 Skill。

以上为规划方向。当前源码支持 Codex、Claude Code、Cursor 和 Pi，另提供 [OpenCode macOS Stable 支持](docs/opencode-testing.md) 与 [Qoder 本地 ZIP 安装](helixharness/hosts/qoder/installer.md)，采用 Propose → Apply → Archive 工作流。Cursor 原生客户端验收与自动化合同测试分别记录。欢迎通过[贡献指南](CONTRIBUTING.md)分享具体使用场景，帮助完善这些方向。

## 文档与贡献

- [安装与更新](docs/installation.md)
- [完整中文指南](docs/user-guide.zh-CN.md) · [English guide](docs/user-guide.md)
- [开发与贡献](CONTRIBUTING.md) · [社区行为准则](CODE_OF_CONDUCT.md)

源码版本：**HelixHarness 1.2.3 · helixharness-platform 1.0.0**。源码中的版本号不代表 GitHub 仓库或 Release 已公开发布。

## 开源协议

采用 [Apache License 2.0](LICENSE)。版权和第三方组件声明见 [NOTICE](NOTICE) 与[第三方声明](THIRD_PARTY_NOTICES.md)。
