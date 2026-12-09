# 单测执行

按公共 UT 合同与本 Kit 的 subagent_protocol 分发 agents/unit-test-worker.md。使用系统临时目录和互斥的测试写域。父流程验证结果、实际测试退出码、覆盖率和 diff，按 reference/ut-artifact-protocol.md 使用 scripts/ut_artifacts.py 原子发布共享队列、总结与经验。工具使用本次宿主权限。

```text
dispatch_mode: native_job
experience_write_mode: parent_finalize
runtime_handle_in_queue: false
permission_prepare: host_approval
permission_cleanup: not_required
```
