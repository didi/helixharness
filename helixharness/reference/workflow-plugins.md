# 单仓工作流插件

在含有本指南的插件目录（含 `scripts/`）运行一次 `python3 scripts/install_cli.py`（Windows 用 `py -3 scripts/install_cli.py`），将脚本输出的安装目录加入 `PATH`，并保留这份 HelixHarness。在任意目录运行 `helix workflow` 打开个人配置页，或运行 `helix workflow "/path/to/project"` 打开指定 Git 项目的配置页。

从基础模板创建工作流，关联本地 Skill，指定入口、输入和输出要求，将它放在 Propose、Apply 或 Archive 的前后，然后保存并启用。同一仓库的 worktree 共享项目设置，各自保存执行记录。编辑器的“执行记录”可查看各节点和尝试。

新需求在 Propose 时选定方案，冻结阶段正文、Skill 资源及绑定。后续阶段按冻结方案判断本阶段的插件和必要依赖。走原生流程的需求在 Apply 和 Archive 沿用标准正文，无需查询当前插件配置。改动方案只对后续需求生效。项目可继承个人配置，也可独立使用原生流程。发行包内置一个基础模板和可选的验收标准检查插件。配置与执行均在本机完成。

## 从基础模板添加插件

1. 在「工作流」中新增方案，选择基础研发流程，填写名称及适用范围。
2. 在「插件库」中可以使用随包的验收标准检查，也可以通过「接入自己的 Skill」选择自己机器上的目录，指定入口（默认 `SKILL.md`）并勾选适用位置。
3. 编辑工作流，在需求确认、实现与验证、归档任一阶段之前或之后添加独立节点，选择插件，配置输入、必需或可选、自动或手动触发以及产物要求。归档后的插件只能读取。
4. 保存并使用，启动一个新需求，在「执行记录」检查各节点的回执与产物。已保存的方案可以复制、停用或重新启用。

工作流插件控制器与编辑器改编自 OpenHarness，见[第三方声明](../THIRD_PARTY_NOTICES.md#openharness-workflow-plugins)。

## 验证与关闭配置页

「快速验证」检查已保存方案的流程结构、依赖、Skill 文件和输入路径。检查通过后，选择试跑 Agent 并复制指令。Codex、Claude Code、OpenCode 使用 `/helix:propose`，Cursor 使用 `/helix-propose`，Qoder 调用 `helix:propose` Skill。在所选 Agent 的对话中粘贴指令，在独立测试副本中执行，再到「执行记录」查看实际结果。

在「偏好设置 → 后台服务」选择「保持运行」（默认），或选择空闲 5、30、60 分钟后关闭，并点「保存设置」。服务根据各打开页面中的实际操作计算空闲时间，最后 60 秒显示倒计时，点「继续使用」可重新计时。有未保存修改或页面正在处理任务时会暂缓关闭。也可点「关闭后台服务」并确认；已保存的方案与执行记录保留，运行 `helix workflow` 即可再打开。

## 执行阶段

Router 的 `plugin_execution` 针对当前阶段。`native` 走标准正文。`enabled` 使用返回的冻结正文绝对路径，执行其中的 before-core 和 after-core。普通工作流资源仍从绑定的 plugin_root 读取。归档后的恢复入口只运行 after-core archive。Workspace Coordinator 不启动工作区级插件。

以下命令前缀为 `{helix_python} "{plugin_root}/scripts/workflow_plugins_cli.py" --repo-root "{repo_root}"`。保留需求、宿主、绑定及尝试标识。按返回值处理阶段边界。

- `ready=true` 后才继续业务步骤。读取返回的 `supplemental_context` 及其声明的输入材料，将影响本阶段的结论记入相应工件。
- `action=execute_skill` 时读取 `request_file`、冻结的 `entry_file`、`inputs_file`、`output_schema_file` 和列出的材料。当前 Agent 依照入口、宿主授权与请求所列能力执行。关联文件从 `resource_root` 读取，临时文件写入 `working_directory`。
- 按 `result_schema_file` 与 `result_template_file`，将真实检查结果和产物路径写入指定的 `result_file`。依赖缺失或结果未知时按实际状态填写。执行 `submit-result --feature "{feature}" --binding "{binding_id}" --attempt "{attempt_id}" --request-id "{request_id}" --file "{result_file}"` 后，重新调用产生本次交接的同一个边界。
- `configure_plugin` 表示缺少参数，按回执列出的参数和指引补齐后重新检查。`resume_plugin_boundary` 返回需恢复的原位置。已失效的结果按返回的 `retry_args` 显式重试，保留原始尝试。
- `assess_relevance` 时按 `reference/review-impact.md` 核查评审后变化并重跑原边界。全部无关且门禁通过时沿用原评审。`action=review` 表示仍有影响当前需求的变化，返回 Apply 完成验证和双轴评审后恢复边界。
- `revalidate_core` 时读取补验请求，按其中要求用 `verification-run` 重跑真实测试、重新完成双轴评审并封存 Evidence。执行 `revalidation-status`，通过后返回原边界。
- 手动节点由用户触发。用 `next-steps --feature "{feature}" --host "{current_platform}"` 查看可执行项，再按选择执行 `run-plugin`。每次向用户展示实际完成状态、阻塞项和所需输入。归档后节点为只读，恢复它们时保留已有归档和提交决定。
