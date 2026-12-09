# Pi 工作流跳转 / Pi workflow transitions

`workflow_transition=emulated`。`/helix:propose ... --loop` 消费公共 Router 返回的唯一工作流正文，顺序仍为 Propose → Apply → Archive。`helix_runtime` 执行本安装的 Router 与状态脚本，参数保留用户原义和当前仓库绑定。

Pi follows the shared routed workflow. The adapter supplies context and tools; it does not duplicate workflows or mark transitions successful merely because a command was accepted.

每个节点必须读取完整正文，完成该阶段的用户确认、独立评审、测试和工件门禁后才能转下一阶段。`helix_ask` 的取消或 input_required 是等待/阻断，不能解释为继续。子任务 AFK 问题由父流程处理。

Tasks 通过 `scripts/task_plan.py` 更新原有 `tasks.md`。取消后重新进入时按公共工件恢复，不复用旧会话身份、失效 job handle 或已过期授权。Workspace 根与子仓各自绑定实际 cwd；根级 BugFix 不支持，单仓 BugFix 仍只适用于未归档需求。

Use canonical `tasks.md` for progress and existing artifacts for recovery. User questions, cancellation, independent review and verification gates retain their original meaning. Workspace jobs bind actual child repositories; workspace-root BugFix remains unsupported.

真实模型工作流的完成状态以本次工件为准。Workspace 嵌套评审与取消恢复分别检查子仓评审记录和恢复后的阶段状态。
