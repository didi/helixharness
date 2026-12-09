# Pi 安装与验收 / Pi installation and acceptance

HelixHarness 正式支持 macOS 上的 Pi Coding Agent 1.7.0，通过专用本地包提供九个原生 `/helix:xxx` 命令。已在 macOS 验证安装、补全和只读 Status。Linux 使用 POSIX 入口，尚待实机验收。Windows 使用 PowerShell 和 Git for Windows Bash，交互终端与真实模型工作流仍待实机验收。

HelixHarness supports Pi Coding Agent 1.7.0 on macOS. Build the dedicated local package from source. Native installation, completion and read-only Status have been verified on macOS. Linux uses the POSIX entrypoint and awaits native acceptance. Windows terminal interaction and real-model workflows also await native acceptance.

## 安装 / Install

要求 Pi 1.7.0、符合其要求的 Node.js、Python 3.10+ 和 Git。先准备 Pi 正常工作的模型配置；Status 本身不调用模型。以下示例从源码的 `helixharness/` 子目录执行，Python 示例使用 3.12；替换绝对路径，构建目标必须是尚不存在且位于源码之外的目录：

```sh
python3.12 hosts/pi/build_package.py --output /absolute/path/to/helixharness-pi-bundle
pi install /absolute/path/to/helixharness-pi-bundle
```

### Windows PowerShell

从源码的 `helixharness` 子目录运行。安装 Git for Windows 和 Python 3.10+，为包选择持久保存的新目录。若只安装了 `python.exe`，将 `py -3` 换成 `python`。 / From the source `helixharness` directory, build into a new permanent directory. Use `python` if the Windows Python launcher is unavailable.

```powershell
$bundle = Join-Path $env:LOCALAPPDATA 'HelixHarness\pi-bundle'
py -3 .\hosts\pi\build_package.py --output $bundle
if ($LASTEXITCODE -eq 0) { pi install "$bundle" }
```

预检由 Windows PowerShell 执行。Pi 的项目构建和测试命令使用 Git for Windows Bash。 / Windows PowerShell runs the preflight. Install Git for Windows Bash for Pi's project build and test commands.

### 项目安装 / Project scope

只希望当前项目启用时，在业务仓库目录改用下面一条安装命令，不要同时重复安装两个作用域：

```sh
pi install -l /absolute/path/to/helixharness-pi-bundle
```

Pi 直接加载本地包目录，不复制它；请保留该目录。`-l` 将声明写入项目 `.pi/settings.json`，加载前按 Pi 提示作真实信任决定。个人安装写入 Pi 的个人配置。新开交互会话或执行 `/reload`，再输入 `/helix:` 选择 `/helix:status`。[Pi 包文档](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/packages.md)说明本地来源与作用域。

Build outside the source tree, then use `pi install` for personal scope or `pi install -l` from the application repository for project scope. Keep the local bundle directory, approve project trust when requested, and start a new session or `/reload`. The bundle is independent of the development checkout and other host caches.

## 验收 / Acceptance

- 输入 `/helix` 和 `/helix:`，选择 `/helix:status`；检查实际插件根、preflight 与只读结果。 / Check prefix completion and selected-command execution.
- 用空仓与有需求的合成仓验证参数、引号、状态、重载和来源一致性；Status 不改业务文件、不启动模型或统计。 / Cover empty/populated states, arguments and reload.
- 其他八个入口加载共享命令合同。可用真实模型验证 Propose → Apply → Archive、Workspace 或 UT 产生的工件和评审结果。 / For model-driven workflows, check the artifacts and review results produced by Propose → Apply → Archive, Workspace or UT.
- 原生 Skill 自动发现、token/工具总数统计、session-end 统计清理、自动 Helix 升级和完整 D2C 视觉/完成链不支持。方法通过 `helix_skill` 加载；阶段事实统计按授权使用。 / Methods are tool-loaded; telemetry is stage-only.

### 多宿主统计 / Reporting from multiple hosts

在同一系统账户混用 Pi 和其他宿主的统计时，Pi 可能导致其他宿主尚未上报的记录丢失。需要两边都上报时，请使用不同的系统账户。仅使用 Pi 时不会触发此共存问题。

When Pi and another host report telemetry under the same OS account, pending reports from the other host can be lost. Use separate OS accounts if both must report. Pi-only use does not trigger this issue.

## 更新与卸载 / Update and remove

`/helix:update` 可以报告版本与不支持原因，但不自动安装、不创建或消费升级授权。当前本地目录方案由操作者从已选定源码重新构建到新目录，再用相同作用域移除旧声明、安装新包；保留旧目录可用于显式回退：

```sh
pi remove /absolute/path/to/old-helixharness-pi-bundle
pi install /absolute/path/to/new-helixharness-pi-bundle
```

项目作用域的两条命令都加 `-l`。重载后重新执行 Status 核对实际来源。卸载只执行相应 remove，不删除业务知识、需求或代码。该流程不修改 Claude Code、Codex 或 Cursor 的安装。

Rebuild a new local bundle and replace only its exact source declaration at the same scope. Reload and verify the selected root. Remove only this package; project artifacts and other hosts remain intact.

Pi 原生 `pi update <source>` / `pi update --extensions` 用于包管理更新；裸 `pi update` 更新 Pi 自身，不是 Helix。本地目录不会因此拉取新的 Helix 源码。见 [Pi CLI](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/cli.md#package-commands)。
