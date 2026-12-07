# Antigravity CLI / App 运行时

插件入口位于 `hosts/antigravity/skills/helix-{command}/SKILL.md`。从宿主给出的实际 Skill **目录**向上四级得到安装根。保持用户项目为工作目录，资源路径以安装根为准。若客户端未给出 Skill 路径，从 `agy plugin list --json` 读取唯一启用的 `helix` 安装项，再核对入口的实际文件；来源冲突时停止。

1. 读取安装根的 `reference/runtime-preflight.md` 并运行其中的原生启动器 `check`。依赖就绪后，通过同一启动器的 `exec` 运行 `"{plugin_root}/scripts/host_runtime_cli.py" resolve --platform antigravity --expected-plugin-root "{plugin_root}"`。
2. 核验 `status=resolved`、host_id、plugin_root 和 host_manifest。完整读取返回的 `resolved_resources.command_projection`，核对本入口与公共命令文件。来源或资源不匹配时返回 `BLOCKED:helixharness_host_contract_invalid`。
3. 后续调用插件脚本时，将已验证的绝对根作为该进程的 `HELIXHARNESS_BOUND_PLUGIN_ROOT`，并使用 `HELIXHARNESS_PLATFORM=antigravity`；子任务继承相同绑定。
4. 完整读取 `reference/workflow-projection-protocol.md`、`reference/host-runtime-protocol.md` 和公共命令要求的资源。长文件分段读完。命令示例中的逻辑名 `/helix:xxx` 在本宿主显示为 `/helix-xxx`。

单仓工作流启用插件时，阶段正文中的 `{current_platform}` 取 `antigravity`。控制器返回 `execute_skill` 时，按该请求的 `entry_file` 读取本次冻结的 Skill，在当前会话执行，并按请求提交结果。

| 逻辑动作 | 宿主操作 |
| --- | --- |
| `read_file` / `edit_file` | 使用会话中的文件读取及编辑工具，限定到实际授权的路径。 |
| `run_command` | 使用终端工具并取得真实退出码。 |
| `invoke_skill` | 从已验证安装根完整读取并执行 `skills/{name}/SKILL.md`，包括超出原生 Skill 预览长度的内容。 |
| `spawn_job` / `wait_job` | 按 resolved_resources.subagent_protocol 派发并等待真实终态。 |
| `ask_user` | 使用宿主提问，或在对话中列出选项并等待回答。 |
| `update_plan` | 按公共命令更新项目中的 tasks.md，宿主步骤显示仅作辅助。 |
| `stage_finish` | 用工作流的实际产物和门禁确认阶段终态。 |
| `project_entry` / `project_hooks` | 合并 AGENTS.md。本 Kit 的 settings_file 为 null，验证时显式运行项目检查。 |
