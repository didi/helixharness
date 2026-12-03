/** Scope checks complement Pi permissions; they are not an operating-system sandbox. */
import { existsSync, lstatSync } from "node:fs";
import path from "node:path";
import { devNull } from "node:os";
import { execute, existingPath, pluginFile, preflight, type Binding } from "./core.ts";

export function prospectivePath(file: string): string {
  let parent = path.resolve(file);
  const missing: string[] = [];
  while (!existsSync(parent)) {
    // A dangling symlink is not a safe missing path.
    try { if (lstatSync(parent).isSymbolicLink()) throw new Error("pi_path_dangling_link"); } catch (error: any) {
      if (error.code !== "ENOENT") throw error;
    }
    const next = path.dirname(parent);
    if (next === parent) throw new Error("pi_path_unresolvable");
    missing.unshift(path.basename(parent)); parent = next;
  }
  return path.join(existingPath(parent), ...missing);
}

export function contained(root: string, target: string): boolean {
  const rel = path.relative(root, target);
  return rel !== ".." && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel);
}

const UT_STATE = /(?:^|\/)docs\/specs\/active\/[^/]+\/(?:unittest-(?:queue|session|results|defects|summary|experience)\.md|worker-[1-9]\d*-(?:(?:result|defects)\.md|findings\.json))$/i;
export function guardUtWrite(cwd: string, inputPath: string): void {
  const lexical = path.resolve(cwd, inputPath);
  if ([lexical, prospectivePath(lexical)].some(value => UT_STATE.test(value.replaceAll("\\", "/")))) {
    throw new Error('ut_atomic_write_required: stage beside the target, then call helix_runtime with script="scripts/ut_artifacts.py" and argv args; do not write the final file or switch to Bash');
  }
}

/** Only fixed read-only Git operations, with hooks/external diff disabled. */
export async function readonlyGit(cwd: string, operation: string, revision?: string, signal?: AbortSignal) {
  const allowed: Record<string, string[]> = {
    status: ["status", "--short", "--untracked-files=normal"],
    diff: ["diff", "--no-ext-diff", "--no-textconv"],
    "staged-diff": ["diff", "--cached", "--no-ext-diff", "--no-textconv"],
    log: ["log", "-10", "--oneline", "--no-decorate"],
    "ls-files": ["ls-files"],
  };
  const args = allowed[operation];
  if (!args) throw new Error("pi_readonly_operation_invalid");
  if (revision) {
    if (operation !== "diff" || !/^[0-9a-f]{7,64}$/.test(revision)) throw new Error("pi_readonly_revision_invalid");
    args.push(revision);
  }
  args.push("--", ".");
  return execute("git", ["--no-optional-locks", "-c", "core.fsmonitor=false", "-c", `core.hooksPath=${devNull}`, "-c", "core.pager=cat", ...args], cwd, 20000, {}, signal);
}

export async function projectChecks(binding: Binding): Promise<string | undefined> {
  const folder = path.join(binding.repoRoot, "docs/harness/linters");
  if (!existsSync(folder)) return;
  if (!contained(binding.repoRoot, existingPath(folder))) return "WARN:project_check_unavailable: unsafe linter directory";
  const deadline = Date.now() + 5000;
  const failures: string[] = [];
  let file = "/bin/sh";
  let prefix: string[];
  try {
    if (process.platform === "win32") {
      // Share discovery across both linters, inside the same five-second budget.
      const { python } = await preflight(binding, 5000);
      file = python.executable;
      prefix = python.arguments;
    } else {
      prefix = [pluginFile(binding.pluginRoot, "scripts/runtime_preflight.sh"), "exec"];
    }
  } catch { return "WARN:project_check_unavailable: runtime preflight failed or exceeded the deadline"; }
  for (const linter of ["invariant-check", "spec-sync-check"]) {
    try {
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new Error("shared check deadline exceeded");
      const result = await execute(file, [...prefix,
        pluginFile(binding.pluginRoot, "scripts/project_linter.py"), "--repo-root", binding.repoRoot, "--linter", linter], binding.repoRoot, remaining);
      if (result.code !== 0) failures.push(`${linter}: ${result.stdout.slice(0, 2000)} ${result.stderr.slice(0, 1000)}`);
    } catch { failures.push(`${linter}: unavailable or deadline exceeded`); }
  }
  if (failures.length) return `WARN:project_check_failed\n${failures.join("\n")}\nRun canonical checks before completing the stage. The edit itself is retained.`;
}
