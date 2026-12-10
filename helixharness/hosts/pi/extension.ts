import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import path from "node:path";
import os from "node:os";
import { mkdtempSync, mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { COMMANDS, METHODS, bashPath, bindContext, existingPath, loadHost, preflight, renderCommand, renderContext, renderSkill, runRuntime, runStatus, shellQuote, workspaceInfo } from "./core.ts";
import { JobManager, assertScopePath, isThinkingLevel, readJobScope } from "./jobs.ts";
import { guardUtWrite, projectChecks, readonlyGit } from "./guards.ts";
import { assertRuntimeScope } from "./runtime_scope.ts";

const strings = Type.Array(Type.String());
const result = (data: unknown) => ({ content: [{ type: "text" as const, text: typeof data === "string" ? data : JSON.stringify(data) }], details: data });

export default function helix(pi: ExtensionAPI) {
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
  loadHost(root);
  const scope = readJobScope();
  type PreparedJobs = { jobs: JobManager; temporaryBase: string; projectTempRoot: string; roots: string[] };
  const managers = new Map<string, Promise<PreparedJobs>>();
  const managerKey = (bound: ReturnType<typeof bindContext>) => JSON.stringify([bound.sessionId, bound.repoRoot]);
  function binding(ctx: ExtensionContext) {
    const commands = pi.getCommands();
    for (const command of COMMANDS) {
      const matches = commands.filter(item => item.source === "extension" && new RegExp(`^helix:${command}(?::[0-9]+)?$`).test(item.name));
      if (matches.length !== 1 || matches[0].name !== `helix:${command}`) {
        throw new Error("pi_installation_conflict: keep one Helix Pi package source and reload");
      }
    }
    const bound = bindContext(root, ctx);
    if (scope && (bound.pluginRoot !== scope.plugin_root || bound.repoRoot !== scope.ownership_root || bound.sessionId === scope.owner_session_id)) {
      throw new Error("pi_job_native_binding_mismatch");
    }
    return bound;
  }
  async function manager(ctx: ExtensionContext) {
    const bound = binding(ctx);
    const key = managerKey(bound);
    if (!managers.has(key)) {
      const pending = (async () => {
        const info = await workspaceInfo(bound);
        const roots: string[] = info.roots;
        const temporaryBase = existingPath(mkdtempSync(path.join(os.tmpdir(), "helix-pi-jobs-")));
        const projectTempRoot = path.join(temporaryBase, path.basename(bound.repoRoot).toLowerCase().replace(/[^a-z0-9._-]/g, "-") || "project");
        mkdirSync(projectTempRoot, { mode: 0o700 });
        const jobs = new JobManager({ pluginRoot: bound.pluginRoot, parentSessionId: bound.sessionId, cwd: bound.repoRoot,
          provider: ctx.model?.provider, model: ctx.model?.id, cliPath: process.argv[1], parentScope: scope,
          ownershipRoots: roots, temporaryRoot: projectTempRoot, windowsPython: process.platform === "win32" ? info.python_executable : undefined,
          env: { ...process.env, TMPDIR: temporaryBase, TMP: temporaryBase, TEMP: temporaryBase } });
        return { jobs, temporaryBase, projectTempRoot, roots };
      })();
      managers.set(key, pending);
      pending.catch(() => { managers.delete(key); });
    }
    return managers.get(key)!;
  }
  async function dispose() {
    await Promise.allSettled([...managers.values()].map(async value => (await value).jobs.dispose()));
    managers.clear();
  }
  pi.on("session_shutdown", dispose);
  pi.on("session_start", dispose);
  pi.on("agent_settled", async event => { if (event.aborted) await dispose(); });
  pi.on("before_agent_start", (event, ctx) => {
    event.systemPromptOptions.sections.helixharness = renderContext(binding(ctx))
      + (scope ? `\nCurrent isolated job scope: ${JSON.stringify(scope)}\nNever escalate these scopes. AFK questions must return to the parent.` : "");
  });
  for (const command of COMMANDS) pi.registerCommand(`helix:${command}`, {
    description: command === "status" ? "HelixHarness — 只读查看需求阶段、任务进度和下一步命令" : `HelixHarness ${command} — canonical workflow`,
    handler: async (args, ctx) => {
      // A command must not be silently queued with a stale repository or session binding.
      if (!ctx.isIdle()) throw new Error("pi_command_busy: wait for the current turn or cancel it");
      const bound = binding(ctx);
      if (scope) throw new Error("pi_job_commands_not_available: follow the supplied dispatch contract");
      if (command === "status") {
        const output = await runStatus(root, ctx, args);
        pi.sendMessage({ customType: "helix-status", content: output.content, display: true, details: output.details }, { triggerTurn: false });
      } else {
        await preflight(bound);
        pi.sendUserMessage(renderCommand(bound, command, args), { expandPromptTemplates: false });
      }
    },
  });
  pi.registerTool({ name: "helix_skill", label: "Helix method", description: `Read a canonical Helix method: ${METHODS.join(", ")}.`,
    parameters: Type.Object({ name: Type.String() }),
    async execute(_id, args, _signal, _update, ctx) {
      if (["d-d2c", "d2c-fidelity-evaluator"].includes(args.name)) {
        return result({ status: "unsupported", reason: "pi_d2c_native_acceptance_pending", message: "The Pi adapter does not support D2C completion." });
      }
      return result(renderSkill(binding(ctx), args.name));
    },
  });
  pi.registerTool({ name: "helix_runtime", label: "Helix runtime", description: "Execute a bundled scripts/*.py with verified Python, native session binding and job scope checks. Map canonical Python CLI examples to this tool, including UT atomic publication; do not bypass a scope rejection with Bash.",
    parameters: Type.Object({
      script: Type.String({ description: "Current installation-relative Python script, e.g. scripts/ut_artifacts.py. Not a basename, absolute path, launcher or shell command." }),
      args: Type.Array(Type.String(), { description: "Separate argv items, e.g. [\"--repo-root\", \"/absolute/repo\", \"--feature\", \"example\", \"aggregate\", \"--workers\", \"1\"]. No shell quoting or command string." }),
    }),
    async execute(_id, args, signal, _update, ctx) {
      if (scope?.readonly) throw new Error("pi_job_readonly_runtime_forbidden");
      const bound = binding(ctx);
      if (scope) assertRuntimeScope(scope, bound.repoRoot, args.script, args.args);
      const prepared = managers.has(managerKey(bound)) ? await managers.get(managerKey(bound)) : undefined;
      const environment = prepared ? { TMPDIR: prepared.temporaryBase, TMP: prepared.temporaryBase, TEMP: prepared.temporaryBase } : {};
      const output = await runRuntime(bound, args.script, args.args, signal, environment);
      if (output.code !== 0) throw new Error(`pi_runtime_failed: ${JSON.stringify(output)}`);
      return result(output);
    },
  });
  pi.registerTool({ name: "helix_ask", label: "Helix question", description: "Request an explicit user choice or text. Cancellation is not approval. AFK child questions return to their parent.",
    parameters: Type.Object({ question: Type.String(), options: Type.Optional(strings) }),
    async execute(_id, args, signal, _update, ctx) {
      binding(ctx);
      if (!ctx.hasUI || signal?.aborted) return result({ status: "input_required", question: args.question, options: args.options });
      // RPC children expose the dialog to JobManager, which records it and responds cancelled.
      const answer = args.options?.length ? await ctx.ui.select(args.question, args.options, { signal }) : await ctx.ui.input(args.question, undefined, { signal });
      return result(!answer?.trim() || (args.options?.length && !args.options.includes(answer)) || scope || signal?.aborted ? { status: "input_required", question: args.question, options: args.options }
        : { status: "answered", answer });
    },
  });
  pi.registerTool({ name: "helix_job", label: "Helix isolated jobs", description: "Prepare scoped temporary paths, spawn, wait for, or cancel real isolated Pi RPC sessions. UT calls prepare first for worker paths. Read resources.subagent_protocol for complete JobSpec examples. New jobs inherit this parent's current model/thinking. Bounded wait returning running is not failure or completion. Independent reviews require different jobs; a native failed/cancelled job must not be retried by changing its ID.",
    parameters: Type.Object({ action: Type.Union([Type.Literal("prepare"), Type.Literal("spawn"), Type.Literal("wait"), Type.Literal("cancel")]),
      ids: Type.Optional(strings), timeout_ms: Type.Optional(Type.Number({ minimum: 0, maximum: 10000 })),
      spec: Type.Optional(Type.Object({
        job_id: Type.String({ description: "Stable logical ID for this dispatch. Repeating the same ID/spec retrieves it; changing ID does not authorize retry after native failure." }),
        ownership_root: Type.String({ description: "Absolute canonical repository cwd within this session's registered ownership roots." }),
        prompt_source: Type.String({ description: "Canonical contract file in the current installation, e.g. skills/code-review/SKILL.md for a reviewer. Not a temporary prompt file. Its resolved path must also be explicitly readable in read_scope." }),
        prompt: Type.String({ description: "Self-contained dynamic task and complete dispatch facts. Put custom instructions here, not in a new prompt_source file." }),
        read_scope: Type.Array(Type.String(), { description: "Explicit absolute files/directories, including the installed prompt_source, the required hosts/pi/runtime.md and all task inputs. Use only authorized paths; no automatic scope expansion." }),
        write_scope: Type.Array(Type.String(), { description: "Explicit absolute owned output paths. Read-only reviewers use []; UT workers include their own result/findings/defects and exact .tmp staging paths, not parent queue/session files." }),
        forbidden_scope: Type.Array(Type.String(), { description: "Explicit absolute paths this job must never write. Does not grant permission to read them." }),
        depends_on: Type.Optional(Type.Array(Type.String(), { description: "Existing job IDs whose native completion is required; parent must also validate their business results." })),
        expected_artifacts: Type.Optional(Type.Array(Type.String(), { description: "Expected artifact paths. Read-only review results return in final; do not grant write scope to publish them." })),
        validation: Type.Optional(Type.Array(Type.String(), { description: "Validation statements as strings; preserve a structured canonical validation object as a JSON string if needed." })),
        delegation_policy: Type.Union([Type.Literal("leaf"), Type.Literal("may_delegate")], { description: "Reviewers and UT workers use leaf. Only a Workspace Apply RepoJob using commands/apply.md may_delegate." }),
        interaction_mode: Type.Optional(Type.Literal("afk")),
      })) }),
    async execute(_id, args, signal, _update, ctx) {
      if (scope?.delegation_policy === "leaf") throw new Error("pi_job_delegation_not_allowed");
      if (signal?.aborted) throw new Error("pi_job_call_cancelled");
      const prepared = await manager(ctx);
      const { jobs } = prepared;
      if (args.action === "prepare") return result({ status: "ready", ownership_roots: prepared.roots,
        temporary_base: prepared.temporaryBase, project_temp_root: prepared.projectTempRoot,
        worker_path_template: path.join(prepared.projectTempRoot, "worker-{ID}") });
      const cancel = () => { void jobs.cancel(args.spec ? [args.spec.job_id] : args.ids ?? []).catch(() => {}); };
      signal?.addEventListener("abort", cancel, { once: true });
      try {
        if (signal?.aborted) throw new Error("pi_job_call_cancelled");
        if (args.action === "spawn") {
          if (!args.spec) throw new Error("pi_job_spec_required");
          if (!ctx.model) throw new Error("pi_job_model_unavailable");
          const thinkingLevel = ctx.thinkingLevel ?? pi.getThinkingLevel?.();
          if (!isThinkingLevel(thinkingLevel)) throw new Error("pi_job_thinking_unavailable");
          // Capture the effective parent selection per dispatch; never change personal defaults or live jobs.
          jobs.setExecutionSelection(ctx.model.provider, ctx.model.id, thinkingLevel);
          return result(await jobs.spawn(args.spec));
        }
        if (!args.ids?.length) throw new Error("pi_job_ids_required");
        return result(args.action === "cancel" ? await jobs.cancel(args.ids) : await jobs.wait(args.ids, args.timeout_ms ?? 1000));
      } finally {
        signal?.removeEventListener("abort", cancel);
      }
    },
  });
  pi.registerTool({ name: "helix_readonly_shell", label: "Helix read-only Git", description: "Fixed read-only Git operations for isolated reviewers: status, diff, staged-diff, log, ls-files. No arbitrary shell.",
    parameters: Type.Object({ operation: Type.String(), revision: Type.Optional(Type.String()) }),
    async execute(_id, args, signal, _update, ctx) {
      const bound = binding(ctx);
      if (scope) assertScopePath(scope, bound.repoRoot, "read");
      const output = await readonlyGit(bound.repoRoot, args.operation, args.revision, signal);
      if (output.code !== 0) throw new Error(`pi_readonly_query_failed: ${JSON.stringify(output)}`);
      return result(output);
    },
  });
  pi.on("tool_call", async (event, ctx) => {
    try {
      const bound = binding(ctx);
      const input = event.input as Record<string, unknown>;
      if (["write", "edit"].includes(event.toolName)) {
        if (typeof input.path !== "string") throw new Error("pi_write_path_missing");
        guardUtWrite(bound.repoRoot, input.path);
        if (scope) assertScopePath(scope, input.path, "write");
      }
      if (scope && ["read", "grep", "find", "ls"].includes(event.toolName)) {
        assertScopePath(scope, typeof input.path === "string" ? input.path : bound.repoRoot, "read");
      }
      if (scope?.readonly && !["read", "grep", "find", "ls", "helix_readonly_shell", "helix_skill"].includes(event.toolName)) {
        throw new Error("pi_job_readonly_tool_forbidden");
      }
      if (event.toolName === "bash" && typeof input.command === "string") {
        // Prefix only this invocation. Other sessions never inherit a mutable global identity.
        const prepared = managers.has(managerKey(bound)) ? await managers.get(managerKey(bound)) : undefined;
        const temp = prepared && shellQuote(bashPath(prepared.temporaryBase));
        const temporary = temp ? ` TMPDIR=${temp} TMP=${temp} TEMP=${temp}` : "";
        input.command = `export HELIXHARNESS_PLATFORM=pi HELIXHARNESS_SESSION_ID=${shellQuote(bound.sessionId)} HELIXHARNESS_SESSION_CWD=${shellQuote(bashPath(bound.repoRoot))} HELIXHARNESS_SESSION_LOG_PATH=''${temporary};\n${input.command}`;
      }
    } catch (error) { return { block: true, reason: String(error) }; }
  });
  pi.on("tool_result", async (event, ctx) => {
    if (!event.isError && ["write", "edit"].includes(event.toolName)) {
      const warning = await projectChecks(binding(ctx));
      if (warning) return { content: [...event.content, { type: "text" as const, text: warning }], details: event.details, isError: event.isError };
    }
  });
}
