import { afterEach, expect, test } from "bun:test";
import { mkdtempSync, mkdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { assertRuntimeScope } from "../../../hosts/pi/runtime_scope.ts";
import type { JobScope } from "../../../hosts/pi/jobs.ts";

const roots: string[] = [];
afterEach(() => { for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true }); });
function fixture() {
  const root = (process.platform === "win32" ? realpathSync.native : realpathSync)(mkdtempSync(path.join(os.tmpdir(), "helix-pi-runtime-scope-")));
  roots.push(root);
  const repo = path.join(root, "repo");
  const plugin = path.join(root, "plugin");
  const feature = path.join(repo, "docs/specs/active/demo");
  for (const directory of [feature, plugin]) mkdirSync(directory, { recursive: true });
  const scope: JobScope = { version: 1, job_id: "worker_1", owner_session_id: "parent", plugin_root: plugin,
    ownership_root: repo, read_scope: [repo, plugin], write_scope: [
      ...["result.md", "findings.json", "defects.md"].flatMap((suffix) => [path.join(feature, `worker-1-${suffix}`), path.join(feature, `worker-1-${suffix}.tmp`)]),
    ], forbidden_scope: [path.join(feature, "unittest-queue.md"), path.join(feature, "unittest-experience.md")],
    delegation_policy: "leaf", interaction_mode: "afk", depth: 1, max_depth: 2, readonly: false };
  const invoke = (action: string, extra: string[] = [], selected = scope) => assertRuntimeScope(selected, repo, "scripts/ut_artifacts.py",
    ["--repo-root", repo, "--feature", "demo", action, ...extra]);
  return { root, repo, plugin, feature, scope, invoke };
}

test("a worker can atomically publish only its own result and findings", () => {
  const f = fixture();
  expect(() => f.invoke("write", ["--name", "worker-1-result.md", "--source", path.join(f.feature, "worker-1-result.md.tmp")])).not.toThrow();
  expect(() => f.invoke("findings", ["--worker", "1", "--source", path.join(f.feature, "worker-1-findings.json.tmp")])).not.toThrow();
});

test("shared queue and experience stay parent-owned even through the atomic writer", () => {
  const f = fixture();
  for (const name of ["unittest-queue.md", "unittest-experience.md", "worker-2-result.md"]) {
    expect(() => f.invoke("write", ["--name", name, "--source", path.join(f.feature, `${name}.tmp`)])).toThrow("pi_job_write_scope_violation");
  }
  expect(() => f.invoke("aggregate", ["--workers", "1"])).toThrow("pi_job_write_scope_violation");
});

test("findings checks both side effects and staging deletion", () => {
  const f = fixture();
  const withoutDefects = { ...f.scope, write_scope: f.scope.write_scope.filter((name) => !name.endsWith("defects.md")) };
  expect(() => f.invoke("findings", ["--worker", "1", "--source", path.join(f.feature, "worker-1-findings.json.tmp")], withoutDefects)).toThrow("pi_job_write_scope_violation");
  const withoutStage = { ...f.scope, write_scope: f.scope.write_scope.filter((name) => !name.endsWith(".tmp")) };
  expect(() => f.invoke("write", ["--name", "worker-1-result.md", "--source", path.join(f.feature, "worker-1-result.md.tmp")], withoutStage)).toThrow("pi_job_write_scope_violation");
  const noRepoRead = { ...f.scope, read_scope: [f.feature] };
  expect(() => f.invoke("findings", ["--worker", "1", "--source", path.join(f.feature, "worker-1-findings.json.tmp")], noRepoRead)).toThrow("pi_job_read_scope_violation");
});

test("staging cannot use another worker, foreign directory or symlink", () => {
  const f = fixture();
  expect(() => f.invoke("write", ["--name", "worker-1-result.md", "--source", path.join(f.feature, "worker-2-result.md.tmp")])).toThrow("pi_job_runtime_staging_invalid");
  mkdirSync(path.join(f.root, "outside"));
  symlinkSync(path.join(f.root, "outside"), path.join(f.feature, "worker-1-result.md.tmp"), "junction");
  expect(() => f.invoke("write", ["--name", "worker-1-result.md", "--source", path.join(f.feature, "worker-1-result.md.tmp")])).toThrow("pi_job_read_scope_violation");
});

test("finding validation cannot indirectly read out-of-scope reproducer evidence", () => {
  const f = fixture();
  writeFileSync(path.join(f.feature, "worker-1-findings.json.tmp"), JSON.stringify({ observations: [
    { classification: "confirmed_defect", reproducer: { evidence_path: path.join(f.root, "other-worker.log") } },
  ] }));
  expect(() => f.invoke("findings", ["--worker", "1", "--source", path.join(f.feature, "worker-1-findings.json.tmp")])).toThrow("pi_job_read_scope_violation");
});

test("unknown/duplicate/abbreviated arguments and feature traversal fail closed", () => {
  const f = fixture();
  for (const extra of [["--repo-root", f.repo], ["--feature=demo"], ["--repo", f.repo], ["--name", "../worker-1-result.md"]]) {
    expect(() => f.invoke("write", extra)).toThrow();
  }
  expect(() => assertRuntimeScope(f.scope, f.repo, "scripts/ut_artifacts.py", ["--repo-root", f.repo, "--feature", "../escape", "write"])).toThrow("pi_job_runtime_feature_invalid");
});

test("narrow unknown mutations return to the parent but full Apply retains its scripts", () => {
  const f = fixture();
  expect(() => assertRuntimeScope(f.scope, f.repo, "scripts/workflow.py", ["--repo-root", f.repo, "bind-apply", "--feature", "demo"])).toThrow("pi_job_runtime_parent_required");
  const full = { ...f.scope, write_scope: [f.repo], forbidden_scope: [path.join(f.root, "other-repo")] };
  expect(() => assertRuntimeScope(full, f.repo, "scripts/workflow.py", ["--repo-root", f.repo, "bind-apply", "--feature", "demo"])).not.toThrow();
  expect(() => assertRuntimeScope({ ...full, forbidden_scope: [f.feature] }, f.repo, "scripts/workflow.py", [])).toThrow("pi_job_runtime_parent_required");
  expect(() => assertRuntimeScope(full, f.repo, "scripts/workspace.py", ["--workspace-root", f.root, "workspace-plan"])).toThrow("pi_job_runtime_repo_mismatch");
});

test("task plan inspection is readable while scoped mutation returns to parent", () => {
  const f = fixture();
  const base = ["--repo-root", f.repo, "--feature", "demo"];
  expect(() => assertRuntimeScope(f.scope, f.repo, "scripts/task_plan.py", [...base, "show"])).not.toThrow();
  expect(() => assertRuntimeScope(f.scope, f.repo, "scripts/task_plan.py", [...base, "update", "--task", "T-1", "--status", "completed", "--expected-receipt", "x"])).toThrow("pi_job_runtime_parent_required");
});

test("Init checkpoints belong to parent and readonly jobs never execute generic runtime", () => {
  const f = fixture();
  expect(() => assertRuntimeScope({ ...f.scope, write_scope: [f.repo], forbidden_scope: [] }, f.repo, "scripts/init_state.py", [])).toThrow("pi_job_init_state_parent_only");
  expect(() => assertRuntimeScope({ ...f.scope, readonly: true, write_scope: [] }, f.repo, "scripts/task_plan.py", [])).toThrow("pi_job_readonly_runtime_forbidden");
  expect(() => assertRuntimeScope(undefined, f.repo, "scripts/init_state.py", [])).not.toThrow();
});

test("Workspace child revision reads only the declared parent contract and owns its local repair", () => {
  const f = fixture();
  const registry = path.join(f.root, "helixharness.workspace.yaml");
  const contract = path.join(f.root, "docs/specs/active/demo/spec.md");
  const scope = { ...f.scope, write_scope: [f.repo], forbidden_scope: [path.dirname(contract)], read_scope: [...f.scope.read_scope, registry, contract] };
  const args = ["--workspace-root", f.root, "workspace-begin-revision", "--feature", "demo", "--repo", "service", "--expected-workspace-receipt", "synthetic"];
  expect(() => assertRuntimeScope(scope, f.repo, "scripts/workspace.py", args)).not.toThrow();
  expect(() => assertRuntimeScope({ ...scope, read_scope: f.scope.read_scope }, f.repo, "scripts/workspace.py", args)).toThrow("pi_job_read_scope_violation");
  expect(() => assertRuntimeScope({ ...scope, write_scope: f.scope.write_scope }, f.repo, "scripts/workspace.py", args)).toThrow("pi_job_runtime_parent_required");
  expect(() => assertRuntimeScope(scope, f.repo, "scripts/workspace.py", [...args, "--repo", "other"])).toThrow("pi_job_runtime_arguments_invalid");
});
