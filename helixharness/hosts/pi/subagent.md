# Pi 子代理协议 / Pi subagents

`subagents=emulated` 通过 `helix_job` 管理实际独立的 Pi RPC 子进程和会话，不用同一模型上下文模拟 reviewer。公共 [子代理协议](../../reference/subagent-runtime-protocol.md) 和命令 Dispatch Contract 仍决定工作范围与完成证据。

The adapter runs real isolated Pi RPC sessions. Each job has its own native session id and actual working directory. Shared dispatch contracts remain authoritative; a successful process exit alone is not accepted work.

写入模式为 `child_scoped_write`，结果通道为 `result_encoding=native_agent_result`：Pi RPC 返回终态、final、错误与问题列表，父流程映射公共逻辑字段并核验命令要求的结果。不得强制原生子任务输出通用文本 marker，也不启用 structured-text 重编码分支。

The adapter uses scoped child writes and native agent results. The parent validates the final response and actual artifacts before treating a dependency as satisfied; transport completion alone is insufficient.

## 派发 / Dispatch

父流程提交完整 JobSpec：`job_id`、`ownership_root`、`prompt_source`、`prompt`、`read_scope`、`write_scope`、`forbidden_scope`、`depends_on`、`expected_artifacts`、`validation`、`delegation_policy`，以及 AFK 交互要求。路径须规范化且属于当前仓库或已登记的 Workspace 子仓。子进程启动后核对实际 cwd、插件根和独立 session id；未知或失败依赖不得派发后继。

Apply 的 Standards 和 Spec 两轴评审各用独立只读 leaf job。只读任务只开放读取、检索、固定 Git 查询与必要方法加载；禁止写工具、任意 shell 和通用运行时。不能将不可用的 reviewer 替换为 implementer 自评。

Workspace RepoJob 可以 `may_delegate`，最大两层：根父流程 → 子仓 Apply RepoJob → 只读 leaf reviewer。深度不足、leaf 再派发、越界目录或同名冲突必须停止，不静默扁平化。可写任务的原生 write/edit 检查路径范围；任意 shell 的效果不构成 OS 沙箱保证。

Dispatch includes explicit ownership, read/write/forbidden paths, dependencies and expected evidence. Workspace delegation supports two levels below the root. Independent reviewers are read-only leaves; writer shell effects still require compliance with the ownership contract.

`prompt_source` 必须指向当前安装的合同文件，并显式包含在 `read_scope` 内；父流程已读取它不等于授权子任务读取它。动态任务、完整 Review Bundle 或 RepoJob 放在 `prompt`，不得把临时生成的 prompt 文件当作合同来源。`validation` 为字符串数组。下面是字段完整的 Standards reviewer 调用形状；先把所有 `{...}` 替换为实际值，`{review_bundle}` 必须包含本轮完整冻结输入和父级校验回执，不能只填摘要。Spec 轴另建独立 job，使用相同冻结输入和自己的评审角色。

`prompt_source` must be a contract in this installation and explicitly readable by the child. Put dynamic instructions and the complete frozen Review Bundle or RepoJob in `prompt`, not a temporary contract file. `validation` is a string array. Replace every placeholder in this complete Standards example before calling; dispatch Spec as a separate job with the same frozen inputs and its own role:

```json
{
  "action": "spawn",
  "spec": {
    "job_id": "review-standards-1",
    "ownership_root": "{repo_root}",
    "prompt_source": "{plugin_root}/skills/code-review/SKILL.md",
    "prompt": "First read the authorized {plugin_root}/hosts/pi/runtime.md. Perform only the Standards axis as a read-only leaf. Do not delegate or write Evidence. Use the supplied parent validation receipts; return a precise blocker for missing inputs. Complete frozen Review Bundle: {review_bundle}",
    "read_scope": ["{repo_root}", "{plugin_root}/skills/code-review/SKILL.md", "{plugin_root}/hosts/pi/runtime.md"],
    "write_scope": [],
    "forbidden_scope": ["{repo_root}"],
    "depends_on": [],
    "expected_artifacts": [],
    "validation": ["Report the fixed point, Review HEAD and review_scope_sha256 from the frozen bundle", "Return the Standards verdict and evidence required by the canonical code-review method"],
    "delegation_policy": "leaf",
    "interaction_mode": "afk"
  }
}
```

只读 reviewer 不生成文件，结果通过 final 返回父流程。示例授权准确方法文件，不默认授权整个插件；任务确需额外合同或已登记依赖仓时，由父流程核实后把具体路径加入 `read_scope`，嵌套 reviewer 仍不得超出父读域。`forbidden_scope` 是禁止写入清单，不是额外读取授权。UT worker 的完整映射示例见 [Pi UT](ut.md)。

Reviewers return their result in final, without writing artifacts. Authorize required contract files or method directories explicitly instead of granting the whole plugin. Additional repository inputs require parent verification, and nested scopes must remain within the parent's read ceiling. Forbidden paths describe writes, not extra read permission. See [Pi UT](ut.md) for the worker mapping.

## 临时目录与工具调用 / Temporary paths and calls

需要临时工作目录时，先调用 `helix_job`，参数为 `{"action":"prepare"}`。返回 `ownership_roots`、`temporary_base`、`project_temp_root` 和 `worker_path_template`。父流程只使用这个真实返回值，不猜路径、不扫描其他会话的临时目录。prepare 不启动模型子任务；按需在返回的 project 路径下创建 `worker-{ID}`，ID 为本轮正整数 worker 编号。

`temporary_base` 是本会话独立的 TMPDIR；项目路径为其下规范化的仓库名，worker 路径继续位于 project 下。后续父流程 `helix_runtime`、原生 bash 和该 manager 的 RPC 子进程使用一致的 TMPDIR/TMP/TEMP，使公共 UT 证据校验仍遵守 `tempfile.gettempdir()/project/worker-ID` 规则。它不是任意 `/tmp` 写入授权：JobSpec 仍须显式列出实际 worker 读写路径，不能授权整个临时目录或其他 worker。会话切换后重新 prepare，不借用旧 handle。

工具调用形状为 `helix_job({action:"spawn",spec:{...}})`、`helix_job({action:"wait",ids:[...],timeout_ms:1000})`、`helix_job({action:"cancel",ids:[...]})`。所有 scope 都是规范化的明确路径数组；只读 `write_scope` 使用空数组 `[]`，不传字符串 `none`。容量不足时等待已有任务，不内联或换 ID 重复派发。同会话切换模型后，新 job 使用新选择，已有 job 和 handle 保持不变。

Call `prepare` before assigning temporary worker directories. Reuse its returned project/worker paths and explicitly include only the assigned paths in the job scopes. Parent scripts and RPC children share that manager's temporary base. Empty write scope means a read-only job. Model changes affect new jobs, not existing handles.

每次新派发使用父会话当时的模型与有效 thinking 级别；不改个人默认设置，不强制降为 off。模型/thinking 切换只影响后续新 job，同 ID 查询不会重启已有任务。Workspace RepoJob 再派 reviewer 时沿用同一规则；模型能力限制后的实际级别以子会话回执为准。

Each new job inherits the parent's current model and effective thinking level, without changing personal defaults or forcing reasoning off. Changes affect future jobs only; querying an existing ID never restarts it. Nested Workspace reviewers follow the same rule, with the child's reported effective level reflecting the model's supported capabilities.

## Workspace RepoJob 映射 / Workspace mapping

完整读取 [Workspace 派发合同](../../reference/workspace-repo-dispatch.md)。`workspace-plan` 的 RepoJob 不是可直接丢弃字段的工具参数：保留完整 JSON，并按下面规则形成 JobSpec。

| JobSpec 字段 / Field | RepoJob 映射 / Mapping |
| --- | --- |
| `job_id`、`ownership_root`、`prompt_source` | 保留原值；cwd 实际绑定 ownership_root，prompt_source 来自同一安装。 / Preserve the canonical identity and source. |
| `prompt` | 自包含文字，包含完整 RepoJob JSON、plugin/Workspace root、Repo Handoff、相关合同收据、invocation_trigger 与 metrics_trigger；保留 arguments、路由 identity、completion_check、expected_result、validation 等全部原始信息。 / Include the complete dispatch contract and handoff, without dropping structured fields. |
| `read_scope`、`write_scope`、`forbidden_scope` | 保留已解析明确路径；原合同只读 none 转成 `[]`。读取上限传给嵌套 reviewer，禁止扩大。 / Preserve resolved scopes; reviewers inherit their parent's ceiling. |
| `depends_on` | 原 repo key 映射成本会话实际派发的 job_id；plan 的 repo_results 中已独立校验完成的依赖由父流程据实满足，不制造不存在的 transport handle。 / Map active repository dependencies to actual job ids. |
| `expected_artifacts` | 保留文件路径数组；结果 schema 和额外条件仍保留在完整 prompt。 / Preserve artifact paths and retain result requirements in the prompt. |
| `validation` | 工具字段是字符串数组；原对象可 JSON 序列化为一个数组元素，不能丢弃原对象或仅写“通过”。 / Encode structured validation as strings without discarding the original object. |
| `delegation_policy`、`interaction_mode` | Propose/Archive 为 leaf；Apply 为 may_delegate 且 prompt_source 必须为 commands/apply.md；host_native 交互映射为 afk。 / Only Apply may delegate; child interaction is AFK. |

子任务将 RepoJob.arguments 原样绑定公共命令的 `$ARGUMENTS`，不能把 `/helix:xxx` 当 shell 运行。父流程收到正常终态后仍独立检查路由 identity、预期产物与 completion_check，再重跑 Workspace plan/聚合门禁；原生 completed 不自动满足业务依赖。跨会话只依赖持久化业务工件恢复，不保存或复用 Pi handle。

The full RepoJob remains in the child prompt. The parent independently validates route identity, artifacts and canonical completion checks before recording success or dispatching dependants.

## 等待、提问与取消 / Wait, questions and cancellation

`helix_job wait` 的有限等待返回真实 running/completed/failed/cancelled 状态，父流程重复等待必要任务并检查最终文本、退出信息与实际工件。传输层 completed 只表示子 agent 正常结束，不能替代验证和业务完成门禁。

诊断仅补充实际 thinking、停止原因、输出长度、脱敏错误类别、流中断/原生重试次数和退出信息，不替代 `state` 或业务校验。Pi 可能在中途流异常或 `agent_end` 后自行恢复；只有 `agent_settled` 与后续终态校验才结束本次执行。已恢复错误不等于最终失败；有限 wait 到期也不表示失败、取消或可换 ID 重派。真正原生失败/取消仍按公共失败恢复合同收口，不因诊断新增自动重试。

Diagnostics explain thinking, stop reasons, output size, sanitized error/retry observations and process exit; they do not replace `state` or business validation. Pi may recover after a stream error or low-level `agent_end`; completion still requires `agent_settled` and terminal checks. Recovered errors and bounded waits do not authorize a replacement job. Genuine native failure/cancellation continues to use the shared recovery contract, without an added automatic retry layer.

AFK 子任务通过 `helix_ask` 请求用户输入时，问题回传父流程；取消对话框或无 UI 不算批准，子任务不得自选答案。父流程处理后按公共恢复协议继续。取消、会话切换和关闭会清理本扩展持有的子进程；不能把清理动作当作阶段完成。

当前不提供原子会话的 `reply/resume`。问题返回后该 child 以待父处理的失败结果结束；收到明确决定后，只能按公共恢复协议建立新的逻辑 job，不复用旧 handle、不静默自动重试。模型切换仅影响后续新 job，既有 job 的等待、取消、并发计数与写域锁仍保留在同一个父会话池中。

Bounded waits report actual state. Parent-side artifact validation is still required. AFK questions return to the parent, and missing answers are never fabricated approvals. Cancellation and session lifecycle changes dispose owned child processes without recording business success.

Child `reply/resume` is unavailable. A new dispatch after a decision requires the canonical recovery procedure and a new logical job. Model selection affects future jobs only; existing handles, limits and write ownership remain intact.

RPC 传输与合成子任务测试覆盖派发协议。真实模型评审的质量和 Workspace 的完成状态应以该次执行产生的评审与归档工件为准。
