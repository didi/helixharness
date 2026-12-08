# 评审后的变更影响判断

已有 Standards 和 Spec 双轴通过记录后，Apply 收尾、插件补验和 Archive 共用以下流程。先读取当前需求相对于已评审内容的变化清单。

```bash
{helix_python} "{plugin_root}/scripts/workflow.py" --repo-root "{repo_root}" scope-changes --feature "{feature}"
```

返回 `changes={}` 时直接重查原门禁。若 Spec、Tasks、原评审或验证报告校验失败，按原门禁处理。

当前 Agent 对照 Spec 的验收条件、Tasks 和实际差异，检查变更是否影响行为、调用方、共享配置、构建或测试。路径清单中的 `reviewed` 和 `current` 是相对 Review HEAD 的文件记录，包含类型、权限和内容摘要。评审时可能有未提交内容，应以评审时的 diff、文件或其他可核实证据为基准。若不能还原差异、依赖关系不明，或一个文件混有相关改动，把该文件留在复审范围。目录、扩展名和变更来源都不能单独证明无关。

将判断写到工作树外的临时 JSON 文件。复制本轮返回的 `snapshot_sha256`。`unrelated` 只列能确认整份差异无关的路径，每项写明原因及实际核查过的依赖。其余路径保留复审；全部相关时传空数组。例如：

```json
{
  "snapshot_sha256": "<scope-changes 返回值>",
  "unrelated": [{
    "path": "examples/offline-format.txt",
    "reason": "只修订独立示例中的日期格式，需求验收的是结算金额。",
    "dependency_evidence": "检查了结算入口、构建输入和金额测试，三者都不读取该示例。"
  }]
}
```

```bash
{helix_python} "{plugin_root}/scripts/workflow.py" --repo-root "{repo_root}" record-review-impact --feature "{feature}" --assessment-file "{assessment_file}"
```

重跑原边界。全部无关且门禁通过时沿用已有评审。仍有相关或影响未明的变更时，按原流程验证和评审。新一轮 Review Bundle 会列出 `excluded_unrelated_paths`；两个评审轴保留原需求实现，跳过已证实无关的独立文件。判断绑定 Spec、Tasks、原评审和本次完整差异；任一文件再变都可能引入新依赖，需要重新判断。原样暂存或提交不改变判断。归档收尾只沿用已登记的判断及本次授权的知识更新。
