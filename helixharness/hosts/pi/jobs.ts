/** Pi RPC job transport. Workflow completion remains the canonical parent's decision. */
import { spawn, type ChildProcessWithoutNullStreams, type SpawnOptionsWithoutStdio } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { lstatSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { existingPath } from "./core.ts";

export const JOB_SCOPE_ENV = "HELIXHARNESS_PI_JOB_SCOPE";
const MAX_SCOPE_BYTES = 32 * 1024;
const MAX_PROMPT_BYTES = 1024 * 1024;
const MAX_RECORD_BYTES = 2 * 1024 * 1024;
const MAX_FINAL_BYTES = 256 * 1024;
const MAX_ERROR_CLASSIFICATION_CHARS = 4096;
const TERMINAL = new Set<JobState>(["completed", "failed", "cancelled"]);
const THINKING_LEVELS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
const STOP_REASONS = new Set(["stop", "length", "toolUse", "error", "aborted"]);

export type JobState = "spawning" | "running" | "completed" | "failed" | "cancelled";
export type PiThinkingLevel = typeof THINKING_LEVELS[number];
export function isThinkingLevel(value: unknown): value is PiThinkingLevel {
  return typeof value === "string" && (THINKING_LEVELS as readonly string[]).includes(value);
}

/** Safe scalar observations only; a recovered stream error is not a failed job. */
export interface JobDiagnostics {
  requested_thinking: PiThinkingLevel | "unknown";
  effective_thinking: PiThinkingLevel | "unknown";
  final_stop_reason: "stop" | "length" | "toolUse" | "error" | "aborted" | "unknown";
  final_bytes: number;
  last_error_class: "stream_terminated_early" | "provider_error" | "unknown" | null;
  stream_error_count: number;
  native_retry_count: number;
  settled: boolean;
  settled_aborted: boolean | null;
  exit_code: number | null;
  exit_signal: NodeJS.Signals | null;
}
export interface JobSpec {
  job_id: string;
  ownership_root: string;
  prompt_source: string;
  prompt: string;
  read_scope: string[];
  write_scope: string[];
  forbidden_scope: string[];
  depends_on?: string[];
  expected_artifacts?: string[];
  validation?: string[];
  delegation_policy: "leaf" | "may_delegate";
  interaction_mode?: "afk";
}

/** Inherited only by a child process owned by this manager, never a business artifact. */
export interface JobScope {
  version: 1;
  job_id: string;
  owner_session_id: string;
  plugin_root: string;
  ownership_root: string;
  read_scope: string[];
  write_scope: string[];
  forbidden_scope: string[];
  delegation_policy: "leaf" | "may_delegate";
  interaction_mode: "afk";
  depth: number;
  max_depth: 2;
  readonly: boolean;
}

export interface JobSnapshot {
  job_id: string;
  state: JobState;
  native_session_id?: string;
  cwd: string;
  final: string;
  error?: string;
  questions: Array<{ method: string; title?: string; message?: string; options?: string[] }>;
  stderr_bytes: number;
  diagnostics: JobDiagnostics;
}

export interface JobManagerOptions {
  pluginRoot: string;
  parentSessionId: string;
  cwd: string;
  provider?: string;
  model?: string;
  thinkingLevel?: PiThinkingLevel;
  cliPath?: string;
  executable?: string;
  /** Absolute sys.executable from the verified native Windows interpreter. */
  windowsPython?: string;
  env?: NodeJS.ProcessEnv;
  concurrency?: number;
  depth?: number;
  parentScope?: JobScope;
  ownershipRoots?: string[];
  allowedReadRoots?: string[];
  temporaryRoot?: string;
  startupTimeoutMs?: number;
  shutdownTimeoutMs?: number;
  /** Test injection; production uses node:child_process.spawn. */
  spawnProcess?: (command: string, args: string[], options: SpawnOptionsWithoutStdio) => ChildProcessWithoutNullStreams;
}

interface Pending {
  command: string;
  resolve: (value: any) => void;
  reject: (error: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}
interface RunningJob {
  spec: JobSpec;
  scope: JobScope;
  signature: string;
  snapshot: JobSnapshot;
  child: ChildProcessWithoutNullStreams;
  pending: Map<string, Pending>;
  buffer: string;
  promptAccepted: boolean;
  settled: boolean;
  settledAborted: boolean;
  finalStopReason?: string;
  cancelRequested: boolean;
  closeRequested: boolean;
  closed: boolean;
  shutdownTimer?: ReturnType<typeof setTimeout>;
  killTimer?: ReturnType<typeof setTimeout>;
  ready: Promise<JobSnapshot>;
}

function fail(reason: string): never { throw new Error(reason); }
function classifyError(value: unknown): NonNullable<JobDiagnostics["last_error_class"]> {
  if (typeof value !== "string" || !value) return "unknown";
  // Inspect a bounded prefix transiently. Never retain provider URLs, headers or error bodies.
  const message = value.slice(0, MAX_ERROR_CLASSIFICATION_CHARS);
  return /stream (?:ended|terminated) (?:before|without|early)|stream_terminated_early/i.test(message)
    ? "stream_terminated_early" : "provider_error";
}
function text(value: unknown, label: string): string {
  if (typeof value !== "string" || !value || /[\x00-\x1f\x7f]/.test(value)) fail(`pi_job_invalid_${label}`);
  return value;
}
function within(root: string, candidate: string): boolean {
  const relative = path.relative(root, candidate);
  return !relative || (!path.isAbsolute(relative) && relative !== ".." && !relative.startsWith(`..${path.sep}`));
}

/** Resolve existing symlinks even when the final write target does not exist yet. */
export function canonicalJobPath(value: string): string {
  text(value, "path");
  if (!path.isAbsolute(value)) fail("pi_job_path_not_absolute");
  const absolute = path.resolve(value);
  let parent = absolute;
  const suffix: string[] = [];
  while (true) {
    try { lstatSync(parent); break; }
    catch (error) { if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error; }
    const next = path.dirname(parent);
    if (next === parent) fail("pi_job_path_unresolvable");
    suffix.unshift(path.basename(parent));
    parent = next;
  }
  return path.join(existingPath(parent), ...suffix);
}

function pathList(value: unknown, label: string): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) fail(`pi_job_invalid_${label}`);
  return [...new Set(value.map((item) => canonicalJobPath(item)))].sort();
}
function directory(value: string): string {
  const result = canonicalJobPath(value);
  if (!statSync(result).isDirectory()) fail("pi_job_directory_required");
  return result;
}
function validateScope(value: unknown): JobScope {
  if (!value || typeof value !== "object" || Array.isArray(value)) fail("pi_job_scope_invalid");
  const scope = value as JobScope;
  if (scope.version !== 1 || scope.max_depth !== 2 || !Number.isInteger(scope.depth) || scope.depth < 1 || scope.depth > 2
    || !["leaf", "may_delegate"].includes(scope.delegation_policy) || scope.interaction_mode !== "afk"
    || typeof scope.readonly !== "boolean" || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/.test(scope.job_id)) fail("pi_job_scope_invalid");
  text(scope.owner_session_id, "owner_session");
  const result: JobScope = { ...scope, plugin_root: directory(scope.plugin_root), ownership_root: directory(scope.ownership_root),
    read_scope: pathList(scope.read_scope, "read_scope"), write_scope: pathList(scope.write_scope, "write_scope"),
    forbidden_scope: pathList(scope.forbidden_scope, "forbidden_scope") };
  if (result.readonly !== (result.write_scope.length === 0) || (result.depth === 2 && result.delegation_policy !== "leaf")) fail("pi_job_scope_invalid");
  return result;
}

export function readJobScope(env: NodeJS.ProcessEnv = process.env): JobScope | undefined {
  const encoded = env[JOB_SCOPE_ENV];
  if (!encoded) return undefined;
  if (Buffer.byteLength(encoded) > MAX_SCOPE_BYTES) fail("pi_job_scope_too_large");
  let value: unknown;
  try { value = JSON.parse(encoded); } catch { fail("pi_job_scope_invalid"); }
  return validateScope(value);
}

export function assertScopePath(scope: JobScope, value: string, operation: "read" | "write"): string {
  const candidate = canonicalJobPath(path.isAbsolute(value) ? value : path.resolve(scope.ownership_root, value));
  const allowed = operation === "read" ? scope.read_scope : scope.write_scope;
  if (!allowed.some((root) => within(root, candidate))) fail(`pi_job_${operation}_scope_violation`);
  if (operation === "write" && (scope.readonly || scope.forbidden_scope.some((root) => within(root, candidate)))) {
    fail("pi_job_write_scope_violation");
  }
  return candidate;
}

export class JobManager {
  private readonly options: JobManagerOptions;
  private readonly jobs = new Map<string, RunningJob>();
  private readonly listeners = new Set<() => void>();
  private readonly pluginRoot: string;
  private readonly cwd: string;
  private readonly parentScope?: JobScope;
  private readonly depth: number;
  private readonly concurrency: number;
  private readonly ownershipRoots: string[];
  private readonly allowedReadRoots: string[];
  private readonly temporaryRoot?: string;
  private modelSelection: { provider?: string; model?: string; thinkingLevel?: PiThinkingLevel };
  private disposed = false;

  constructor(options: JobManagerOptions) {
    this.options = options;
    if (options.thinkingLevel !== undefined && !isThinkingLevel(options.thinkingLevel)) fail("pi_job_thinking_unavailable");
    this.modelSelection = { provider: options.provider, model: options.model, thinkingLevel: options.thinkingLevel };
    this.pluginRoot = directory(options.pluginRoot);
    this.cwd = directory(options.cwd);
    text(options.parentSessionId, "parent_session");
    this.parentScope = options.parentScope ? validateScope(options.parentScope) : undefined;
    this.depth = this.parentScope?.depth ?? options.depth ?? 0;
    if (!Number.isInteger(this.depth) || this.depth < 0 || this.depth > 2) fail("pi_job_invalid_depth");
    if (this.parentScope && (this.parentScope.plugin_root !== this.pluginRoot || this.parentScope.ownership_root !== this.cwd)) fail("pi_job_parent_scope_mismatch");
    this.concurrency = options.concurrency ?? 3;
    if (!Number.isInteger(this.concurrency) || this.concurrency < 2 || this.concurrency > 8) fail("pi_job_invalid_concurrency");
    this.ownershipRoots = (options.ownershipRoots ?? [this.cwd]).map(directory);
    // A Workspace reviewer inherits exact allowed files and dependency roots from its RepoJob.
    this.allowedReadRoots = this.parentScope?.read_scope
      ?? [...this.ownershipRoots, this.pluginRoot, ...(options.allowedReadRoots ?? []).map(directory)];
    this.temporaryRoot = options.temporaryRoot ? directory(options.temporaryRoot) : undefined;
  }

  private notify(): void { for (const callback of this.listeners) callback(); }
  private snapshot(job: RunningJob): JobSnapshot {
    return { ...job.snapshot, questions: structuredClone(job.snapshot.questions), diagnostics: { ...job.snapshot.diagnostics } };
  }
  list(): JobSnapshot[] { return [...this.jobs.values()].map((job) => this.snapshot(job)); }

  /** Existing jobs keep their native model and handles; only a new job uses this choice. */
  setModel(provider: string, model: string): void {
    if (this.disposed) fail("pi_job_manager_disposed");
    this.modelSelection = { ...this.modelSelection, provider: text(provider, "provider"), model: text(model, "model") };
  }

  /** Capture the current parent choice atomically; never mutate an already-running child. */
  setExecutionSelection(provider: string, model: string, thinkingLevel: PiThinkingLevel): void {
    if (this.disposed) fail("pi_job_manager_disposed");
    if (!isThinkingLevel(thinkingLevel)) fail("pi_job_thinking_unavailable");
    this.modelSelection = { provider: text(provider, "provider"), model: text(model, "model"), thinkingLevel };
  }

  private normalize(spec: JobSpec): { spec: JobSpec; scope: JobScope; signature: string } {
    if (!spec || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/.test(spec.job_id)) fail("pi_job_invalid_id");
    if (this.depth >= 2 || this.parentScope?.delegation_policy === "leaf") fail("pi_job_delegation_not_allowed");
    if (!["leaf", "may_delegate"].includes(spec.delegation_policy) || (spec.interaction_mode && spec.interaction_mode !== "afk")) fail("pi_job_invalid_policy");
    if (this.depth + 1 === 2 && spec.delegation_policy !== "leaf") fail("pi_job_depth_exceeded");
    if (typeof spec.prompt !== "string" || !spec.prompt.trim() || Buffer.byteLength(spec.prompt) > MAX_PROMPT_BYTES) fail("pi_job_invalid_prompt");
    const ownership = directory(spec.ownership_root);
    if (!this.ownershipRoots.some((root) => within(root, ownership))) fail("pi_job_ownership_outside_roots");
    text(spec.prompt_source, "prompt_source");
    const source = canonicalJobPath(path.isAbsolute(spec.prompt_source) ? spec.prompt_source : path.join(this.pluginRoot, spec.prompt_source));
    if (!within(this.pluginRoot, source) || !statSync(source).isFile()) fail("pi_job_prompt_source_invalid");
    if (spec.delegation_policy === "may_delegate" && source !== path.join(this.pluginRoot, "commands/apply.md")) fail("pi_job_delegation_contract_invalid");
    const reads = pathList(spec.read_scope, "read_scope");
    const writes = pathList(spec.write_scope, "write_scope");
    const forbidden = pathList(spec.forbidden_scope, "forbidden_scope");
    if (this.depth > 0 && writes.length) fail("pi_job_nested_reviewer_must_be_readonly");
    if (!reads.some((root) => within(root, source))) fail("pi_job_prompt_source_not_readable");
    if (reads.some((target) => !this.allowedReadRoots.some((root) => within(root, target))
      && !(this.temporaryRoot && within(this.temporaryRoot, target)))) fail("pi_job_read_scope_outside_roots");
    if (writes.some((target) => !within(ownership, target) && !(this.temporaryRoot && within(this.temporaryRoot, target)))) fail("pi_job_write_scope_outside_roots");
    if (writes.some((target) => forbidden.some((root) => within(root, target)))) fail("pi_job_write_scope_forbidden");
    if (this.parentScope) {
      for (const target of reads) assertScopePath(this.parentScope, target, "read");
      for (const target of writes) assertScopePath(this.parentScope, target, "write");
    }
    // Fixed property order keeps an identical dispatch idempotent across JSON decoders.
    const normalized: JobSpec = { job_id: spec.job_id, ownership_root: ownership, prompt_source: source, prompt: spec.prompt,
      read_scope: reads, write_scope: writes, forbidden_scope: forbidden,
      depends_on: spec.depends_on ?? [], expected_artifacts: spec.expected_artifacts ?? [], validation: spec.validation ?? [],
      delegation_policy: spec.delegation_policy, interaction_mode: "afk" };
    for (const field of [normalized.depends_on, normalized.expected_artifacts, normalized.validation]) {
      if (!Array.isArray(field) || field.some((value) => typeof value !== "string")) fail("pi_job_invalid_contract");
    }
    const scope: JobScope = { version: 1, job_id: spec.job_id, owner_session_id: this.options.parentSessionId,
      plugin_root: this.pluginRoot, ownership_root: ownership, read_scope: reads, write_scope: writes,
      forbidden_scope: this.parentScope ? [...new Set([...this.parentScope.forbidden_scope, ...forbidden])] : forbidden,
      delegation_policy: spec.delegation_policy, interaction_mode: "afk", depth: this.depth + 1, max_depth: 2,
      readonly: writes.length === 0 };
    if (Buffer.byteLength(JSON.stringify(scope)) > MAX_SCOPE_BYTES) fail("pi_job_scope_too_large");
    return { spec: normalized, scope, signature: createHash("sha256").update(JSON.stringify(normalized)).digest("hex") };
  }

  async spawn(spec: JobSpec): Promise<JobSnapshot> {
    if (this.disposed) fail("pi_job_manager_disposed");
    const normalized = this.normalize(spec);
    const previous = this.jobs.get(spec.job_id);
    if (previous) {
      if (previous.signature !== normalized.signature) fail("pi_job_id_conflict");
      await previous.ready;
      return this.snapshot(previous);
    }
    for (const dependency of normalized.spec.depends_on!) {
      if (this.jobs.get(dependency)?.snapshot.state !== "completed") fail("pi_job_dependency_not_completed");
    }
    const active = [...this.jobs.values()].filter((job) => !job.closed);
    if (active.length >= this.concurrency) fail("pi_job_capacity");
    for (const job of active) {
      if (normalized.scope.write_scope.some((a) => job.scope.write_scope.some((b) => within(a, b) || within(b, a)))) fail("pi_job_write_scope_overlap");
    }
    const cli = canonicalJobPath(this.options.cliPath ?? process.argv[1] ?? "");
    if (!statSync(cli).isFile()) fail("pi_job_cli_unavailable");
    const extension = canonicalJobPath(path.join(this.pluginRoot, "hosts/pi/extension.ts"));
    if (!within(this.pluginRoot, extension) || !statSync(extension).isFile()) fail("pi_job_extension_unavailable");
    const tools = ["read", "grep", "find", "ls", "helix_readonly_shell", "helix_skill"];
    if (!normalized.scope.readonly) tools.push("bash", "edit", "write", "helix_runtime", "helix_ask");
    if (normalized.scope.delegation_policy === "may_delegate") tools.push("helix_job");
    const args = ["--mode", "rpc", "--no-session", "--no-extensions", "-e", extension,
      "--no-skills", "--no-context-files", "--no-prompt-templates", "--no-mcp", "--no-themes", "--tools", tools.join(",")];
    if (this.modelSelection.provider) args.push("--provider", text(this.modelSelection.provider, "provider"));
    if (this.modelSelection.model) args.push("--model", text(this.modelSelection.model, "model"));
    if (this.modelSelection.thinkingLevel !== undefined) args.push("--thinking", this.modelSelection.thinkingLevel);
    if (process.platform === "win32" && /\.(cmd|bat)$/i.test(cli)) fail("pi_job_cli_js_entry_required");
    const script = /\.[cm]?js$/i.test(cli);
    const executable = this.options.executable ?? (script ? process.execPath : cli);
    const launchArgs = script ? [cli, ...args] : args;
    const env = { ...(this.options.env ?? process.env), [JOB_SCOPE_ENV]: JSON.stringify(normalized.scope) };
    let command = executable;
    let commandArgs = launchArgs;
    if (process.platform === "win32") {
      const python = this.options.windowsPython;
      if (!python || !path.isAbsolute(python)) fail("pi_job_verified_windows_python_required");
      command = python;
      const supervisor = fileURLToPath(new URL("./windows_rpc_job.py", import.meta.url));
      commandArgs = ["-IB", supervisor, "supervise", String(process.pid), executable, ...launchArgs];
    }
    const child = (this.options.spawnProcess ?? spawn)(command, commandArgs, {
      cwd: normalized.scope.ownership_root, env, stdio: "pipe", windowsHide: true,
    }) as ChildProcessWithoutNullStreams;
    const job: RunningJob = {
      ...normalized, child, snapshot: { job_id: spec.job_id, state: "spawning", cwd: normalized.scope.ownership_root,
        final: "", questions: [], stderr_bytes: 0, diagnostics: {
          requested_thinking: this.modelSelection.thinkingLevel ?? "unknown", effective_thinking: "unknown",
          final_stop_reason: "unknown", final_bytes: 0, last_error_class: null, stream_error_count: 0,
          native_retry_count: 0, settled: false, settled_aborted: null, exit_code: null, exit_signal: null,
        } }, pending: new Map(), buffer: "", promptAccepted: false,
      settled: false, settledAborted: false, cancelRequested: false, closeRequested: false, closed: false,
      ready: Promise.resolve(undefined as unknown as JobSnapshot),
    };
    this.jobs.set(spec.job_id, job);
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => this.consume(job, chunk));
    child.stderr.on("data", (chunk: Buffer) => { job.snapshot.stderr_bytes += chunk.length; });
    child.on("error", () => this.failJob(job, "pi_job_process_start_failed"));
    child.stdin.on("error", () => { if (!job.closeRequested) this.failJob(job, "pi_job_stdin_failed"); });
    child.on("close", (code: number | null, signal: NodeJS.Signals | null) => this.closed(job, code, signal));
    job.ready = this.start(job);
    this.notify();
    return job.ready;
  }

  private async start(job: RunningJob): Promise<JobSnapshot> {
    try {
      const state = await this.request(job, "get_state");
      job.snapshot.diagnostics.effective_thinking = isThinkingLevel(state?.thinkingLevel) ? state.thinkingLevel : "unknown";
      const nativeId = text(state?.sessionId, "native_session_id");
      if (nativeId === this.options.parentSessionId || [...this.jobs.values()].some((other) => other !== job && other.snapshot.native_session_id === nativeId)) fail("pi_job_native_session_conflict");
      job.snapshot.native_session_id = nativeId;
      if (job.cancelRequested || job.closed) return this.snapshot(job);
      const contract = { ...job.spec };
      const source = readFileSync(job.spec.prompt_source, "utf8");
      const prompt = `You are the executor of this HelixHarness job. Execute the complete canonical prompt below.\n`
        + `Interaction is afk: return a precise blocker when user input is required; never assume approval.\n`
        + `${job.scope.delegation_policy === "leaf" ? "This is a leaf job. Do not delegate." : "Only delegate the independent reviewers required by this job; children must be leaf."}\n`
        + `For a Workspace RepoJob, parse the complete RepoJob JSON supplied in dispatch prompt, retain its router identity and completion_check, and bind canonical $ARGUMENTS from that RepoJob.arguments. Never execute its slash command as shell. Missing required RepoJob fields are blockers.\n`
        + `Dispatch contract:\n${JSON.stringify(contract)}\nCanonical prompt (${job.spec.prompt_source}):\n${source}\n`;
      if (Buffer.byteLength(prompt) > MAX_PROMPT_BYTES) fail("pi_job_prompt_too_large");
      const accepted = await this.request(job, "prompt", { message: prompt });
      if (accepted?.disposition !== "started") fail("pi_job_prompt_not_started");
      job.promptAccepted = true;
      if (!TERMINAL.has(job.snapshot.state)) job.snapshot.state = "running";
      this.finalizeRun(job);
      this.notify();
    } catch (error) {
      if (!job.cancelRequested) this.failJob(job, error instanceof Error ? error.message : "pi_job_start_failed");
    }
    return this.snapshot(job);
  }

  private request(job: RunningJob, command: string, data: Record<string, unknown> = {}): Promise<any> {
    if (job.closed || job.closeRequested) return Promise.reject(new Error("pi_job_process_closed"));
    const id = randomUUID();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        job.pending.delete(id);
        reject(new Error("pi_job_rpc_timeout"));
      }, this.options.startupTimeoutMs ?? 20000);
      job.pending.set(id, { command, resolve, reject, timer });
      job.child.stdin.write(`${JSON.stringify({ id, type: command, ...data })}\n`, (error) => {
        if (error) {
          const pending = job.pending.get(id);
          if (pending) { clearTimeout(pending.timer); job.pending.delete(id); pending.reject(new Error("pi_job_stdin_failed")); }
        }
      });
    });
  }

  private consume(job: RunningJob, chunk: string): void {
    if (job.closed) return;
    job.buffer += chunk;
    let newline: number;
    while ((newline = job.buffer.indexOf("\n")) !== -1) {
      const line = job.buffer.slice(0, newline).replace(/\r$/, "");
      job.buffer = job.buffer.slice(newline + 1);
      if (Buffer.byteLength(line) > MAX_RECORD_BYTES) { this.failJob(job, "pi_job_output_limit"); return; }
      if (!line) continue;
      let event: any;
      try { event = JSON.parse(line); } catch { this.failJob(job, "pi_job_rpc_invalid_json"); return; }
      this.event(job, event);
    }
    if (Buffer.byteLength(job.buffer) > MAX_RECORD_BYTES) this.failJob(job, "pi_job_output_limit");
  }

  private event(job: RunningJob, event: any): void {
    if (!event || typeof event !== "object") { this.failJob(job, "pi_job_rpc_invalid_record"); return; }
    if (event.type === "response") {
      const pending = job.pending.get(event.id);
      if (!pending) return;
      clearTimeout(pending.timer);
      job.pending.delete(event.id);
      if (event.command !== pending.command || event.success !== true) pending.reject(new Error(`pi_job_rpc_${pending.command}_failed`));
      else pending.resolve(event.data);
    } else if (event.type === "message_end" && event.message?.role === "assistant") {
      this.assistant(job, event.message);
      if (event.message.stopReason === "error") {
        if (job.snapshot.diagnostics.last_error_class === "stream_terminated_early") job.snapshot.diagnostics.stream_error_count++;
      }
    } else if (event.type === "agent_end") {
      const messages = Array.isArray(event.messages) ? event.messages : [];
      const last = messages.findLast((message: any) => message?.role === "assistant");
      if (last) this.assistant(job, last);
      // Low-level runs can retry or compact. Only agent_settled closes the run.
    } else if (event.type === "auto_retry_start") {
      // The same request can emit several retries; count events, not their restarting attempt numbers.
      job.snapshot.diagnostics.native_retry_count++;
    } else if (event.type === "agent_settled") {
      job.settled = true;
      job.settledAborted = event.aborted !== false;
      job.snapshot.diagnostics.settled = true;
      job.snapshot.diagnostics.settled_aborted = job.settledAborted;
      this.finalizeRun(job);
    } else if (event.type === "extension_ui_request" && ["select", "confirm", "input", "editor"].includes(event.method)) {
      job.snapshot.questions.push({ method: event.method, title: typeof event.title === "string" ? event.title : undefined,
        message: typeof event.message === "string" ? event.message : undefined,
        options: Array.isArray(event.options) ? event.options.filter((item: unknown) => typeof item === "string") : undefined });
      if (job.snapshot.questions.length > 8) { this.failJob(job, "pi_job_user_input_required"); return; }
      job.child.stdin.write(`${JSON.stringify({ type: "extension_ui_response", id: event.id, cancelled: true })}\n`);
    }
  }

  private assistant(job: RunningJob, message: any): void {
    const content = Array.isArray(message.content) ? message.content : [];
    const final = content.filter((block: any) => block?.type === "text" && typeof block.text === "string").map((block: any) => block.text).join("\n");
    if (Buffer.byteLength(final) > MAX_FINAL_BYTES) { this.failJob(job, "pi_job_output_limit"); return; }
    job.snapshot.final = final;
    job.finalStopReason = message.stopReason;
    job.snapshot.diagnostics.final_bytes = Buffer.byteLength(final);
    job.snapshot.diagnostics.final_stop_reason = STOP_REASONS.has(message.stopReason) ? message.stopReason : "unknown";
    if (message.stopReason === "error") job.snapshot.diagnostics.last_error_class = classifyError(message.errorMessage);
  }

  private finalizeRun(job: RunningJob): void {
    if (!job.promptAccepted || !job.settled || job.closeRequested) return;
    if (job.cancelRequested || job.settledAborted || job.finalStopReason === "aborted") job.cancelRequested = true;
    else if (job.snapshot.questions.length) job.snapshot.error = "pi_job_user_input_required";
    else if (job.finalStopReason !== "stop" || !job.snapshot.final.trim()) job.snapshot.error = "pi_job_final_invalid";
    this.close(job);
  }

  private failJob(job: RunningJob, reason: string): void {
    if (TERMINAL.has(job.snapshot.state)) return;
    job.snapshot.error = reason;
    job.snapshot.state = job.cancelRequested ? "cancelled" : "failed";
    this.close(job);
    this.notify();
  }

  private close(job: RunningJob): void {
    if (job.closeRequested || job.closed) return;
    job.closeRequested = true;
    job.child.stdin.end();
    job.shutdownTimer = setTimeout(() => {
      if (job.closed) return;
      job.child.kill("SIGTERM");
      job.killTimer = setTimeout(() => { if (!job.closed) job.child.kill("SIGKILL"); }, this.options.shutdownTimeoutMs ?? 3000);
      job.killTimer.unref?.();
    }, this.options.shutdownTimeoutMs ?? 3000);
    job.shutdownTimer.unref?.();
  }

  private closed(job: RunningJob, code: number | null, signal: NodeJS.Signals | null): void {
    job.closed = true;
    job.snapshot.diagnostics.exit_code = code;
    job.snapshot.diagnostics.exit_signal = signal;
    clearTimeout(job.shutdownTimer); clearTimeout(job.killTimer);
    for (const pending of job.pending.values()) { clearTimeout(pending.timer); pending.reject(new Error("pi_job_process_closed")); }
    job.pending.clear();
    if (job.cancelRequested) job.snapshot.state = "cancelled";
    else if (job.snapshot.error) job.snapshot.state = "failed";
    else if (code !== 0 || signal || job.buffer.trim() || !job.promptAccepted || !job.settled || !job.snapshot.final.trim()) {
      job.snapshot.state = "failed"; job.snapshot.error = "pi_job_process_exited_before_completion";
    } else job.snapshot.state = "completed";
    this.notify();
  }

  async wait(jobIds: string[], timeoutMs = 1000): Promise<JobSnapshot[]> {
    if (!Array.isArray(jobIds) || !jobIds.length || new Set(jobIds).size !== jobIds.length) fail("pi_job_invalid_wait_ids");
    const jobs = jobIds.map((id) => this.jobs.get(id) ?? fail("pi_job_unknown_id"));
    if (!Number.isFinite(timeoutMs) || timeoutMs < 0 || timeoutMs > 60000) fail("pi_job_invalid_wait_timeout");
    if (!jobs.every((job) => TERMINAL.has(job.snapshot.state)) && timeoutMs > 0) {
      await new Promise<void>((resolve) => {
        const done = () => { clearTimeout(timer); this.listeners.delete(check); resolve(); };
        const check = () => { if (jobs.every((job) => TERMINAL.has(job.snapshot.state))) done(); };
        const timer = setTimeout(done, timeoutMs);
        this.listeners.add(check);
        check();
      });
    }
    return jobs.map((job) => this.snapshot(job));
  }

  async cancel(jobIds: string[]): Promise<JobSnapshot[]> {
    if (!Array.isArray(jobIds) || !jobIds.length || new Set(jobIds).size !== jobIds.length) fail("pi_job_invalid_cancel_ids");
    const jobs = jobIds.map((id) => this.jobs.get(id) ?? fail("pi_job_unknown_id"));
    for (const job of jobs) {
      if (job.closed) continue;
      if (!TERMINAL.has(job.snapshot.state)) job.cancelRequested = true;
      // Abort is best effort; EOF requests orderly teardown and extension cleanup.
      if (!job.closeRequested) job.child.stdin.write(`${JSON.stringify({ id: randomUUID(), type: "abort" })}\n`);
      this.close(job);
    }
    if (!jobs.every((job) => job.closed)) await new Promise<void>((resolve) => {
      const done = () => { clearTimeout(timer); this.listeners.delete(check); resolve(); };
      const check = () => { if (jobs.every((job) => job.closed)) done(); };
      const timer = setTimeout(done, Math.min(60000, 2 * (this.options.shutdownTimeoutMs ?? 3000) + 100));
      this.listeners.add(check);
      check();
    });
    return jobs.map((job) => this.snapshot(job));
  }

  async dispose(): Promise<void> {
    this.disposed = true;
    const active = [...this.jobs.values()].filter((job) => !job.closed).map((job) => job.spec.job_id);
    if (active.length) await this.cancel(active);
  }
}
