# Antigravity 子代理

按公共命令的 Dispatch Contract 使用本轮暴露的原生子代理。将 host_manifest、plugin_root、resolved_resources、repo_root、job_id、完整 prompt_source、依赖、读写范围、期望产物和验证方法传给每个子任务。注册的专用角色按 agents/ 下的文件名查找；子代理工作前完整读取其角色文件。

父流程保留 job 标识，收到对应终态后核验工件及 diff，再推进依赖。并行只读评审分别绑定 Standards 与 Spec 范围。共享任务状态与经验由父流程串行更新。工具权限按宿主当前设置执行；重叠写域应串行化。容量不足时等待，失败或取消时按公共契约传播。缺少独立评审能力时报告阻塞。

```text
apply_shared_write_mode: parent_finalize
ut_experience_write_mode: parent_finalize
result_encoding: helixharness_structured_text
```

结构化结果遵循 hosts/shared/subagent-result-encoding.md。
