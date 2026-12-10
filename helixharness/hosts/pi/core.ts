/** Pi-only binding; canonical workflow facts remain in the shared Python/Markdown. */
import { execFile } from "node:child_process";
import { readFileSync, realpathSync, statSync } from "node:fs";
import path from "node:path";

export type Json = Record<string, any>;
export interface Binding { pluginRoot: string; repoRoot: string; sessionId: string }
export const COMMANDS = ["init", "propose", "apply", "archive", "ut", "bug-fix", "update", "status", "config"] as const;
export const METHODS = ["tdd", "code-review", "d-d2c", "d2c-fidelity-evaluator", "feedback"] as const;

/** Preserve the filesystem spelling across NTFS aliases/junctions and Python bindings. */
export function existingPath(value: string): string {
  return process.platform === "win32" ? realpathSync.native(value) : realpathSync(value);
}

export function pluginFile(root: string, relative: string): string {
  if (path.isAbsolute(relative) || relative.split(/[\\/]/).includes("..")) {
    throw new Error("pi_plugin_resource_outside_installation");
  }
  const resolved = existingPath(path.join(root, relative));
  const relation = path.relative(existingPath(root), resolved);
  if (!relation || relation.startsWith(`..${path.sep}`) || path.isAbsolute(relation) || !statSync(resolved).isFile()) {
    throw new Error("pi_plugin_resource_outside_installation");
  }
  return resolved;
}

export function loadHost(root: string): Json {
  const manifest = JSON.parse(readFileSync(pluginFile(root, "hosts/pi/host.json"), "utf8"));
  if (manifest.host_id !== "pi" || !["1.1", "1.2"].includes(manifest.host_api_version)) {
    throw new Error("pi_host_contract_invalid");
  }
  if (!manifest.capabilities || Object.values(manifest.capabilities).some(value => !["native", "emulated", "unsupported"].includes(String(value)))) {
    throw new Error("pi_host_capabilities_invalid");
  }
  for (const ref of Object.values(manifest.adapters) as string[]) {
    if (ref.startsWith("resource:")) pluginFile(root, ref.slice(9));
  }
  return manifest;
}

export function shellQuote(value: string): string { return `'${value.replaceAll("'", "'\\''")}'`; }

/** Git Bash accepts C:/... and //server/share without MSYS drive-prefix translation. */
export function bashPath(value: string): string {
  return process.platform === "win32" ? value.replaceAll("\\", "/") : value;
}

export function body(text: string): string {
  return text.replace(/^\uFEFF/, "").replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/, "");
}

export function renderContext(binding: Binding): string {
  const manifest = loadHost(binding.pluginRoot);
  const resources: Record<string, string> = {};
  for (const [name, value] of Object.entries(manifest.adapters) as [string, string][]) {
    if (value.startsWith("resource:")) resources[name] = pluginFile(binding.pluginRoot, value.slice(9));
  }
  return "# HelixHarness Pi Host Context\n\n" + JSON.stringify({
    canonical_host_id: "pi", host_id: "pi", host_api_version: manifest.host_api_version,
    plugin_root: binding.pluginRoot, host_manifest: pluginFile(binding.pluginRoot, "hosts/pi/host.json"),
    repo_root: binding.repoRoot, native_session_id: binding.sessionId,
    capabilities: manifest.capabilities, resources,
  }, null, 2) + "\n\n" + [
    "The binding comes from the current Pi session. Never use another installation or infer session identity.",
    "Read resources.runtime before executing a workflow. Read the canonical routed workflow in full.",
    "Use helix_runtime(script, args) for bundled Python scripts; it binds this session and the verified Python interpreter without shell interpolation.",
    "Use helix_skill(name) to load canonical methods; helix_job for real isolated jobs; helix_ask for explicit user decisions.",
    "Use canonical tasks.md for plans. An agent stopping or a process exiting never completes a stage by itself.",
    "Unavailable telemetry does not block business. Missing independent review, required user approval or ownership binding does block it.",
  ].join("\n");
}

export function renderCommand(binding: Binding, name: string, args: string): string {
  if (!(COMMANDS as readonly string[]).includes(name)) throw new Error("pi_command_unknown");
  const source = readFileSync(pluginFile(binding.pluginRoot, `commands/${name}.md`), "utf8");
  if (!source.includes("HelixHarness 公共命令唯一契约")) throw new Error("pi_command_contract_invalid");
  const replacements: Record<string, string> = {
    "{plugin_root}": bashPath(binding.pluginRoot), "{repo_root}": bashPath(binding.repoRoot),
    "{canonical_host_id}": "pi", "{current_platform}": "pi", "$ARGUMENTS": args,
    "{SHELL_QUOTED_ARGUMENTS}": shellQuote(args),
  };
  // One pass: tokens inside user arguments must stay literal.
  const expanded = body(source).replace(/\{plugin_root\}|\{repo_root\}|\{canonical_host_id\}|\{current_platform\}|\{SHELL_QUOTED_ARGUMENTS\}|\$ARGUMENTS/g,
    token => replacements[token]);
  return `# /helix:${name}\n\n${renderContext(binding)}\n\n${expanded}`;
}

export function renderSkill(binding: Binding, name: string): string {
  if (!(METHODS as readonly string[]).includes(name)) throw new Error("pi_method_unknown");
  const source = pluginFile(binding.pluginRoot, `skills/${name}/SKILL.md`);
  return `${renderContext(binding)}\n\nCanonical method: ${source}\nResolve method-relative files from ${path.dirname(source)}.\n\n${body(readFileSync(source, "utf8"))}`;
}

export function bindContext(root: string, ctx: { cwd: string; sessionManager: { getSessionId(): string } }): Binding {
  if (!path.isAbsolute(ctx.cwd) || !statSync(ctx.cwd).isDirectory()) throw new Error("pi_repo_root_invalid");
  const sessionId = ctx.sessionManager.getSessionId();
  if (typeof sessionId !== "string" || !sessionId || /[\x00-\x1f\x7f]/.test(sessionId)) {
    throw new Error("pi_session_context_unavailable");
  }
  return { pluginRoot: existingPath(root), repoRoot: existingPath(ctx.cwd), sessionId };
}

export function execute(file: string, args: string[], cwd: string, timeout = 20000,
  extraEnv: NodeJS.ProcessEnv = {}, signal?: AbortSignal, diagnosticOperation?: string): Promise<{ stdout: string; stderr: string; code: number }> {
  const started = performance.now();
  return new Promise((resolve, reject) => {
    execFile(file, args, { cwd, timeout, maxBuffer: 1024 * 1024, encoding: "utf8", signal, windowsHide: true,
      env: { ...process.env, ...extraEnv, PYTHONDONTWRITEBYTECODE: "1" } }, (error, stdout, stderr) => {
      if (error && typeof error.code !== "number") {
        // Only the Windows preflight opts in; never log argv, environment or output.
        const diagnostic = diagnosticOperation ? JSON.stringify({ operation: diagnosticOperation,
          elapsed_ms: Math.round(performance.now() - started), timeout_ms: timeout,
          code: error.code ?? null, signal: error.signal ?? null, killed: error.killed === true,
        }) : error.message;
        return reject(new Error(`pi_process_failed: ${diagnostic}`));
      }
      resolve({ stdout, stderr, code: error ? Number(error.code) : 0 });
    });
  });
}

export async function workspaceInfo(binding: Binding): Promise<Json> {
  const check = await preflight(binding);
  const output = await execute(check.python.executable, [...check.python.arguments,
    pluginFile(binding.pluginRoot, "hosts/pi/workspace_roots.py"), "--repo-root", binding.repoRoot], binding.repoRoot);
  if (output.code !== 0) throw new Error("pi_workspace_registry_invalid");
  const info = JSON.parse(output.stdout);
  const roots = info.roots;
  if (!Array.isArray(roots) || !roots.every(value => typeof value === "string" && path.isAbsolute(value))) throw new Error("pi_workspace_registry_invalid");
  if (process.platform === "win32" && (typeof info.python_executable !== "string" || !path.isAbsolute(info.python_executable))) {
    throw new Error("pi_workspace_python_invalid");
  }
  return { ...info, roots: roots.map(value => existingPath(value)) };
}

export async function workspaceRoots(binding: Binding): Promise<string[]> { return (await workspaceInfo(binding)).roots; }

/** Only the three canonical parent-side RepoJob completion checks can cross cwd. */
export function workspaceCompletionCheck(script: string, args: string[]): boolean {
  if (script !== "scripts/workflow.py") return false;
  const options = new Map<string, string>();
  let command = "";
  for (let i = 0; i < args.length; i++) {
    const at = args[i].indexOf("=");
    const key = at >= 0 ? args[i].slice(0, at) : args[i];
    if (["--repo-root", "--feature", "--stage", "--repair-key"].includes(key)) {
      if (options.has(key)) return false;
      const value = at >= 0 ? args[i].slice(at + 1) : args[++i];
      if (!value || value.startsWith("--")) return false;
      options.set(key, value);
    } else if (args[i] === "--completed" && !options.has("--completed")) options.set("--completed", "true");
    else if (!command && ["validate-tasks", "archive-preflight", "archive-code-scope"].includes(args[i])) command = args[i];
    else return false;
  }
  if (!options.has("--repo-root") || !options.has("--feature")) return false;
  if (command === "validate-tasks") return ["propose", "apply"].includes(options.get("--stage") || "") && !options.has("--completed");
  return !options.has("--stage") && !options.has("--repair-key") && (command === "archive-preflight" ? !options.has("--completed") : command === "archive-code-scope" && options.has("--completed"));
}

export async function runRuntime(binding: Binding, script: string, args: string[], signal?: AbortSignal, environment: NodeJS.ProcessEnv = {}) {
  if (!/^scripts\/[a-z][a-z0-9_]*\.py$/.test(script) || !args.every(arg => typeof arg === "string" && !arg.includes("\0"))) {
    throw new Error("pi_runtime_arguments_invalid");
  }
  // A script may never be pointed at an unbound repository by model-supplied argv.
  for (let i = 0; i < args.length; i++) {
    const option = args[i].split("=", 1)[0];
    const explicitRepoOption = option === "--repo" && ["scripts/workspace.py", "scripts/telemetryctl.py"].includes(script);
    if (!explicitRepoOption && option.startsWith("--") && option.length > 2 && ["--repo-root", "--platform", "--workspace-root", "--plugin-root", "--expected-plugin-root"].some(name => name !== option && name.startsWith(option))) {
      throw new Error("pi_runtime_abbreviated_binding_option");
    }
    if (option === "--repo-root" || (option === "--repo" && script === "scripts/telemetryctl.py")) {
      const value = args[i].includes("=") ? args[i].slice(option.length + 1) : args[i + 1];
      if (!value) throw new Error("pi_runtime_repo_mismatch");
      const requested = existingPath(path.resolve(binding.repoRoot, value));
      if (requested !== binding.repoRoot && (!workspaceCompletionCheck(script, args) || !(await workspaceRoots(binding)).includes(requested))) {
        throw new Error("pi_runtime_repo_mismatch");
      }
    }
    if (["--plugin-root", "--expected-plugin-root"].includes(option)) {
      const value = args[i].includes("=") ? args[i].slice(option.length + 1) : args[i + 1];
      if (!value || existingPath(path.resolve(binding.repoRoot, value)) !== binding.pluginRoot) throw new Error("pi_runtime_plugin_mismatch");
    }
    if (option === "--workspace-root") {
      const value = args[i].includes("=") ? args[i].slice(option.length + 1) : args[i + 1];
      if (!value) throw new Error("pi_runtime_workspace_mismatch");
      const requested = existingPath(path.resolve(binding.repoRoot, value));
      if (requested !== binding.repoRoot) {
        const repoOption = args.findIndex(arg => arg === "--repo" || arg.startsWith("--repo="));
        const repoKey = repoOption < 0 ? undefined : args[repoOption].includes("=") ? args[repoOption].slice(7) : args[repoOption + 1];
        if (script !== "scripts/workspace.py" || !args.includes("workspace-begin-revision") || !repoKey
          || (await workspaceInfo({ ...binding, repoRoot: requested })).repositories?.[repoKey] !== binding.repoRoot) {
          throw new Error("pi_runtime_workspace_mismatch");
        }
      }
    }
    if ((args[i] === "--platform" && args[i + 1] !== "pi") || (args[i].startsWith("--platform=") && args[i] !== "--platform=pi")) {
      throw new Error("pi_runtime_host_mismatch");
    }
  }
  const check = await preflight(binding);
  return execute(check.python.executable, [...check.python.arguments, pluginFile(binding.pluginRoot, script), ...args], binding.repoRoot, 120000,
    { ...environment, HELIXHARNESS_PLATFORM: "pi", HELIXHARNESS_SESSION_ID: binding.sessionId,
      HELIXHARNESS_SESSION_CWD: binding.repoRoot, HELIXHARNESS_SESSION_LOG_PATH: "" }, signal);
}

export async function preflight(binding: Binding, timeout?: number): Promise<Json> {
  const windows = process.platform === "win32";
  const result = windows
    ? await execute(path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
      ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", pluginFile(binding.pluginRoot, "scripts/runtime_preflight.ps1"), "check"],
      // Allow PowerShell cold startup in addition to the script's bounded probes.
      binding.repoRoot, timeout ?? 60000, {}, undefined, "windows_preflight")
    : await execute("/bin/sh", [pluginFile(binding.pluginRoot, "scripts/runtime_preflight.sh"), "require"], binding.repoRoot, timeout);
  // PowerShell check exits zero even for missing prerequisites. Only its verified
  // executable/argv may launch bundled Python (including py.exe -3).
  let data: Json;
  try { data = JSON.parse(result.stdout.replace(/^\uFEFF/, "")); }
  catch { throw new Error("pi_runtime_preflight_invalid_response"); }
  if (result.code !== 0 || data?.ok !== true || data.git?.status !== "ready" || data.python?.status !== "ready" ||
      typeof data.python.executable !== "string" || !path.isAbsolute(data.python.executable) ||
      !Array.isArray(data.python.arguments) || !data.python.arguments.every((arg: unknown) => typeof arg === "string")) {
    throw new Error(`pi_runtime_preflight_failed: ${JSON.stringify(data)}`);
  }
  return data;
}

export function statusText(data: Json, repoRoot: string): string {
  const locations = [...new Set((data.features || []).map((item: Json) => item.location).filter(Boolean))].join(", ");
  const scope = `${repoRoot}；${locations || (data.query.completed ? "completed" : "active")}${data.query.feature ? `；${data.query.feature}` : ""}`;
  if (data.empty) return `查询范围：${scope}。\n结果：当前查询范围内没有需求。\n依据已有工件检查，未重跑测试和模型评审。`;
  const hasNext = data.features.some((item: Json) => item.next_command || item.repositories?.some((child: Json) => child.next_command));
  const escape = (value: unknown) => String(value ?? "").replace(/\|/g, "\\|").replace(/\r?\n/g, " ");
  const lines = [`查询范围：${scope}。`, "", `| 需求 | 执行范围 | 记录阶段 | 已完成/总任务 | 问题 |${hasNext ? " 建议命令 |" : ""}`,
    `| --- | --- | --- | --- | --- |${hasNext ? " --- |" : ""}`];
  const row = (item: Json, label: string) => {
    const tasks = item.tasks ? `${item.tasks.completed}/${item.tasks.total}` : "尚无任务数据/不适用";
    lines.push(`| ${[label, item.execution_scope || "unknown", item.status || "unknown", tasks, (item.issues || []).join("；") || "无"].map(escape).join(" | ")} |${hasNext ? ` ${escape(item.next_command)} |` : ""}`);
  };
  for (const item of data.features) {
    row(item, item.feature);
    for (const child of item.repositories || []) row(child, `${item.feature}/${child.repo}`);
  }
  return lines.join("\n") + "\n\n依据已有工件检查，未重跑测试和评审。";
}

export async function runStatus(root: string, ctx: Parameters<typeof bindContext>[1], args: string): Promise<{ content: string; details: Json }> {
  loadHost(root);
  const contract = readFileSync(pluginFile(root, "commands/status.md"), "utf8");
  if (!contract.includes("HelixHarness 公共命令唯一契约")) throw new Error("pi_status_contract_invalid");
  const binding = bindContext(root, ctx);
  const check = await preflight(binding);
  const result = await execute(check.python.executable, [...check.python.arguments,
    pluginFile(root, "hosts/pi/native_status.py"), "--repo-root", binding.repoRoot, `--arguments=${args}`], binding.repoRoot);
  const data = JSON.parse(result.stdout);
  if (result.code !== 0) throw new Error(`pi_status_failed: ${data.message || data.reason}`);
  return { content: statusText(data, binding.repoRoot), details: {
    command: "helix:status", host_id: "pi", plugin_root: binding.pluginRoot,
    contract: pluginFile(root, "commands/status.md"), repo_root: binding.repoRoot,
    python_version: check.python.version, preflight: check.ok, result: data,
  } };
}
