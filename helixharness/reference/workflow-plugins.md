# 单仓工作流插件

通过 `/helix:config --workflow` 打开本机编辑器，选择个人全局或当前项目。从基础模板创建工作流，关联本地 Skill，指定入口、输入和输出要求，将它放在 Propose、Apply 或 Archive 的前后，然后保存并启用。同一仓库的 worktree 共享项目设置，各自保存执行记录。编辑器的“执行记录”可查看各节点和尝试。

新需求首次进入 Router 时选定方案，冻结阶段正文、Skill 资源及绑定。改动方案只对后续需求生效。项目可继承个人配置，也可独立使用原生流程。可选的远程目录由用户提供兼容服务的 HTTPS origin，本机开发服务支持回环 HTTP。公共发行包提供基础模板和通用 Skill 协议。

## 执行阶段

Router 的 `plugin_execution` 针对当前阶段。`native` 走标准正文。`enabled` 使用返回的冻结正文绝对路径，执行其中的 before-core 和 after-core。普通工作流资源仍从绑定的 plugin_root 读取。归档后的恢复入口只运行 after-core archive。Workspace Coordinator 不启动工作区级插件。

以下命令前缀为 `{helix_python} "{plugin_root}/scripts/workflow_plugins_cli.py" --repo-root "{repo_root}"`。保留需求、宿主、绑定及尝试标识。按返回值处理阶段边界。

- `ready=true` 后才继续业务步骤。读取返回的 `supplemental_context` 及其声明的输入材料，将影响本阶段的结论记入相应工件。
- `action=execute_skill` 时读取 `request_file`、冻结的 `entry_file`、`inputs_file`、`output_schema_file` 和列出的材料。当前 Agent 依照入口、宿主授权与请求所列能力执行。关联文件从 `resource_root` 读取，临时文件写入 `working_directory`。
- 按 `result_schema_file` 与 `result_template_file`，将真实检查结果和产物路径写入指定的 `result_file`。依赖缺失或结果未知时按实际状态填写。执行 `submit-result --feature "{feature}" --binding "{binding_id}" --attempt "{attempt_id}" --request-id "{request_id}" --file "{result_file}"` 后，重新调用产生本次交接的同一个边界。
- `configure_plugin` 表示缺少参数，按回执列出的参数和指引补齐后重新检查。`resume_plugin_boundary` 返回需恢复的原位置。已失效的结果按返回的 `retry_args` 显式重试，保留原始尝试。
- `revalidate_core` 时读取补验请求，按其中要求用 `verification-run` 重跑真实测试、重新完成双轴评审并封存 Evidence。执行 `revalidation-status`，通过后返回原边界。
- 手动节点由用户触发。用 `next-steps --feature "{feature}" --host "{current_platform}"` 查看可执行项，再按选择执行 `run-plugin`。每次向用户展示实际完成状态、阻塞项和所需输入。归档后节点为只读，恢复它们时保留已有归档和提交决定。
