# Pi UT 适配 / Pi UT

`/helix:ut` 使用唯一 [UT 公共合同](../../commands/ut.md)，`unit_test_workflow=emulated`。扫描、确认、派发、验证、汇总继续按该合同执行；注册命令与合成测试不代替真实模型 UT 验收。

Pi uses the canonical UT workflow through native commands and isolated RPC jobs. Check the generated tests and their execution results when accepting a real-model UT run.

1. 扫描后用 `helix_ask` 展示范围、包、并发与确认点；取消或无答案时停止，不派发 worker。 / Scan and obtain explicit confirmation before workers start.
2. worker 使用 `helix_job`，绑定实际仓库 cwd、独立 session 与读写范围；遵守单次派发预算、失败汇总及受保护测试规则。 / Workers run in independent sessions with scoped ownership.
3. 共享 queue/session/results/defects/summary/experience 与 worker 结果文件禁止原生 write/edit 直写。先生成临时文件，再通过 `helix_runtime` 调用 `scripts/ut_artifacts.py` 校验并原子发布。 / Protected control artifacts require validated atomic publication.
4. Shell 也必须遵守原子发布合同；守卫不声称拦截所有任意 shell 写入。已有测试、业务代码和其他 worker 工件不得被越权覆盖。 / Shell is subject to the same contract; it is not an OS sandbox.
5. 父流程核验实际测试命令、结果分类、worker 终态与汇总一致性；失败、取消、未执行或历史编译阻塞如实保留，不能报成全部通过。 / The parent validates actual test outcomes and preserves failures and blockers.

派发前调用 `helix_job({action:"prepare"})`，使用返回的 `project_temp_root` 和 `worker_path_template` 建立本轮 worker 临时目录；不要自行使用共享 `/tmp/<project>`。父流程与子进程使用同一独立 TMPDIR，公共 `ut_artifacts.py` 才能核验该 worker 的临时复现证据。临时 evidence_path 必须列入 read_scope，文件格式与内容仍由公共分类校验器检查。

每个 worker 的 write_scope 明确列出自己 `worker-ID-result.md`、`worker-ID-findings.json`、`worker-ID-defects.md` 及需要的同目录 `.tmp` staging 路径。staging 同时属于读写域，因为原子发布会读取后移除它；不要只授权最终文件。共享 queue/session/experience 和父级汇总不交给 worker。窄写域 child 调用效果不明的运行时脚本会返回 `pi_job_runtime_parent_required`，须交父流程处理，不能扩大写域或换 shell 绕过。Init 状态完成脚本也始终由父流程调用。

Use `prepare` and the returned worker directories for temporary evidence. Include owned final artifacts and their exact staging paths in the worker's scopes. Shared control files remain parent-owned; unknown script effects in a narrowly scoped child return to the parent rather than broadening permissions.

## Worker 调用示例 / Worker call example

下例是一个已确认队列中的合成类 `com.example.SampleService` 的完整工具参数形状。调用前替换所有 `{...}`，`{worker_temp_path}` 必须来自本轮 `prepare` 返回路径下的 `worker-1`，不是模型猜测的系统目录。`{ut_inputs}` 填入公共 UT 合同要求的完整输入，包括目标类、Worker ID、项目名、实际临时路径、本轮 `compile_ready` 回执、编译产物路径、知识库与需求上下文、经验读取和返回方式、重试信息及确认范围；不能用占位文本或此短示例替代业务合同。同步测试路径必须是本轮已授权目标，已有测试保护规则不变。

This complete tool shape uses one confirmed synthetic queue item, `com.example.SampleService`. Replace all placeholders before calling. Resolve `{worker_temp_path}` as this run's `worker-1` under `prepare`'s actual project directory. Expand `{ut_inputs}` with the full canonical dispatch inputs, fresh compile receipt, confirmed scope, project knowledge, feature context, experience handling and retry facts. The short example does not replace those inputs or authorize overwriting protected existing tests.

```json
{
  "action": "spawn",
  "spec": {
    "job_id": "ut-worker-1",
    "ownership_root": "{repo_root}",
    "prompt_source": "{plugin_root}/agents/unit-test-worker.md",
    "prompt": "First read the authorized {plugin_root}/hosts/pi/runtime.md. Complete all six canonical UT loops for the confirmed com.example.SampleService task. Use only worker-1 temporary paths and owned output files. Publish through helix_runtime; do not write shared control files. Return experience candidates for parent finalization. Full dispatch inputs: {ut_inputs}",
    "read_scope": [
      "{repo_root}",
      "{worker_temp_path}",
      "{plugin_root}/agents/unit-test-worker.md",
      "{plugin_root}/commands/ut.md",
      "{plugin_root}/reference/ut-artifact-protocol.md",
      "{plugin_root}/reference/ut-business-protocol.md",
      "{plugin_root}/reference/host-runtime-protocol.md",
      "{plugin_root}/reference/tool-semantics.md",
      "{plugin_root}/reference/subagent-runtime-protocol.md",
      "{plugin_root}/hosts/pi/runtime.md",
      "{plugin_root}/hosts/pi/subagent.md",
      "{plugin_root}/hosts/pi/ut.md"
    ],
    "write_scope": [
      "{worker_temp_path}",
      "{repo_root}/src/test/java/com/example/SampleServiceTest.java",
      "{repo_root}/docs/specs/active/{feature}/worker-1-result.md",
      "{repo_root}/docs/specs/active/{feature}/worker-1-result.md.tmp",
      "{repo_root}/docs/specs/active/{feature}/worker-1-findings.json",
      "{repo_root}/docs/specs/active/{feature}/worker-1-findings.json.tmp",
      "{repo_root}/docs/specs/active/{feature}/worker-1-defects.md"
    ],
    "forbidden_scope": [
      "{repo_root}/src/main",
      "{repo_root}/build.gradle",
      "{repo_root}/docs/specs/active/{feature}/unittest-queue.md",
      "{repo_root}/docs/specs/active/{feature}/unittest-session.md",
      "{repo_root}/docs/specs/active/{feature}/unittest-experience.md",
      "{repo_root}/docs/specs/active/{feature}/unittest-experience.lock"
    ],
    "depends_on": [],
    "expected_artifacts": [
      "{repo_root}/src/test/java/com/example/SampleServiceTest.java",
      "{repo_root}/docs/specs/active/{feature}/worker-1-result.md",
      "{repo_root}/docs/specs/active/{feature}/worker-1-findings.json",
      "{repo_root}/docs/specs/active/{feature}/worker-1-defects.md"
    ],
    "validation": ["Validate all six loops and actual test/coverage evidence", "Preserve business source, build configuration, existing protected tests and other workers", "Publish validated findings before the final result and return experience candidates"],
    "delegation_policy": "leaf",
    "interaction_mode": "afk"
  }
}
```

仓库读取范围供源码、规范和 findings 引用校验使用，不豁免其他 worker 隔离规则；仅添加合同要求的具体插件资源，不默认授权整个插件。根据实际项目补齐构建配置禁写清单和已批准测试路径；不得把 worker 的写域扩大到整个 repo、feature 或系统临时目录。`depends_on` 只使用实际已存在的 Pi job ID，`compile_ready` 是输入回执，不是虚构 handle。

Repository reads support source, standards and findings validation; other-worker isolation still applies. List required plugin resources explicitly. Adapt forbidden build paths and the approved test destination to the project without granting whole-repository, whole-feature or system-temp writes. Dependencies refer only to real Pi job IDs, not a fabricated handle for `compile_ready`.

## 原子发布工具示例 / Atomic publication calls

公共 [工件协议](../../reference/ut-artifact-protocol.md) 的 Python CLI 示例，在 Pi 上使用以下 `helix_runtime` 参数对象。保留每个参数为独立字符串，替换实际 repo/feature/worker 值；先通过 Write 写同目录 `.tmp`，再发布，不将命令转换为 Bash。原子脚本返回值仍须按合同检查，不能把工具调用结束当成发布成功。

Map the shared protocol's Python CLI examples to these `helix_runtime` argument objects. Substitute bound values, keep argv elements separate, stage beside the target first, and validate the actual result. Do not translate publication into Bash or treat a returned tool call as proof of success.

Worker 先生成自己的分类文件，再最后发布结果；即使没有观察，也须提交合法的空 observations。/ Publish the worker's findings first, including a valid empty observations array when appropriate:

```json
{
  "script": "scripts/ut_artifacts.py",
  "args": ["--repo-root", "{repo_root}", "--feature", "{feature}", "findings", "--worker", "1", "--source", "{repo_root}/docs/specs/active/{feature}/worker-1-findings.json.tmp"]
}
```

```json
{
  "script": "scripts/ut_artifacts.py",
  "args": ["--repo-root", "{repo_root}", "--feature", "{feature}", "write", "--name", "worker-1-result.md", "--source", "{repo_root}/docs/specs/active/{feature}/worker-1-result.md.tmp"]
}
```

父流程确认原生终态、6 Loop、测试/覆盖率和产物后，按公共重试去重规则选择最终 Worker ID 再 aggregate；下面 `1` 仅为单类示例，不能硬编码替代实际选择。/ Only the parent aggregates final worker IDs after native completion and canonical validation. The single ID below is illustrative, not a replacement for retry deduplication:

```json
{
  "script": "scripts/ut_artifacts.py",
  "args": ["--repo-root", "{repo_root}", "--feature", "{feature}", "aggregate", "--workers", "1"]
}
```

queue/session/results/summary/experience 的 `write` 调用同形，由父流程指定对应 name 和同目录 staging。分类 JSON、defects 与 aggregate 输出不使用普通 write。worker 若收到 `pi_job_runtime_parent_required` 或范围拒绝，返回具体阻塞给父流程，不能改走 Shell。

The parent uses the same `write` shape for queue/session/results/summary/experience with their exact staging names. Findings and defects use the dedicated operations, never generic `write`. A worker receiving a parent-required or scope error returns the blocker rather than switching to Shell.

实际构建仍按公共阶段在 worker 临时目录或父级统一验证目录运行。建议直接记录构建退出码，随后读取日志；不要用未保留构建状态的 `gradle ... | tail`、`mvn ... | tail` 作为成功依据。即使日志截取显示正常，也须核对真实测试 XML、覆盖率报告和原始退出码。

Builds still run in the canonical worker or parent validation location. Capture the build exit code before reading its log; `gradle ... | tail` or `mvn ... | tail` without preserving the build status is not proof of success. Check actual test XML, coverage artifacts and the original exit code.

任务计划和 UT 控制状态仍由公共脚本维护，不创建 Pi 专用替代工件，也不改变 Claude Code、Codex、Cursor 的 UT 路径。
