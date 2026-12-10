# Pi 宿主运行时 / Pi runtime

Pi Coding Agent 1.7.0 注册九个原生命令：`/helix:init`、`/helix:propose`、`/helix:apply`、`/helix:archive`、`/helix:ut`、`/helix:bug-fix`、`/helix:update`、`/helix:status`、`/helix:config`。参数和业务门禁继续以本安装的 `commands/`、`workflows/`、`skills/`、`agents/` 为唯一合同。入口可见不等于工作流已完成实机验收。

The Pi extension registers nine native `/helix:xxx` commands. Canonical arguments, workflows and completion gates remain shared with the other hosts. Native Status acceptance does not establish real-model workflow acceptance.

## 来源与身份 / Source and identity

实际加载的扩展绑定唯一插件根目录；资源必须存在并在规范化根目录内。缺失、越界或来源冲突时停止，不扫描其他安装或旧缓存补齐。每次命令和工具调用从原生 Pi 上下文读取当前 cwd 与 session id；切换、分叉或重载后重新绑定。不从历史对话或认证文件推断身份，不通过进程全局可变环境在会话之间共享身份。

The loaded extension is the installation authority. Canonical resources and the current native session/cwd must resolve before execution. Missing or conflicting bindings fail closed. This adapter does not alter Claude Code, Codex or Cursor installations or settings.

## 工具映射 / Tool mapping

| 工具 / Tool | 合同 / Contract |
| --- | --- |
| `helix_runtime` | 以 argv 调用本包 `scripts/*.py`，使用正式 preflight 解析的 Python 和当前会话绑定；拒绝其他平台或仓库参数。 / Runs bundled Python scripts with verified Python and native session binding; rejects foreign host/repository arguments. |
| `helix_skill` | 加载本安装的 TDD、code-review、feedback 方法正文；不是 Pi 原生 Skill 目录自动发现。D2C 两个方法受控返回 unsupported。 / Loads canonical methods; no native Skill directory projection. D2C methods return unsupported. |
| `helix_ask` | 原生选择或文本输入；取消不是同意。非交互或 AFK 子任务返回待父流程处理的问题。 / Explicit decisions; cancellation is not approval, and AFK questions return to the parent. |
| `helix_job` | `prepare` 准备本会话临时目录，`spawn` 创建独立 Pi RPC 子会话，`wait` 有限等待，`cancel` 取消；等待到期仍为 running。 / Prepares session-local temporary paths and owns real RPC jobs with bounded waits and explicit terminal states. |
| `helix_readonly_shell` | 只读 reviewer 的固定 Git 查询，不接受任意 shell。 / Fixed read-only Git operations for reviewers. |

Python 3.10+ 与 Git 预检不可省略。任务计划使用 `scripts/task_plan.py` 原子更新公共 `tasks.md`，不另造 Pi 专用任务账本。项目 `settings_file=null`，Init 合并 `AGENTS.md`，不写其他宿主设置。

Windows 通过公共 PowerShell 预检确认 Python 和 Git，再按回执中的解释器和参数运行 Python；项目 Shell 使用 Git for Windows Bash。Windows uses the shared PowerShell preflight and passes the verified Python executable and arguments directly to the runtime. Project shell commands use Git for Windows Bash.

Python 3.10+ and Git preflight remain mandatory. Plans use canonical `tasks.md`; Init merges `AGENTS.md` without generating host settings hooks.

公共合同中的 Python CLI 示例在 Pi 映射为 `helix_runtime`：`script` 是本安装内的相对路径 `scripts/xxx.py`，不能只传 basename、绝对路径或 shell 命令；`args` 是独立字符串参数数组，不拼接 shell 引号。调用前将下列占位符替换为当前绑定的实际值：

Canonical Python CLI examples map to `helix_runtime` on Pi. Use an installation-relative `scripts/xxx.py` path and an argv array, not a basename, absolute path or shell command. Replace placeholders with the current bound values before calling:

```json
{
  "script": "scripts/task_plan.py",
  "args": ["--repo-root", "{repo_root}", "--feature", "{feature}", "show"]
}
```

此示例是 `helix_runtime` 的参数对象，不是 Bash 内容。UT 原子发布的具体参数见 [Pi UT](ut.md)。收到范围或参数拒绝时，按合同修正输入或交回父流程，不换 Bash 绕过。编译和测试等项目命令仍使用原生 Bash，并保留实际命令退出码：不要只用 `command | tail` 的管道退出码判定成功；可将输出重定向到本任务日志，保存原命令退出码，再读取日志并返回该退出码。

The object above is tool input, not shell text. See [Pi UT](ut.md) for atomic publication calls. A scope rejection requires a valid input or parent action, never a Bash bypass. Project build/test commands still use Bash; capture the build's exit code before reading its log, rather than treating the exit code of `command | tail` as proof of success.

## Status 与写入检查 / Status and checks

`/helix:status` 确定性执行正式 preflight 与 `scripts/project_status.py`，显示只读结果，不发起模型轮次、阶段统计或更新安装。其他命令将完整公共入口与 Host Context 交给模型，必须继续读取 Router 指定的唯一工作流正文；命令投递成功不等于业务完成。

原生 `write`/`edit` 成功后执行已有 invariant/spec-sync 检查，共享 5 秒上限；失败或超时作为工具结果告警，已写入内容保留。Shell 修改须显式检查，完成阶段仍须实际执行合同要求的全部验证。

Status is deterministic and does not start a model turn. Other commands load the canonical contract for the model. Successful native writes/edits trigger existing project checks with a shared five-second deadline; warnings retain the edit and do not waive final verification. Shell mutations require explicit checks.

## 边界 / Limits

Pi 提供受授权的阶段事实统计，不提供原生 token、工具次数或退出时统计清理。自动 Helix 升级、完整 D2C 视觉链不支持；Windows 交互终端与 Windows 真实模型工作流仍待实机验收，其他 Pi 版本须独立验证。目录守卫与只读工具限制不是操作系统沙箱；writer 的 shell 仍受公共 ownership 合同约束。详见 [子代理](subagent.md)、[生命周期](lifecycle.md)、[安装](installer.md)。

Stage facts are available with consent; native usage totals and exit-time telemetry cleanup are unavailable. Automatic Helix updates and the complete D2C visual chain are unsupported. Interactive terminal and real-model workflow acceptance on Windows remain pending. Scope checks are not an OS sandbox.
