/** Opt-in native Pi tests. Model replies are synthetic and served only on loopback. */
import { afterEach, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, mkdirSync, realpathSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
import { JobManager, type JobSpec, type PiThinkingLevel } from "../../../hosts/pi/jobs.ts";

const enabled = process.env.HELIXHARNESS_PI_E2E === "1";
const cli = process.env.HELIXHARNESS_PI_CLI;
const nativeTest = enabled ? test : test.skip;
const canonicalPath = process.platform === "win32" ? realpathSync.native : realpathSync;
const pluginRoot = canonicalPath(process.env.HELIXHARNESS_PI_PLUGIN_ROOT ?? path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../.."));
const roots: string[] = [];
const managers: JobManager[] = [];
const servers: ReturnType<typeof Bun.serve>[] = [];
afterEach(async () => {
  await Promise.all(managers.splice(0).map((manager) => manager.dispose()));
  for (const server of servers.splice(0)) server.stop(true);
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

// Runtime-tool jobs can perform multiple bounded Windows preflights. Poll the
// same native job; a running snapshot is not failure and must never cause respawn.
const runtimeJobBudget = process.platform === "win32" ? 240000 : 20000;
async function waitRuntimeJob(manager: JobManager, jobId: string) {
  const deadline = performance.now() + runtimeJobBudget;
  while (true) {
    const remaining = Math.max(0, deadline - performance.now());
    const [result] = await manager.wait([jobId], Math.min(20000, remaining));
    if (["completed", "failed", "cancelled"].includes(result.state) || remaining === 0) return result;
  }
}

type RequestRecord = { body: any; url: string };
function completion(content: string): Response {
  const chunk = { id: "synthetic-response", object: "chat.completion.chunk", created: 1, model: "helix-job-fixture",
    choices: [{ index: 0, delta: { role: "assistant", content }, finish_reason: "stop" }],
    usage: { prompt_tokens: 12, completion_tokens: 8, total_tokens: 20 } };
  return new Response(`data: ${JSON.stringify(chunk)}\n\ndata: [DONE]\n\n`, { headers: { "content-type": "text/event-stream" } });
}

function callTools(calls: Array<{ id: string; name: string; args: unknown }>): Response {
  const base = { id: "synthetic-tools", object: "chat.completion.chunk", created: 1, model: "helix-job-fixture" };
  const chunks = [
    { ...base, choices: [{ index: 0, delta: { role: "assistant", tool_calls: calls.map((call, index) => ({
      index, id: call.id, type: "function", function: { name: call.name, arguments: JSON.stringify(call.args) },
    })) }, finish_reason: null }] },
    { ...base, choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }], usage: { prompt_tokens: 12, completion_tokens: 8, total_tokens: 20 } },
  ];
  return new Response(chunks.map((chunk) => `data: ${JSON.stringify(chunk)}\n\n`).join("") + "data: [DONE]\n\n",
    { headers: { "content-type": "text/event-stream" } });
}

function currentScope(request: RequestRecord): any {
  const system = request.body.messages.filter((message: any) => ["system", "developer"].includes(message.role))
    .map((message: any) => message.content).join("\n");
  const match = system.match(/Current isolated job scope: (\{[^\n]+\})/);
  if (!match) throw new Error("Native extension did not attach its current isolated scope");
  return JSON.parse(match[1]);
}

function setup(reply: (request: RequestRecord) => Response | Promise<Response> = () => completion("HELIXHARNESS_JOB_STATUS: completed\nnative synthetic result"),
  options: { reasoning?: boolean; thinkingLevel?: PiThinkingLevel; defaultThinkingLevel?: PiThinkingLevel } = {}) {
  if (!cli || !path.isAbsolute(cli) || !existsSync(cli)) throw new Error("Set HELIXHARNESS_PI_CLI to the installed Pi CLI for native integration tests");
  const root = canonicalPath(mkdtempSync(path.join(os.tmpdir(), "helix-pi-native-jobs-")));
  roots.push(root);
  const repo = path.join(root, "repo");
  const agentDir = path.join(root, "profile");
  const temp = path.join(root, "tmp");
  for (const directory of [repo, agentDir, temp]) mkdirSync(directory);
  const settings = JSON.stringify({ defaultThinkingLevel: options.defaultThinkingLevel ?? "high" });
  writeFileSync(path.join(agentDir, "settings.json"), settings);
  writeFileSync(path.join(repo, "fixture.txt"), "synthetic-repository\n");
  const requests: RequestRecord[] = [];
  const stderr: string[] = [];
  const server = Bun.serve({ hostname: "127.0.0.1", port: 0, idleTimeout: 60,
    async fetch(request) {
      if (request.method !== "POST" || new URL(request.url).pathname !== "/v1/chat/completions") return new Response("not found", { status: 404 });
      const record = { body: await request.json(), url: request.url };
      requests.push(record);
      return reply(record);
    } });
  servers.push(server);
  writeFileSync(path.join(agentDir, "models.json"), JSON.stringify({ providers: { "helix-local-test": {
    api: "openai-completions", baseUrl: `http://127.0.0.1:${server.port}/v1`, apiKey: "synthetic-local-only",
    models: [{ id: "helix-job-fixture", name: "Synthetic local job fixture", reasoning: options.reasoning ?? false, input: ["text"],
      contextWindow: 200000, maxTokens: 4096, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } }],
  } } }));
  const windowsEnv = Object.fromEntries(["SystemRoot", "ComSpec", "PATHEXT", "ProgramFiles", "ProgramFiles(x86)"]
    .filter(key => process.platform === "win32" && process.env[key]).map(key => [key, process.env[key]]));
  const env = { ...windowsEnv, ...(process.platform === "win32" ? { USERPROFILE: agentDir, LOCALAPPDATA: agentDir, APPDATA: agentDir } : {}), PATH: process.env.PATH, TMPDIR: temp, TEMP: temp, TMP: temp, PI_CODING_AGENT_DIR: agentDir, PI_OFFLINE: "1", PYTHONDONTWRITEBYTECODE: "1",
    HELIXHARNESS_PI_HOME: agentDir, HELIXHARNESS_TELEMETRY_HOME: path.join(agentDir, "helix-telemetry"),
    HELIXHARNESS_TELEMETRY_DISABLE_SCHEDULER: "1", GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: os.devNull, GIT_TERMINAL_PROMPT: "0" };
  const manager = new JobManager({ windowsPython: Bun.which("python") ?? undefined, pluginRoot, cwd: repo, parentSessionId: "native-test-parent", cliPath: cli,
    executable: Bun.which("node") ?? process.execPath, provider: "helix-local-test", model: "helix-job-fixture", thinkingLevel: options.thinkingLevel ?? "off", env,
    spawnProcess(command, args, options) {
      const child = spawn(command, args, options);
      child.stderr.on("data", (data) => stderr.push(data.toString()));
      return child;
    },
    startupTimeoutMs: 15000, shutdownTimeoutMs: 1000 });
  managers.push(manager);
  const spec = (id: string, changes: Partial<JobSpec> = {}): JobSpec => ({ job_id: id, ownership_root: repo,
    prompt_source: "skills/code-review/SKILL.md", prompt: "Synthetic transport acceptance only. Return the fixture response.",
    read_scope: [repo, pluginRoot], write_scope: [], forbidden_scope: [], delegation_policy: "leaf", ...changes });
  return { root, repo, agentDir, env, manager, spec, requests, stderr, settings };
}

describe("native Pi RPC job bridge with a loopback scripted model", () => {
  nativeTest("the documented reviewer example can read its runtime without granting the whole plugin", async () => {
    const source = readFileSync(path.join(pluginRoot, "hosts/pi/subagent.md"), "utf8");
    const block = [...source.matchAll(/```json\s*\n([\s\S]*?)\n```/g)]
      .map((match) => JSON.parse(match[1])).find((value) => value.action === "spawn" && value.spec);
    expect(block).toBeTruthy();
    const runtime = path.join(pluginRoot, "hosts/pi/runtime.md");
    let round = 0;
    const f = setup(() => ++round === 1
      ? callTools([{ id: "read_runtime", name: "read", args: { path: runtime } }])
      : completion("documented reviewer runtime read completed"));
    const bundle = JSON.stringify({ fixture: "synthetic scope acceptance", fixed_point: "a".repeat(40),
      review_head: "b".repeat(40), review_scope_sha256: "c".repeat(64), validation_receipts: [] });
    const expand = (value: any): any => typeof value === "string"
      ? value.replaceAll("{repo_root}", f.repo).replaceAll("{plugin_root}", pluginRoot).replaceAll("{review_bundle}", bundle)
      : Array.isArray(value) ? value.map(expand)
      : value && typeof value === "object" ? Object.fromEntries(Object.entries(value).map(([key, child]) => [key, expand(child)])) : value;
    const request = expand(block) as { action: "spawn"; spec: JobSpec };
    expect(JSON.stringify(request)).not.toMatch(/\{(?:repo_root|plugin_root|review_bundle)\}/);
    request.spec.read_scope = request.spec.read_scope.map(item => path.normalize(item));
    expect(request.spec.read_scope).toContain(runtime);
    expect(request.spec.read_scope).toContain(path.join(pluginRoot, "skills/code-review/SKILL.md"));
    expect(request.spec.read_scope).not.toContain(pluginRoot);
    expect(request.spec.read_scope).not.toContain(path.join(pluginRoot, "hosts"));
    expect(request.spec.read_scope).not.toContain(path.join(pluginRoot, "hosts/pi"));
    expect(request.spec.write_scope).toEqual([]);
    await f.manager.spawn(request.spec);
    const [result] = await f.manager.wait([request.spec.job_id], 20000);
    expect(result.state).toBe("completed");
    expect(result.final).toBe("documented reviewer runtime read completed");
    expect(f.requests).toHaveLength(2);
    const receipt = f.requests[1].body.messages.find((message: any) => message.role === "tool" && message.tool_call_id === "read_runtime");
    expect(receipt).toBeTruthy();
    expect(receipt.content).toContain(readFileSync(runtime, "utf8").split(/\r?\n/)[0]);
    expect(receipt.content).not.toContain("pi_job_read_scope_violation");
    expect(currentScope(f.requests[0]).read_scope).toEqual([...request.spec.read_scope].sort());
  }, 30000);

  nativeTest("uses a native child identity, bound cwd and the real final event", async () => {
    const f = setup();
    const start = await f.manager.spawn(f.spec("native_review"));
    if (!start.native_session_id) throw new Error(JSON.stringify({ start, stderr: f.stderr }));
    expect(start.native_session_id).toBeTruthy();
    expect(start.native_session_id).not.toBe("native-test-parent");
    const [result] = await f.manager.wait(["native_review"], 20000);
    expect(result.state).toBe("completed");
    expect(result.final).toBe("HELIXHARNESS_JOB_STATUS: completed\nnative synthetic result");
    expect(result.cwd).toBe(f.repo);
    expect(f.requests.length).toBe(1);
    const context = JSON.stringify(f.requests[0].body.messages);
    expect(currentScope(f.requests[0]).ownership_root).toBe(f.repo);
    expect(context).toContain("native_review");
    const tools = f.requests[0].body.tools.map((tool: any) => tool.function.name);
    expect(tools).toContain("read");
    expect(tools).toContain("helix_skill");
    expect(tools).not.toContain("bash");
    expect(tools).not.toContain("write");
    expect(tools).not.toContain("helix_job");
  }, 30000);

  nativeTest("runs two distinct read-only reviewers concurrently", async () => {
    let arrivals = 0;
    let release!: () => void;
    const barrier = new Promise<void>((resolve) => { release = resolve; });
    const f = setup(async () => {
      arrivals++;
      if (arrivals === 2) release();
      await barrier;
      return completion("parallel review final");
    });
    const [a, b] = await Promise.all([f.manager.spawn(f.spec("standards")), f.manager.spawn(f.spec("spec"))]);
    expect(a.native_session_id).not.toBe(b.native_session_id);
    const results = await f.manager.wait(["standards", "spec"], 20000);
    expect(results.map((result) => result.state)).toEqual(["completed", "completed"]);
    expect(arrivals).toBe(2);
  }, 30000);

  nativeTest("explicit thinking overrides the personal default and never writes settings", async () => {
    const f = setup(undefined, { reasoning: true, thinkingLevel: "off", defaultThinkingLevel: "high" });
    await f.manager.spawn(f.spec("parent_off"));
    const [off] = await f.manager.wait(["parent_off"], 20000);
    expect(off.state).toBe("completed");
    expect(off.diagnostics.requested_thinking).toBe("off");
    expect(off.diagnostics.effective_thinking).toBe("off");
    f.manager.setExecutionSelection("helix-local-test", "helix-job-fixture", "high");
    const same = await f.manager.spawn(f.spec("parent_off"));
    expect(same.native_session_id).toBe(off.native_session_id);
    expect(same.diagnostics.effective_thinking).toBe("off");
    await f.manager.spawn(f.spec("parent_high"));
    const [high] = await f.manager.wait(["parent_high"], 20000);
    expect(high.state).toBe("completed");
    expect(high.diagnostics.requested_thinking).toBe("high");
    expect(high.diagnostics.effective_thinking).toBe("high");
    expect(f.requests).toHaveLength(2);
    expect(readFileSync(path.join(f.agentDir, "settings.json"), "utf8")).toBe(f.settings);
  }, 60000);

  nativeTest("records Pi's actual non-reasoning clamp rather than inventing a thinking failure", async () => {
    const f = setup(undefined, { reasoning: false, thinkingLevel: "high" });
    await f.manager.spawn(f.spec("clamped"));
    const [result] = await f.manager.wait(["clamped"], 20000);
    expect(result.state).toBe("completed");
    expect(result.diagnostics.requested_thinking).toBe("high");
    expect(result.diagnostics.effective_thinking).toBe("off");
    expect(result.error).toBeUndefined();
  }, 30000);

  nativeTest("cancel stops an active native request without reporting success", async () => {
    let arrived!: () => void;
    const arrival = new Promise<void>((resolve) => { arrived = resolve; });
    const f = setup(() => {
      arrived();
      return new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode(": waiting\n\n")); } }),
        { headers: { "content-type": "text/event-stream" } });
    });
    const started = await f.manager.spawn(f.spec("cancel_review"));
    expect(started.state).toBe("running");
    await arrival;
    const [result] = await f.manager.cancel(["cancel_review"]);
    expect(result.state).toBe("cancelled");
    expect(result.final).not.toContain("completed");
  }, 30000);

  nativeTest("a real Apply child delegates two leaf reviewers through the registered tool", async () => {
    let parentRound = 0;
    const childScopes: any[] = [];
    let f!: ReturnType<typeof setup>;
    f = setup((request) => {
      const scope = currentScope(request);
      if (scope.depth === 2) {
        childScopes.push(scope);
        const tools = request.body.tools.map((tool: any) => tool.function.name);
        expect(tools).not.toContain("helix_job");
        expect(tools).not.toContain("write");
        return completion(`review ${scope.job_id} complete`);
      }
      parentRound++;
      if (parentRound === 1) return callTools(["standards", "spec"].map((id) => ({ id: `spawn_${id}`, name: "helix_job",
        args: { action: "spawn", spec: f.spec(id) } })));
      if (parentRound === 2) return callTools([{ id: "wait_reviews", name: "helix_job",
        args: { action: "wait", ids: ["standards", "spec"], timeout_ms: 10000 } }]);
      return completion("native nested reviews finished");
    }, { reasoning: true, thinkingLevel: "off", defaultThinkingLevel: "high" });
    const start = await f.manager.spawn(f.spec("repo_apply", { prompt_source: "commands/apply.md", write_scope: [f.repo], delegation_policy: "may_delegate" }));
    const result = await waitRuntimeJob(f.manager, "repo_apply");
    if (result.state !== "completed") throw new Error(JSON.stringify({ result, stderr: f.stderr, requests: f.requests.map((r) => r.body.messages.at(-1)) }));
    expect(result.final).toBe("native nested reviews finished");
    expect(childScopes.map((scope) => scope.job_id).sort()).toEqual(["spec", "standards"]);
    expect(childScopes.every((scope) => scope.owner_session_id === start.native_session_id && scope.readonly && scope.delegation_policy === "leaf")).toBe(true);
    const messages = f.requests.filter((request) => currentScope(request).depth === 1).at(-1)!.body.messages;
    const waits = messages.filter((message: any) => message.role === "tool" && message.tool_call_id === "wait_reviews");
    const finals = JSON.parse(waits[0].content);
    expect(finals.map((job: any) => job.state)).toEqual(["completed", "completed"]);
    expect(finals[0].native_session_id).not.toBe(finals[1].native_session_id);
    expect(result.diagnostics.requested_thinking).toBe("off");
    expect(result.diagnostics.effective_thinking).toBe("off");
    expect(finals.every((job: any) => job.diagnostics.requested_thinking === "off" && job.diagnostics.effective_thinking === "off")).toBe(true);
    expect(readFileSync(path.join(f.agentDir, "settings.json"), "utf8")).toBe(f.settings);
  }, runtimeJobBudget + 10000);

  nativeTest("native tool guards permit the assigned file and reject out-of-scope reads and writes", async () => {
    let round = 0;
    let f!: ReturnType<typeof setup>;
    f = setup(() => {
      if (++round === 1) return callTools([
        { id: "write_allowed", name: "write", args: { path: path.join(f.repo, "allowed.txt"), content: "assigned result\n" } },
        { id: "write_denied", name: "write", args: { path: path.join(f.repo, "denied.txt"), content: "must not exist" } },
        { id: "read_denied", name: "read", args: { path: path.join(f.root, "outside.txt") } },
      ]);
      return completion("scope guard exercised");
    });
    writeFileSync(path.join(f.root, "outside.txt"), "synthetic out-of-scope data");
    await f.manager.spawn(f.spec("writer", { write_scope: [path.join(f.repo, "allowed.txt")] }));
    const [result] = await f.manager.wait(["writer"], 20000);
    expect(result.state).toBe("completed");
    expect(readFileSync(path.join(f.repo, "allowed.txt"), "utf8")).toBe("assigned result\n");
    expect(existsSync(path.join(f.repo, "denied.txt"))).toBe(false);
    const toolResults = f.requests.at(-1)!.body.messages.filter((message: any) => message.role === "tool");
    expect(toolResults.find((message: any) => message.tool_call_id === "write_denied").content).toContain("pi_job_write_scope_violation");
    expect(toolResults.find((message: any) => message.tool_call_id === "read_denied").content).toContain("pi_job_read_scope_violation");
    expect(JSON.stringify(toolResults)).not.toContain("synthetic out-of-scope data");
  }, 30000);

  nativeTest("a native AFK question becomes an unresolved blocker rather than approval", async () => {
    let round = 0;
    const f = setup(() => ++round === 1 ? callTools([{ id: "ask_parent", name: "helix_ask", args: { question: "Synthetic choice required", options: ["Yes", "No"] } }])
      : completion("input still required"));
    await f.manager.spawn(f.spec("needs_input", { write_scope: [f.repo] }));
    const [result] = await f.manager.wait(["needs_input"], 20000);
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_user_input_required");
    expect(result.questions.length).toBe(1);
    expect(JSON.stringify(f.requests.at(-1)!.body.messages)).toContain("input_required");
  }, 30000);

  nativeTest("native UT runtime publishes a worker result without overwriting its parent's queue", async () => {
    let round = 0;
    let f!: ReturnType<typeof setup>;
    let feature!: string;
    f = setup(() => {
      if (++round === 1) return callTools([
        { id: "worker_result", name: "helix_runtime", args: { script: "scripts/ut_artifacts.py", args: [
          "--repo-root", f.repo, "--feature", "demo", "write", "--name", "worker-1-result.md", "--source", path.join(feature, "worker-1-result.md.tmp"),
        ] } },
        { id: "shared_queue", name: "helix_runtime", args: { script: "scripts/ut_artifacts.py", args: [
          "--repo-root", f.repo, "--feature", "demo", "write", "--name", "unittest-queue.md", "--source", path.join(feature, "unittest-queue.md.tmp"),
        ] } },
      ]);
      return completion("UT runtime scope checked");
    });
    feature = path.join(f.repo, "docs/specs/active/demo");
    mkdirSync(feature, { recursive: true });
    writeFileSync(path.join(feature, "worker-1-result.md.tmp"), "状态: 成功\nsynthetic worker result\n");
    writeFileSync(path.join(feature, "unittest-queue.md"), "parent queue\n");
    writeFileSync(path.join(feature, "unittest-queue.md.tmp"), "must not publish\n");
    await f.manager.spawn(f.spec("ut_worker", { write_scope: [path.join(feature, "worker-1-result.md"), path.join(feature, "worker-1-result.md.tmp")],
      forbidden_scope: [path.join(feature, "unittest-queue.md")] }));
    const result = await waitRuntimeJob(f.manager, "ut_worker");
    if (result.state !== "completed") throw new Error(JSON.stringify({ budget_ms: runtimeJobBudget, result, stderr: f.stderr }));
    expect(readFileSync(path.join(feature, "worker-1-result.md"), "utf8")).toContain("状态: 成功");
    expect(existsSync(path.join(feature, "worker-1-result.md.tmp"))).toBe(false);
    expect(readFileSync(path.join(feature, "unittest-queue.md"), "utf8")).toBe("parent queue\n");
    const results = f.requests.at(-1)!.body.messages.filter((message: any) => message.role === "tool");
    expect(results.find((message: any) => message.tool_call_id === "shared_queue").content).toContain("pi_job_write_scope_violation");
    expect(results.find((message: any) => message.tool_call_id === "worker_result").content).toContain("atomic");
  }, runtimeJobBudget + 10000);

  nativeTest("cancelling an Apply process also closes its live native reviewer requests", async () => {
    let arrivals = 0;
    let cancelled = 0;
    let bothStarted!: () => void;
    const started = new Promise<void>((resolve) => { bothStarted = resolve; });
    let parentRound = 0;
    let f!: ReturnType<typeof setup>;
    f = setup((request) => {
      if (currentScope(request).depth === 2) {
        arrivals++;
        if (arrivals === 2) bothStarted();
        return new Response(new ReadableStream({
          start(controller) { controller.enqueue(new TextEncoder().encode(": waiting\n\n")); },
          cancel() { cancelled++; },
        }), { headers: { "content-type": "text/event-stream" } });
      }
      if (++parentRound === 1) return callTools(["standards", "spec"].map((id) => ({ id: `spawn_${id}`, name: "helix_job",
        args: { action: "spawn", spec: f.spec(id) } })));
      return callTools([{ id: `wait_${parentRound}`, name: "helix_job", args: { action: "wait", ids: ["standards", "spec"], timeout_ms: 10000 } }]);
    });
    const launch = await f.manager.spawn(f.spec("repo_apply", { prompt_source: "commands/apply.md", write_scope: [f.repo], delegation_policy: "may_delegate" }));
    expect(launch.state).toBe("running");
    await started;
    const [result] = await f.manager.cancel(["repo_apply"]);
    expect(result.state).toBe("cancelled");
    for (let attempt = 0; attempt < 50 && cancelled < 2; attempt++) await Bun.sleep(20);
    expect(cancelled).toBe(2);
  }, 30000);
});
