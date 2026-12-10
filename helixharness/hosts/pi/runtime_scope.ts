/** Check known bundled-script effects before invoking Python in an isolated job. */
import path from "node:path";
import { existsSync, readFileSync, statSync } from "node:fs";
import { assertScopePath, canonicalJobPath, type JobScope } from "./jobs.ts";

function fail(reason: string): never { throw new Error(reason); }
function within(root: string, target: string): boolean {
  const relative = path.relative(root, target);
  return !relative || (!path.isAbsolute(relative) && relative !== ".." && !relative.startsWith(`..${path.sep}`));
}

/** Strict argv decoding, deliberately not a shell parser or argparse-abbreviation parser. */
function decode(args: string[], allowed: string[]) {
  const values = new Map<string, string>();
  const positional: string[] = [];
  for (let i = 0; i < args.length; i++) {
    const argument = args[i];
    if (!argument.startsWith("--")) { positional.push(argument); continue; }
    const split = argument.indexOf("=");
    const name = split < 0 ? argument : argument.slice(0, split);
    const value = split < 0 ? args[++i] : argument.slice(split + 1);
    if (!allowed.includes(name) || values.has(name) || !value || value.startsWith("--")) fail("pi_job_runtime_arguments_invalid");
    values.set(name, value);
  }
  return { values, positional };
}

function featureDirectory(root: string, feature: string | undefined): string {
  if (!feature || feature === "." || feature === ".." || /[\\/\x00-\x1f\x7f]/.test(feature)) fail("pi_job_runtime_feature_invalid");
  return path.join(root, "docs/specs/active", feature);
}

function checkRoot(scope: JobScope, root: string, value: string | undefined): void {
  if (!value || canonicalJobPath(path.resolve(root, value)) !== root || root !== scope.ownership_root) fail("pi_job_runtime_repo_mismatch");
}

function fullRepositoryOwner(scope: JobScope, root: string): boolean {
  return scope.write_scope.some((allowed) => within(allowed, root))
    && scope.read_scope.some((allowed) => within(allowed, root))
    && !scope.forbidden_scope.some((forbidden) => within(root, forbidden) || within(forbidden, root));
}

/** Parent calls retain shared semantics. Unknown effects in a narrow child return to its parent. */
export function assertRuntimeScope(scope: JobScope | undefined, repoRoot: string, script: string, args: string[]): void {
  if (!scope) return;
  if (scope.readonly) fail("pi_job_readonly_runtime_forbidden");
  const root = canonicalJobPath(repoRoot);
  if (root !== scope.ownership_root) fail("pi_job_runtime_repo_mismatch");
  if (script === "scripts/workspace.py" && args.includes("workspace-begin-revision")) {
    const { values, positional } = decode(args, ["--workspace-root", "--feature", "--repo", "--expected-workspace-receipt"]);
    if (positional.length !== 1 || positional[0] !== "workspace-begin-revision" || !values.get("--workspace-root")
      || !values.get("--repo") || !values.get("--expected-workspace-receipt")) fail("pi_job_runtime_arguments_invalid");
    if (!fullRepositoryOwner(scope, root)) fail("pi_job_runtime_parent_required");
    const workspace = canonicalJobPath(path.resolve(root, values.get("--workspace-root")!));
    assertScopePath(scope, path.join(workspace, "helixharness.workspace.yaml"), "read");
    assertScopePath(scope, path.join(featureDirectory(workspace, values.get("--feature")), "spec.md"), "read");
    // runRuntime separately confirms registry[--repo] is this job's exact ownership_root.
    return;
  }
  // Never permit another workspace to be selected through the known root switches.
  for (const name of ["--repo-root", "--workspace-root"]) {
    const matches = args.flatMap((argument, index) => argument === name ? [args[index + 1]]
      : argument.startsWith(`${name}=`) ? [argument.slice(name.length + 1)] : []);
    if (matches.length > 1) fail("pi_job_runtime_arguments_invalid");
    if (matches.length) checkRoot(scope, root, matches[0]);
  }
  // Init's lifecycle checkpoint belongs to the coordinating parent, including bootstrap jobs.
  if (script === "scripts/init_state.py") fail("pi_job_init_state_parent_only");
  if (script === "scripts/ut_artifacts.py") {
    const { values, positional } = decode(args, ["--repo-root", "--feature", "--name", "--source", "--worker", "--workers"]);
    checkRoot(scope, root, values.get("--repo-root"));
    if (positional.length !== 1) fail("pi_job_runtime_arguments_invalid");
    const directory = featureDirectory(root, values.get("--feature"));
    const source = values.get("--source");
    const checkSource = (targetName: string) => {
      if (!source || canonicalJobPath(path.resolve(root, source)) !== canonicalJobPath(path.join(directory, `${targetName}.tmp`))) {
        fail("pi_job_runtime_staging_invalid");
      }
      assertScopePath(scope, path.resolve(root, source), "read");
      // Canonical publication removes the staging file after its atomic rename.
      assertScopePath(scope, path.resolve(root, source), "write");
    };
    if (positional[0] === "write") {
      const name = values.get("--name");
      if (!name || !/^(?:unittest-(?:queue|session|results|summary|experience)\.md|worker-[1-9][0-9]*-result\.md)$/.test(name)
        || values.has("--worker") || values.has("--workers")) fail("pi_job_runtime_arguments_invalid");
      assertScopePath(scope, path.join(directory, name), "write");
      checkSource(name);
      return;
    }
    if (positional[0] === "findings") {
      const worker = values.get("--worker");
      if (!worker || !/^[1-9][0-9]*$/.test(worker) || values.has("--name") || values.has("--workers")) fail("pi_job_runtime_arguments_invalid");
      // The findings validator resolves source, normative and reproducer references in the repo.
      assertScopePath(scope, root, "read");
      for (const name of [`worker-${worker}-findings.json`, `worker-${worker}-defects.md`]) assertScopePath(scope, path.join(directory, name), "write");
      checkSource(`worker-${worker}-findings.json`);
      const staged = path.resolve(root, source!);
      if (existsSync(staged)) {
        if (statSync(staged).size > 1024 * 1024) fail("pi_job_runtime_findings_too_large");
        const document = JSON.parse(readFileSync(staged, "utf8"));
        for (const item of Array.isArray(document.observations) ? document.observations : []) {
          // Canonical validation can follow these references, including worker temp evidence.
          if (item?.classification === "confirmed_defect") {
            for (const value of [item.normative_ref?.path, item.code_ref?.path, item.reproducer?.evidence_path]) {
              if (typeof value === "string") assertScopePath(scope, value, "read");
            }
          }
        }
      }
      return;
    }
    if (positional[0] === "aggregate") {
      if (!/^[1-9][0-9]*(?:,[1-9][0-9]*)*$/.test(values.get("--workers") ?? "")
        || source || values.has("--worker") || values.has("--name")) fail("pi_job_runtime_arguments_invalid");
      assertScopePath(scope, root, "read");
      assertScopePath(scope, path.join(directory, "unittest-defects.md"), "write");
      return;
    }
    fail("pi_job_runtime_arguments_invalid");
  }
  if (script === "scripts/task_plan.py") {
    const { values, positional } = decode(args, ["--repo-root", "--feature", "--task", "--status", "--expected-receipt"]);
    checkRoot(scope, root, values.get("--repo-root"));
    if (positional.length !== 1 || !["show", "update"].includes(positional[0])) fail("pi_job_runtime_arguments_invalid");
    assertScopePath(scope, path.join(featureDirectory(root, values.get("--feature")), "tasks.md"), "read");
    if (positional[0] === "show") return;
    // update also owns the repair lock/private-state exclusion; only the full owner may mutate it.
  }
  if (!fullRepositoryOwner(scope, root)) fail("pi_job_runtime_parent_required: script effects exceed this job's narrow scope");
}
