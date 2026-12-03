# Pi 生命周期 / Pi lifecycle

原生命令回调与 `before_agent_start` 为当前调用绑定插件来源、实际仓库和 Pi session id。`session_start=emulated` 不代表其他宿主的 SessionStart shell Hook；Pi 的停止、idle、进程退出和会话切换均不能自动完成 Helix 阶段。

Native command callbacks and agent-start context bind the current installation and session. Host idle/stop/exit events never substitute for workflow completion gates.

## 统计 / Telemetry

`telemetry=emulated` 仅提供阶段事实。继续使用 [公共统计协议](../shared/telemetry.md)：明确授权后调用 start/finish，归属本次真实会话与仓库，保持幂等、去重、授权范围和脱敏上报合同。缺身份或未授权时受控跳过统计，业务可继续。

不读取 Pi 原始对话，不统计原生 token、工具调用总数或缺失的事件；这些字段保持 unknown/unavailable，不能写成 0。阶段完成与异步接收是两件事，只有接收器匹配的 accepted/duplicate 才算送达。

Telemetry records consented stage facts only. Missing identity safely skips collection. Native conversations, token totals and tool counts are unavailable, never invented as zero. Completion does not imply that a receiver accepted the report.

`session_end=unsupported`，退出时不承诺统计清理；关闭授权仍走公共严格清理路径，不删除其他宿主、其他仓库或归属不明的数据。会话 shutdown/switch、取消时对子进程的资源回收只处理本扩展持有的 jobs，和遥测数据清理不同。

Session-end telemetry cleanup is unavailable. Explicit consent disable retains the shared scoped purge rules. Disposing owned RPC jobs on cancellation/session changes is a separate process-resource action.

在同一系统账户混用 Pi 和其他宿主的统计时，Pi 可能导致其他宿主尚未上报的记录丢失。需要两边都上报时，请使用不同的系统账户。

When Pi and another host report telemetry under the same OS account, pending reports from the other host can be lost. Use separate OS accounts if both must report.

## 检查和完成 / Checks and completion

write/edit 后的现有项目检查最多共享 5 秒；告警不回滚编辑，也不替代最终验证。无等价业务 Stop/failure Hook，不在后台擅自 Archive、完成 Init 或消费升级授权。Init 的 completed/completedAt 必须由父流程在工件、命令指引、hooks/settings 适用性和统计授权门禁之后提交。

Bounded post-write checks do not replace final validation. No Stop/failure business hook can silently archive a feature, finish Init or consume update approval. Required parent completion gates remain unchanged.
