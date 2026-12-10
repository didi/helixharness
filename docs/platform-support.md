# macOS and Windows / macOS 与 Windows

HelixHarness targets Python 3.10+ on macOS, native Windows and Linux. Install Git and a plugin-capable host. Windows does not require WSL. Use a normal user account and a local filesystem supporting atomic file replacement and hard links (NTFS on Windows).

HelixHarness 面向 macOS、原生 Windows 与 Linux，要求 Python 3.10+、Git 和支持插件的宿主。Windows 无需 WSL；使用普通用户和支持原子文件替换、硬链接的本地文件系统（Windows 使用 NTFS）。

| Component / 组件 | macOS / Linux | Windows |
| --- | --- | --- |
| Codex plugin / 插件 | POSIX preflight and hooks | PowerShell preflight; Codex `commandWindows` hooks |
| Claude Code plugin / 插件 | Bash hooks | Git for Windows Bash; set `CLAUDE_CODE_GIT_BASH_PATH` if auto-discovery fails |
| Cursor plugin / 插件 | POSIX entrypoints; native acceptance on macOS, managed Local updates on macOS/Linux / POSIX 入口；macOS 实机验收，macOS/Linux 托管 Local 更新 | Outside this release's verified scope / 不在本期已验证范围 |
| [Antigravity (Preview)](../helixharness/hosts/antigravity/installer.md) | macOS: interactive CLI and desktop App each completed a single-repo Propose → Apply → Archive run with two independent reviewers and black-box acceptance / macOS 交互式 CLI、桌面 App 分别完成单仓全流程、双轴独立评审和黑盒验收 | Native acceptance pending / 待 Windows 实机验收 |
| Qoder plugin / 插件 | Plugin ZIP installed by the App; POSIX `sh` SessionStart hook; native acceptance on macOS / 由 App 安装插件 ZIP；POSIX `sh` SessionStart hook；macOS 实机验收 | Host Kit contract tests run in the CI matrix; no native Windows acceptance yet, and only the POSIX hook launcher exists / Host Kit 契约测试已进入 CI 矩阵；尚未完成 Windows 实机验收，且仅有 POSIX hook 启动器 |
| Pi Coding Agent 1.7.0 | Stable on macOS. Native local install, command completion and Status verified. Linux uses the POSIX runtime and awaits native acceptance. / macOS 正式支持，已验证本地安装、命令补全和 Status。Linux 使用 POSIX 运行时，待实机验收。 | PowerShell preflight and Git for Windows Bash. Interactive terminal and real-model workflows await native acceptance. / 使用 PowerShell 预检和 Git for Windows Bash。交互终端和真实模型工作流待实机验收。 |
| Project linters / 项目检查 | Python scripts | Same Python scripts; legacy `.sh` scripts require Git Bash |
| Platform Web, Demo, eval / 平台 | Python service | Same Python service, PowerShell environment syntax |
| Scheduled usage sync / 定时同步 | crontab | Task Scheduler, current user logged in; cron matching in Python |
| Bench workers / 评测 Worker | Process groups | Windows Job Objects; no `killpg` dependency |
| Candidate / 候选生成 | Ordinary user: Codex sandbox | Ordinary user: Codex sandbox |
| Optional root user isolation / 可选 root 隔离 | Linux `setpriv` only | Leave `HELIXHARNESS_PLATFORM_EVOLUTION_EXECUTION_USER` unset; do not configure Linux user isolation |
| D2C browser helpers / 浏览器工具 | Node and Chrome/Edge | Node and Chrome/Edge; native executable discovery |

The host controls hook trust and execution. Codex must support `commandWindows`; Claude Code must support Bash hooks (`shell: "bash"`). Review changed hooks after updating and start a new session. Merely seeing commands in the menu does not verify hooks. Generated project hook commands bind the current interpreter and the plugin paths. Qoder's Host Kit declares a shape-based stale-binding policy, so re-running Init lets `project_hooks_cli.py merge` recognize our own earlier handlers by their `--linter` flag and script path regardless of version-directory or path-spelling changes and collapse duplicates automatically. Recognition is strict: the command must be our canonical `<python> -X utf8 <script> --repo-root <dir> --linter <known name>` shape with no other arguments, so a handler carrying extra arguments is treated as team-modified, preserved verbatim with a `Preserved user-modified linter handler` warning, and the canonical handler is appended alongside it. Its `check` reports remaining drift as warnings unless `--strict` is set. Hosts without that declaration (Codex, Claude Code, Cursor, openCode) still match on the exact arguments, so after a version-directory or path-spelling change they keep the stale entry and append a new one: re-run Init in existing projects and then delete entries that still point at a removed version directory. User-owned hooks are never touched.

Cursor follows the same Python 3.10+ requirement and uses `/helix-xxx` entries. Its desktop acceptance and update limits are recorded in the [Cursor support report](cursor-testing.md); the shared Windows runtime does not extend that host's native acceptance.

Cursor 同样要求 Python 3.10+，使用 `/helix-xxx` 入口。桌面验收与更新边界见 [Cursor 支持报告](cursor-testing.md)；共享运行时的 Windows 支持不扩大该宿主的原生验收范围。

Pi exposes nine native `/helix:xxx` commands. Methods load through `helix_skill`. Telemetry covers consented stage facts. Native token and tool totals, session-end telemetry cleanup, automatic Helix updates and full D2C are unavailable. When Pi and another host report telemetry under the same OS account, pending reports from the other host can be lost. Use separate OS accounts if both must report. See [Pi installation](../helixharness/hosts/pi/installer.md).

Pi 提供九个原生 `/helix:xxx` 命令，通过 `helix_skill` 加载方法。授权统计仅记录阶段事实。原生 token 和工具调用总数、退出统计清理、自动 Helix 更新和完整 D2C 尚不支持。在同一系统账户混用 Pi 和其他宿主的统计时，Pi 可能导致其他宿主尚未上报的记录丢失。需要两边都上报时，请使用不同的系统账户。详见 [Pi 安装说明](../helixharness/hosts/pi/installer.md)。

宿主负责 Hook 信任与执行。Codex 需要支持 `commandWindows`，Claude Code 需要支持 Bash Hook。升级后审阅变更的 Hook 并新开会话；菜单中可见命令不等于 Hook 已执行。生成的项目 Hook 会绑定当前解释器与插件路径。Qoder 的 Host Kit 声明了基于形状的陈旧绑定策略，重跑 `/helix:init` 时由 `project_hooks_cli.py merge` 按 `--linter` 参数与脚本路径识别本插件早先写入的检查命令，无论版本目录或路径写法怎么变都会自动收敛重复条目。认领是严格的：命令必须是 `<python> -X utf8 <脚本> --repo-root <目录> --linter <已知名称>` 且没有其它参数；带额外参数的 handler 视为团队改动，原样保留并返回 `Preserved user-modified linter handler` 告警，同时另外补齐规范 handler。其 `check` 默认把残留差异报为 warning，加 `--strict` 才判为失败。未声明该策略的宿主（Codex、Claude Code、Cursor、openCode）仍按完整参数相等识别，换了版本目录或换一种路径写法（macOS 上 `/tmp` 与 `/private/tmp` 即是如此）会保留旧条目并追加新条目，需要重跑 Init 后手动删掉仍指向已删除版本目录的条目。用户自己的其他 Hook 不受影响。

## Preflight / 预检

Run from the source plugin directory (`helixharness/`). For an installed plugin, use the exact plugin root bound by the current host.

macOS / Linux / Git Bash:

```sh
sh scripts/runtime_preflight.sh check
sh scripts/runtime_preflight.sh exec scripts/host_runtime_cli.py resolve --platform codex
```

Windows PowerShell 5.1 or 7:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\runtime_preflight.ps1 check
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\runtime_preflight.ps1 exec .\scripts\host_runtime_cli.py resolve --platform codex
```

On macOS, Linux and Git Bash, the launcher scans absolute PATH directories for Python 3.10+, including versioned binaries such as `python3.11`. macOS also checks standard Apple Silicon and Intel Homebrew paths. Native Windows probes `python.exe`, `python3.exe`, then `py.exe -3` and skips WindowsApps aliases. Use the matching launcher's `exec` action or the returned executable and arguments for subsequent plugin calls. Checks and hooks run without changing PATH or installing dependencies.

macOS、Linux 和 Git Bash 的启动器按 PATH 中的绝对目录查找 Python 3.10+，支持 `python3.11` 等版本化命令。macOS 还检查 Apple Silicon 和 Intel 的标准 Homebrew 路径。原生 Windows 依次探测 `python.exe`、`python3.exe`、`py.exe -3`，跳过 WindowsApps 占位别名。后续插件调用使用对应启动器的 `exec`，或预检返回的解释器和参数。预检和 Hook 无需修改 PATH 或安装依赖。

## Verification / 验证

From the plugin directory:

```text
python scripts/run_tests.py
python scripts/codex_skill_projection.py --check
```

From the platform directory:

```text
python -m pip install -e ".[server,dev]"
python -m pytest -q
python -m ruff check web_ui eval bench evolution tests
```

The CI matrix runs these on macOS, Windows and Linux with Python 3.10 and 3.12. Native Windows tests cover PowerShell argv/stdin/UTF-8 and exit codes, lifecycle startup, snapshot read/finish, concurrent initialization, and Job Object descendant cleanup. POSIX signal assertions are run only on POSIX; they are not evidence of Windows behavior.

CI 配置提供三平台回归门禁；只有对应任务实际通过才算该平台验证通过。本地 macOS 的通过结果不能代替 Windows 实机结果。宿主自动触发 Hook、真实模型评测、用户项目构建工具和浏览器操作仍需在目标环境完成验收；测试不会调用付费模型或发布、部署服务。

Issue coverage: #18 (snapshot bytes and read-only cleanup), #19 (exclusive publication of a complete owner marker), #20 (PowerShell bootstrap, interpreter selection, lifecycle hooks and portable project linters). PR #21 addresses the first of these; this change does not merge or close the upstream PR/issues.

Windows 定时同步在页面中安装后由任务计划程序每分钟检查已保存的 cron，只有到期且启用时才同步。支持五字段 cron 和 `@hourly` / `@daily` 等时间别名，不支持 `@reboot`；用户退出登录时不运行，也不补跑关机期间的每个时间点。安装结果通过任务 XML 回读确认；失败时不把配置标记为已启用。
