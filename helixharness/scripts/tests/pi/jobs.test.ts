import { afterEach, describe, expect, test } from "bun:test";
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, symlinkSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { JobManager, JOB_SCOPE_ENV, assertScopePath, canonicalJobPath, isThinkingLevel, readJobScope, type JobManagerOptions, type JobSpec, type PiThinkingLevel } from "../../../hosts/pi/jobs.ts";

// A real process implementing only the public RPC record shapes, never a model client.
const RPC_FIXTURE = String.raw`
const { randomUUID } = require('node:crypto');
const mode = process.env.FIXTURE_MODE || 'success';
const scope = JSON.parse(process.env.HELIXHARNESS_PI_JOB_SCOPE);
const thinkingAt = process.argv.indexOf('--thinking');
const thinkingLevel = process.env.FIXTURE_EFFECTIVE_THINKING || (thinkingAt < 0 ? 'high' : process.argv[thinkingAt + 1]);
let input = '';
const send = (record) => process.stdout.write(JSON.stringify(record) + '\n');
const answer = (stopReason='stop', final='HELIXHARNESS_JOB_STATUS: completed\nHello\u2028world') => {
  const message = { role:'assistant', content:[{type:'text',text:final}], stopReason };
  send({type:'message_end',message});
  send({type:'agent_end',messages:[message],willRetry:false});
  send({type:'agent_settled',aborted:stopReason==='aborted'});
};
const dispatch = (record) => {
  if (record.type === 'get_state') {
    if (mode === 'startup_stall') return;
    send({type:'response',id:record.id,command:mode==='wrong_response'?'other':'get_state',success:true,
      data:{sessionId:mode==='parent_identity'?scope.owner_session_id:(process.env.FIXTURE_SESSION_ID||randomUUID()),thinkingLevel}});
  } else if (record.type === 'prompt') {
    if (mode === 'prompt_reject') { send({type:'response',id:record.id,command:'prompt',success:false,error:'fixture'}); return; }
    if (mode === 'settled_before_response') {
      answer();
      setTimeout(() => send({type:'response',id:record.id,command:'prompt',success:true,data:{disposition:'started'}}), 10);
      return;
    }
    send({type:'response',id:record.id,command:'prompt',success:true,data:{disposition:mode==='handled'?'handled':'started'}});
    if (mode === 'handled' || mode === 'running' || mode === 'ignore_shutdown') return;
    if (mode === 'unexpected_exit') { process.exit(3); return; }
    if (mode === 'invalid_json') { process.stdout.write('NOT JSON\n'); return; }
    if (mode === 'invalid_record') { process.stdout.write('null\n'); return; }
    if (mode === 'oversize') { send({type:'message_end',message:{role:'assistant',content:[{type:'text',text:'x'.repeat(3*1024*1024)}],stopReason:'stop'}}); return; }
    if (mode === 'questions') { send({type:'extension_ui_request',id:'question',method:'confirm',title:'Approve?',message:'Fixture decision'}); return; }
    if (mode === 'end_before_settled') {
      send({type:'agent_end',messages:[{role:'assistant',content:[{type:'text',text:'retrying'}],stopReason:'error'}],willRetry:true});
      setTimeout(() => answer('stop','retry completed'),150); return;
    }
    if (mode === 'retry_stream' || mode === 'stream_failure') {
      const message = {role:'assistant',content:[],stopReason:'error',errorMessage:'Anthropic stream ended before message_stop https://synthetic.invalid/?key=secret-fixture-body'};
      send({type:'message_end',message});
      send({type:'agent_end',messages:[message],willRetry:mode==='retry_stream'});
      if(mode==='stream_failure') { send({type:'agent_settled',aborted:false}); return; }
      send({type:'auto_retry_start',attempt:1,maxAttempts:3,errorMessage:message.errorMessage});
      send({type:'auto_retry_start',attempt:1,maxAttempts:3,errorMessage:message.errorMessage});
      setTimeout(() => answer('stop','recovered final'),150); return;
    }
    if (mode === 'provider_error' || mode === 'unknown_error' || mode === 'fallback_error') {
      const message = {role:'assistant',content:[],stopReason:'error',errorMessage:mode==='unknown_error'?undefined:'SYNTHETIC PRIVATE RESPONSE secret-fixture-body'};
      if(mode!=='fallback_error') send({type:'message_end',message});
      send({type:'agent_end',messages:[message],willRetry:false});
      send({type:'agent_settled',aborted:false}); return;
    }
    if (mode === 'unknown_stop') { answer('untrusted-stop-secret-fixture-body','not a valid final'); return; }
    if (mode === 'nonzero_after_settle') process.exitCode = 2;
    if (mode === 'partial_record') { answer(); process.stdout.write('{'); return; }
    if (mode === 'echo') { answer('stop',JSON.stringify({cwd:process.cwd(),scope,prompt:record.message})); return; }
    if (mode === 'empty') answer('stop','');
    else if (mode === 'error') answer('error','provider failed');
    else if (mode === 'length') answer('length','truncated');
    else if (mode === 'aborted') answer('aborted','cancelled');
    else answer();
  } else if (record.type === 'abort') {
    if (mode !== 'ignore_shutdown') send({type:'agent_settled',aborted:true});
  } else if (record.type === 'extension_ui_response') {
    answer('stop',record.cancelled?'decision unavailable':'approved');
  }
};
process.stdin.setEncoding('utf8');
process.stdin.on('data',chunk => {
  input += chunk;
  let at;
  while ((at=input.indexOf('\n')) !== -1) {
    const line=input.slice(0,at);input=input.slice(at+1);
    if(line)dispatch(JSON.parse(line));
  }
});
if(mode==='ignore_shutdown') { process.on('SIGTERM',()=>{});setInterval(()=>{},1000); }
process.stdin.on('end',() => { if(mode!=='ignore_shutdown') process.exit(process.exitCode || 0); });
`;

const windowsPython = process.platform === "win32" ? Bun.which("python") ?? undefined : undefined;
const fixtures: string[] = [];
const managers: JobManager[] = [];
afterEach(async () => {
  await Promise.all(managers.splice(0).map((manager) => manager.dispose()));
  for (const root of fixtures.splice(0)) rmSync(root, { recursive: true, force: true });
});

function fixture(mode = "success", overrides: Partial<JobManagerOptions> = {}) {
  const root = mkdtempSync(path.join(os.tmpdir(), "helix-pi-job-test-"));
  fixtures.push(root);
  const plugin = path.join(root, "plugin");
  const repo = path.join(root, "repo");
  const other = path.join(root, "other");
  const temp = path.join(root, "temp");
  for (const directory of [path.join(plugin, "hosts/pi"), path.join(plugin, "commands"), repo, other, temp]) mkdirSync(directory, { recursive: true });
  writeFileSync(path.join(plugin, "hosts/pi/extension.ts"), "export default () => {};\n");
  writeFileSync(path.join(plugin, "commands/apply.md"), "canonical Apply fixture");
  writeFileSync(path.join(plugin, "commands/init.md"), "canonical Init fixture");
  const cli = path.join(root, "rpc-fixture.cjs");
  writeFileSync(cli, RPC_FIXTURE);
  const launches: Array<{ executable: string; args: string[]; options: any }> = [];
  const manager = new JobManager({ windowsPython, pluginRoot: plugin, parentSessionId: "parent-native-session", cwd: repo,
    cliPath: cli, executable: process.execPath, env: { ...process.env, FIXTURE_MODE: mode },
    startupTimeoutMs: 2000, shutdownTimeoutMs: 100,
    spawnProcess: (executable, args, options) => { launches.push({ executable, args, options }); return spawn(executable, args, options) as any; },
    ...overrides });
  managers.push(manager);
  const spec = (id = "review_a", changes: Partial<JobSpec> = {}): JobSpec => ({ job_id: id, ownership_root: repo,
    prompt_source: "commands/init.md", prompt: "Read only and return the required final.", read_scope: [repo, plugin],
    write_scope: [], forbidden_scope: [], delegation_policy: "leaf", ...changes });
  return { root, plugin, repo, other, temp, cli, manager, launches, spec };
}

describe("Pi RPC job lifecycle", () => {
  test("waits for genuine native session, settled final and clean process exit", async () => {
    const f = fixture();
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("completed");
    expect(result.native_session_id).toBeTruthy();
    expect(result.native_session_id).not.toBe("parent-native-session");
    expect(result.final).toContain("Hello\u2028world");
    expect(result.cwd).toBe(canonicalJobPath(f.repo));
    expect(result.error).toBeUndefined();
  });

  test("two reviewers have independent native sessions", async () => {
    const f = fixture("running");
    const [a, b] = await Promise.all([f.manager.spawn(f.spec("review_a")), f.manager.spawn(f.spec("review_b"))]);
    expect(a.native_session_id).not.toBe(b.native_session_id);
    expect(f.launches).toHaveLength(2);
    expect((await f.manager.cancel(["review_a", "review_b"])).every((result) => result.state === "cancelled")).toBe(true);
  });

  test("a low-level agent_end does not complete a retrying run", async () => {
    const f = fixture("end_before_settled");
    await f.manager.spawn(f.spec());
    expect((await f.manager.wait(["review_a"], 15))[0].state).toBe("running");
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("completed");
    expect(result.final).toBe("retry completed");
  });

  test("diagnostics preserve a recovered stream failure without double-counting agent_end", async () => {
    const f = fixture("retry_stream", { thinkingLevel: "off" });
    const initial = await f.manager.spawn(f.spec());
    expect(initial.diagnostics.requested_thinking).toBe("off");
    expect(initial.diagnostics.effective_thinking).toBe("off");
    expect((await f.manager.wait(["review_a"], 15))[0].state).toBe("running");
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("completed");
    expect(result.error).toBeUndefined();
    expect(result.diagnostics).toEqual({ requested_thinking: "off", effective_thinking: "off",
      final_stop_reason: "stop", final_bytes: Buffer.byteLength("recovered final"), last_error_class: "stream_terminated_early",
      stream_error_count: 1, native_retry_count: 2, settled: true, settled_aborted: false, exit_code: 0, exit_signal: null });
    expect(JSON.stringify(result)).not.toContain("secret-fixture-body");
    expect(JSON.stringify(result)).not.toContain("synthetic.invalid");
    result.diagnostics.stream_error_count = 99;
    expect(f.manager.list()[0].diagnostics.stream_error_count).toBe(1);
  });

  test.each([
    ["stream_failure", "stream_terminated_early", 1],
    ["provider_error", "provider_error", 0],
    ["fallback_error", "provider_error", 0],
    ["unknown_error", "unknown", 0],
  ])("failed %s has a safe error class and no raw service detail", async (mode, errorClass, count) => {
    const f = fixture(String(mode));
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_final_invalid");
    expect(result.diagnostics.final_stop_reason).toBe("error");
    expect(result.diagnostics.last_error_class).toBe(errorClass);
    expect(result.diagnostics.stream_error_count).toBe(count);
    expect(result.diagnostics.native_retry_count).toBe(0);
    expect(JSON.stringify(result)).not.toContain("secret-fixture-body");
    expect(JSON.stringify(result)).not.toContain("synthetic.invalid");
  });

  test("unknown stop reasons are not echoed in diagnostics or accepted as success", async () => {
    const f = fixture("unknown_stop");
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("failed");
    expect(result.diagnostics.final_stop_reason).toBe("unknown");
    expect(JSON.stringify(result)).not.toContain("secret-fixture-body");
  });

  test("bounded wait neither cancels nor respawns a silent child", async () => {
    const f = fixture("running");
    await f.manager.spawn(f.spec());
    expect((await f.manager.wait(["review_a"], 5))[0].state).toBe("running");
    expect((await f.manager.wait(["review_a"], 5))[0].state).toBe("running");
    expect(f.launches).toHaveLength(1);
  });

  test("accepts a settled event that precedes the prompt acknowledgement", async () => {
    const f = fixture("settled_before_response");
    await f.manager.spawn(f.spec());
    expect((await f.manager.wait(["review_a"], 2000))[0].state).toBe("completed");
  });

  test.each(["prompt_reject", "handled", "unexpected_exit", "invalid_json", "invalid_record", "empty", "error", "length", "nonzero_after_settle", "partial_record", "wrong_response"])("rejects false completion: %s", async (mode) => {
    const f = fixture(mode);
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("failed");
    expect(result.error).toBeTruthy();
  });

  test("an aborted run is cancelled rather than completed", async () => {
    const f = fixture("aborted");
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("cancelled");
    expect(result.diagnostics.final_stop_reason).toBe("aborted");
    expect(result.diagnostics.settled_aborted).toBe(true);
  });

  test("rejects output beyond the protocol record bound", async () => {
    const f = fixture("oversize");
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_output_limit");
  });

  test("startup timeout is a transport failure and not a model run timeout", async () => {
    const f = fixture("startup_stall", { startupTimeoutMs: 100 });
    const result = await f.manager.spawn(f.spec());
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_rpc_timeout");
  });

  test("refuses parent identity reused by a child", async () => {
    const f = fixture("parent_identity");
    const result = await f.manager.spawn(f.spec());
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_native_session_conflict");
  });

  test("refuses the same native identity for concurrent child processes", async () => {
    const f = fixture("running", { env: { ...process.env, FIXTURE_MODE: "running", FIXTURE_SESSION_ID: "duplicate-child" } });
    await f.manager.spawn(f.spec("a"));
    const result = await f.manager.spawn(f.spec("b"));
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_native_session_conflict");
  });

  test("afk questions cannot silently grant approval", async () => {
    const f = fixture("questions");
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(result.state).toBe("failed");
    expect(result.error).toBe("pi_job_user_input_required");
    expect(result.questions).toEqual([{ method: "confirm", title: "Approve?", message: "Fixture decision", options: undefined }]);
    expect(result.final).toBe("decision unavailable");
  });

  test("explicit cancellation cleans a child that ignores graceful shutdown", async () => {
    const f = fixture("ignore_shutdown");
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.cancel(["review_a"]);
    expect(result.state).toBe("cancelled");
  });

  test("same immutable job is idempotent and returns its current state", async () => {
    const f = fixture();
    await f.manager.spawn(f.spec());
    await f.manager.wait(["review_a"], 2000);
    expect((await f.manager.spawn(f.spec())).state).toBe("completed");
    const reordered = Object.fromEntries(Object.entries(f.spec()).reverse()) as unknown as JobSpec;
    expect((await f.manager.spawn(reordered)).state).toBe("completed");
    expect(f.launches).toHaveLength(1);
    await expect(f.manager.spawn(f.spec("review_a", { prompt: "different inputs" }))).rejects.toThrow("pi_job_id_conflict");
  });

  test("unknown handles and invalid waits fail closed", async () => {
    const f = fixture();
    await expect(f.manager.wait(["other-session-job"])).rejects.toThrow("pi_job_unknown_id");
    await expect(f.manager.cancel(["other-session-job"])).rejects.toThrow("pi_job_unknown_id");
    await expect(f.manager.wait([])).rejects.toThrow("pi_job_invalid_wait_ids");
    await f.manager.spawn(f.spec());
    await expect(f.manager.wait(["review_a"], 60001)).rejects.toThrow("pi_job_invalid_wait_timeout");
  });
});

describe("job isolation and admission", () => {
  test("launches only the bound extension and strips implicitly loaded resources", async () => {
    const f = fixture("echo", { provider: "fixture-provider", model: "fixture-model" });
    await f.manager.spawn(f.spec());
    const launch = f.launches[0];
    for (const flag of ["--no-session", "--no-extensions", "--no-skills", "--no-context-files", "--no-prompt-templates", "--no-mcp"]) expect(launch.args).toContain(flag);
    expect(launch.args[launch.args.indexOf("-e") + 1]).toBe(path.join(canonicalJobPath(f.plugin), "hosts/pi/extension.ts"));
    expect(launch.args[launch.args.indexOf("--tools") + 1].split(",")).toEqual(["read", "grep", "find", "ls", "helix_readonly_shell", "helix_skill"]);
    expect(launch.args[launch.args.indexOf("--provider") + 1]).toBe("fixture-provider");
    expect(launch.options.cwd).toBe(canonicalJobPath(f.repo));
    const scope = readJobScope(launch.options.env)!;
    expect(scope.readonly).toBe(true);
    expect(scope.depth).toBe(1);
    expect(scope.interaction_mode).toBe("afk");
    const [result] = await f.manager.wait(["review_a"], 2000);
    const echo = JSON.parse(result.final);
    expect(echo.cwd).toBe(canonicalJobPath(f.repo));
    expect(echo.prompt).toContain("canonical Init fixture");
    expect(echo.prompt).toContain("This is a leaf job");
    expect(echo.prompt).toContain("RepoJob.arguments");
  });

  test("model changes affect new jobs while preserving handles, capacity and ownership locks", async () => {
    const f = fixture("running", { provider: "first-provider", model: "first-model", concurrency: 2 });
    await f.manager.spawn(f.spec("first", { write_scope: [path.join(f.repo, "owned")] }));
    f.manager.setModel("second-provider", "second-model");
    expect((await f.manager.spawn(f.spec("first", { write_scope: [path.join(f.repo, "owned")] }))).state).toBe("running");
    expect(f.launches.length).toBe(1);
    await expect(f.manager.spawn(f.spec("overlap", { write_scope: [path.join(f.repo, "owned")] }))).rejects.toThrow("pi_job_write_scope_overlap");
    await f.manager.spawn(f.spec("second"));
    expect(f.launches[0].args[f.launches[0].args.indexOf("--model") + 1]).toBe("first-model");
    expect(f.launches[1].args[f.launches[1].args.indexOf("--model") + 1]).toBe("second-model");
    expect(f.launches[1].args[f.launches[1].args.indexOf("--provider") + 1]).toBe("second-provider");
    await expect(f.manager.spawn(f.spec("third"))).rejects.toThrow("pi_job_capacity");
    expect((await f.manager.cancel(["first", "second"])).every((job) => job.state === "cancelled")).toBe(true);
  });

  test.each(["off", "minimal", "low", "medium", "high", "xhigh", "max"] as PiThinkingLevel[])("passes explicit parent thinking %s to each new child", async (thinking) => {
    const f = fixture("success", { thinkingLevel: thinking });
    await f.manager.spawn(f.spec());
    const [result] = await f.manager.wait(["review_a"], 2000);
    expect(f.launches[0].args[f.launches[0].args.indexOf("--thinking") + 1]).toBe(thinking);
    expect(result.diagnostics.requested_thinking).toBe(thinking);
    expect(result.diagnostics.effective_thinking).toBe(thinking);
    expect(result.state).toBe("completed");
  });

  test("changing parent execution settings affects only new jobs and keeps old diagnostics isolated", async () => {
    const f = fixture("running", { provider: "one", model: "one", thinkingLevel: "high", concurrency: 2 });
    const firstSpec = f.spec("first", { write_scope: [path.join(f.repo, "owned")] });
    await f.manager.spawn(firstSpec);
    f.manager.setExecutionSelection("two", "two", "off");
    const existing = await f.manager.spawn(firstSpec);
    const second = await f.manager.spawn(f.spec("second"));
    expect(f.launches).toHaveLength(2);
    expect(existing.diagnostics.requested_thinking).toBe("high");
    expect(existing.diagnostics.effective_thinking).toBe("high");
    expect(second.diagnostics.requested_thinking).toBe("off");
    expect(second.diagnostics.effective_thinking).toBe("off");
    expect(f.launches[0].args[f.launches[0].args.indexOf("--model") + 1]).toBe("one");
    expect(f.launches[1].args[f.launches[1].args.indexOf("--model") + 1]).toBe("two");
    await expect(f.manager.spawn(f.spec("third"))).rejects.toThrow("pi_job_capacity");
    await f.manager.cancel(["first", "second"]);
    f.manager.setModel("three", "three");
    const third = await f.manager.spawn(f.spec("third"));
    expect(third.diagnostics.requested_thinking).toBe("off");
  });

  test("records native clamping and unknown effective values without changing completion", async () => {
    for (const effective of ["off", "not-a-public-level"]) {
      const f = fixture("success", { thinkingLevel: "high", env: { ...process.env, FIXTURE_EFFECTIVE_THINKING: effective } });
      await f.manager.spawn(f.spec());
      const [result] = await f.manager.wait(["review_a"], 2000);
      expect(result.state).toBe("completed");
      expect(result.diagnostics.requested_thinking).toBe("high");
      expect(result.diagnostics.effective_thinking).toBe(effective === "off" ? "off" : "unknown");
    }
  });

  test("validates thinking without retaining invalid selections or exposing model-controlled text", async () => {
    const f = fixture("success", { thinkingLevel: "off" });
    for (const bad of [undefined, "", "OFF", "invented", null, 1]) {
      expect(isThinkingLevel(bad)).toBe(false);
      expect(() => f.manager.setExecutionSelection("bad-provider", "bad-model", bad as PiThinkingLevel)).toThrow("pi_job_thinking_unavailable");
    }
    await f.manager.spawn(f.spec());
    expect(f.launches[0].args).not.toContain("bad-model");
    expect(f.launches[0].args[f.launches[0].args.indexOf("--thinking") + 1]).toBe("off");
    expect(() => fixture("success", { thinkingLevel: "invalid" as PiThinkingLevel })).toThrow("pi_job_thinking_unavailable");
  });

  test("writes require explicit scope and cannot overlap a live writer", async () => {
    const f = fixture("running");
    const destination = path.join(f.repo, "generated");
    await f.manager.spawn(f.spec("writer", { write_scope: [destination] }));
    const tools = f.launches[0].args[f.launches[0].args.indexOf("--tools") + 1];
    expect(tools).toContain("write");
    expect(tools).not.toContain("helix_job");
    await expect(f.manager.spawn(f.spec("writer_b", { write_scope: [path.join(destination, "child.txt")] }))).rejects.toThrow("pi_job_write_scope_overlap");
    await expect(f.manager.spawn(f.spec("writer_c", { write_scope: [f.other] }))).rejects.toThrow("pi_job_write_scope_outside_roots");
  });

  test("capacity is an admission error, not fallback or retry", async () => {
    const f = fixture("running", { concurrency: 2 });
    await Promise.all([f.manager.spawn(f.spec("a")), f.manager.spawn(f.spec("b"))]);
    await expect(f.manager.spawn(f.spec("c"))).rejects.toThrow("pi_job_capacity");
    expect(f.launches).toHaveLength(2);
  });

  test("explicit project temporary roots admit assigned workers but no sibling or system root", async () => {
    const f = fixture("running");
    const scoped = new JobManager({ windowsPython, pluginRoot: f.plugin, cwd: f.repo, parentSessionId: "temp-parent", cliPath: f.cli,
      executable: process.execPath, temporaryRoot: f.temp, env: { ...process.env, FIXTURE_MODE: "running" }, shutdownTimeoutMs: 100 });
    managers.push(scoped);
    await scoped.spawn(f.spec("worker_1", { read_scope: [f.repo, f.plugin, path.join(f.temp, "worker-1")], write_scope: [path.join(f.temp, "worker-1")] }));
    await expect(scoped.spawn(f.spec("outside", { write_scope: [f.root] }))).rejects.toThrow("pi_job_write_scope_outside_roots");
    await expect(scoped.spawn(f.spec("outside_read", { read_scope: [f.plugin, os.tmpdir()] }))).rejects.toThrow("pi_job_read_scope_outside_roots");
    await expect(f.manager.spawn(f.spec("unprepared_worker", { write_scope: [f.temp] }))).rejects.toThrow("pi_job_write_scope_outside_roots");
    expect((await scoped.cancel(["worker_1"]))[0].state).toBe("cancelled");
  });

  test("uncompleted dependencies are not satisfied by dispatch", async () => {
    const f = fixture("running");
    await f.manager.spawn(f.spec("a"));
    await expect(f.manager.spawn(f.spec("b", { depends_on: ["a"] }))).rejects.toThrow("pi_job_dependency_not_completed");
  });

  test("rejects an external ownership root and plugin path traversal", async () => {
    const f = fixture();
    await expect(f.manager.spawn(f.spec("a", { ownership_root: f.other }))).rejects.toThrow("pi_job_ownership_outside_roots");
    writeFileSync(path.join(f.other, "prompt.md"), "outside");
    await expect(f.manager.spawn(f.spec("a", { prompt_source: path.join(f.other, "prompt.md") }))).rejects.toThrow("pi_job_prompt_source_invalid");
    await expect(f.manager.spawn(f.spec("a", { read_scope: [f.repo] }))).rejects.toThrow("pi_job_prompt_source_not_readable");
  });

  test("may_delegate is limited to the canonical Apply contract", async () => {
    const f = fixture("running");
    await expect(f.manager.spawn(f.spec("bad", { delegation_policy: "may_delegate" }))).rejects.toThrow("pi_job_delegation_contract_invalid");
    await f.manager.spawn(f.spec("apply", { delegation_policy: "may_delegate", prompt_source: "commands/apply.md", write_scope: [f.repo] }));
    expect(f.launches[0].args[f.launches[0].args.indexOf("--tools") + 1]).toContain("helix_job");
  });

  test("leaf jobs cannot delegate; nested reviewers cannot broaden scope", async () => {
    const f = fixture("running");
    await f.manager.spawn(f.spec("apply", { delegation_policy: "may_delegate", prompt_source: "commands/apply.md", read_scope: [f.plugin, path.join(f.repo, "allowed")], write_scope: [f.repo] }));
    const scope = readJobScope(f.launches[0].options.env)!;
    const nested = new JobManager({ windowsPython, pluginRoot: f.plugin, cwd: f.repo, parentSessionId: "native-child", parentScope: scope, cliPath: f.cli, executable: process.execPath,
      env: { ...process.env, FIXTURE_MODE: "success" }, shutdownTimeoutMs: 100 });
    managers.push(nested);
    await expect(nested.spawn(f.spec("review", { read_scope: [f.plugin, f.repo] }))).rejects.toThrow("pi_job_read_scope_outside_roots");
    await expect(nested.spawn(f.spec("nested_apply", { delegation_policy: "may_delegate", prompt_source: "commands/apply.md", read_scope: scope.read_scope }))).rejects.toThrow("pi_job_depth_exceeded");
    await expect(nested.spawn(f.spec("nested_writer", { write_scope: [f.repo], read_scope: scope.read_scope }))).rejects.toThrow("pi_job_nested_reviewer_must_be_readonly");
    await nested.spawn(f.spec("review", { read_scope: scope.read_scope }));
    expect((await nested.wait(["review"], 2000))[0].state).toBe("completed");
    const leafScope = { ...scope, delegation_policy: "leaf" as const };
    const leaf = new JobManager({ windowsPython, pluginRoot: f.plugin, cwd: f.repo, parentSessionId: "native-leaf", parentScope: leafScope, cliPath: f.cli });
    managers.push(leaf);
    await expect(leaf.spawn(f.spec("blocked"))).rejects.toThrow("pi_job_delegation_not_allowed");
  });

  test("nested Workspace reviewers inherit explicitly allowed contract files and dependencies", async () => {
    const f = fixture("running");
    const contract = path.join(f.other, "workspace-spec.md");
    writeFileSync(contract, "synthetic contract");
    await f.manager.spawn(f.spec("apply", { prompt_source: "commands/apply.md", delegation_policy: "may_delegate", write_scope: [f.repo] }));
    const scope = { ...readJobScope(f.launches[0].options.env)!, read_scope: [canonicalJobPath(f.repo), canonicalJobPath(f.plugin), canonicalJobPath(contract)] };
    const nested = new JobManager({ windowsPython, pluginRoot: f.plugin, cwd: f.repo, parentSessionId: "native-child", parentScope: scope,
      cliPath: f.cli, executable: process.execPath, env: { ...process.env, FIXTURE_MODE: "success" }, shutdownTimeoutMs: 100 });
    managers.push(nested);
    await nested.spawn(f.spec("review", { read_scope: scope.read_scope }));
    expect((await nested.wait(["review"], 2000))[0].state).toBe("completed");
    await expect(nested.spawn(f.spec("wider", { read_scope: [f.repo, f.plugin, f.other] }))).rejects.toThrow("pi_job_read_scope_outside_roots");
  });

  test("scope guards resolve symlinks and preserve forbidden paths", async () => {
    const f = fixture("running");
    await f.manager.spawn(f.spec("writer", { write_scope: [f.repo], forbidden_scope: [path.join(f.repo, "shared")] }));
    const scope = readJobScope(f.launches[0].options.env)!;
    expect(assertScopePath(scope, "future.txt", "write")).toBe(path.join(canonicalJobPath(f.repo), "future.txt"));
    expect(() => assertScopePath(scope, "shared/index.md", "write")).toThrow("pi_job_write_scope_violation");
    symlinkSync(f.other, path.join(f.repo, "escape"), process.platform === "win32" ? "junction" : "dir");
    expect(() => assertScopePath(scope, "escape/new.txt", "write")).toThrow("pi_job_write_scope_violation");
    expect(() => assertScopePath(scope, "escape/new.txt", "read")).toThrow("pi_job_read_scope_violation");
    mkdirSync(path.join(f.other, "absent"));
    symlinkSync(path.join(f.other, "absent"), path.join(f.repo, "dangling"), process.platform === "win32" ? "junction" : "dir");
    rmSync(path.join(f.other, "absent"), { recursive: true });
    expect(() => assertScopePath(scope, "dangling", "write")).toThrow();
    expect(() => readJobScope({ [JOB_SCOPE_ENV]: "bad JSON" })).toThrow("pi_job_scope_invalid");
    expect(() => readJobScope({ [JOB_SCOPE_ENV]: JSON.stringify({ ...scope, readonly: true }) })).toThrow("pi_job_scope_invalid");
  });

  test("new managers never recognize another session's job handles", async () => {
    const first = fixture("running");
    await first.manager.spawn(first.spec("job"));
    const second = fixture("running");
    await expect(second.manager.wait(["job"])).rejects.toThrow("pi_job_unknown_id");
    await first.manager.dispose();
    await expect(first.manager.spawn(first.spec("new"))).rejects.toThrow("pi_job_manager_disposed");
  });
});
