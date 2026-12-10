import { afterEach, describe, expect, spyOn, test } from "bun:test";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { bashPath, bindContext, body, COMMANDS, existingPath, loadHost, pluginFile, preflight, renderCommand, renderSkill, runRuntime, runStatus, shellQuote, statusText, workspaceCompletionCheck, workspaceRoots } from "../../../hosts/pi/core.ts";
import { guardUtWrite, projectChecks, readonlyGit } from "../../../hosts/pi/guards.ts";
import helix from "../../../hosts/pi/extension.ts";
import { JobManager } from "../../../hosts/pi/jobs.ts";

const plugin = (process.platform === "win32" ? realpathSync.native : realpathSync)(path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../.."));
const temporary: string[] = [];
const SESSION = "60000000-0000-4000-8000-000000000001";
function fixture() {
  const repo = (process.platform === "win32" ? realpathSync.native : realpathSync)(mkdtempSync(path.join(os.tmpdir(), "pi-core-synthetic-")));
  temporary.push(repo);
  const ctx: any = { cwd: repo, sessionManager: { getSessionId: () => SESSION }, isIdle: () => true, hasUI: true,
    ui: { select: async () => undefined, input: async () => undefined } };
  return { repo, ctx, bound: { pluginRoot: plugin, repoRoot: repo, sessionId: SESSION } };
}
function extension() {
  const commands = new Map<string, any>(), handlers = new Map<string, any>(), tools = new Map<string, any>(), messages: any[] = [];
  const pi: any = { registerCommand: (name: string, value: any) => commands.set(name, value),
    registerTool: (value: any) => tools.set(value.name, value), on: (name: string, value: any) => handlers.set(name, value),
    getCommands: () => [...commands.keys()].map(name => ({name, source: "extension"})),
    sendMessage: (message: any, options: any) => messages.push({message, options}),
    sendUserMessage: (message: any, options: any) => messages.push({message, options}) };
  helix(pi);
  return { pi, commands, handlers, tools, messages };
}
afterEach(() => { for (const dir of temporary.splice(0)) rmSync(dir, {recursive:true, force:true}); });

describe("Pi canonical source and binding", () => {
  test("loads one installation and preserves nine command contracts", () => {
    const {bound} = fixture();
    expect(loadHost(plugin).host_id).toBe("pi");
    expect(COMMANDS).toHaveLength(9);
    for (const command of COMMANDS) {
      const rendered = renderCommand(bound, command, `sample --literal '{repo_root}' $ARGUMENTS`);
      expect(rendered).toContain(`sample --literal '{repo_root}' $ARGUMENTS`);
      expect(rendered).toContain(`commands/${command}.md` === "commands/status.md" ? "只读" : "HelixHarness 公共命令唯一契约");
      expect(rendered).toContain(`"native_session_id": "${SESSION}"`);
      expect(rendered).not.toStartWith("---");
    }
  });
  test("rejects traversal and symlink escape", () => {
    const {repo} = fixture();
    expect(() => pluginFile(plugin, "../AGENTS.md")).toThrow("outside_installation");
    const outside=path.join(repo,"outside"), inside=path.join(repo,"inside");
    mkdirSync(outside);
    mkdirSync(inside);
    writeFileSync(path.join(outside,"file.md"),"synthetic");
    symlinkSync(outside,path.join(inside,"link"),"junction");
    expect(() => pluginFile(inside,"link/file.md")).toThrow("outside_installation");
  });
  test("native cwd and session are re-bound for every invocation", () => {
    const a=fixture(),b=fixture();
    expect(bindContext(plugin,a.ctx).repoRoot).toBe(a.repo);
    b.ctx.sessionManager.getSessionId=()=>"60000000-0000-4000-8000-000000000002";
    expect(bindContext(plugin,b.ctx).sessionId).not.toBe(SESSION);
    a.ctx.sessionManager.getSessionId=()=>"";
    expect(()=>bindContext(plugin,a.ctx)).toThrow("session_context_unavailable");
  });
  test.if(process.platform === "win32")("native Windows binding follows NTFS spelling and directory junctions", () => {
    const a = fixture();
    const project = path.join(a.repo, "Mixed Case 中文");
    const alias = path.join(a.repo, "junction");
    mkdirSync(project);
    symlinkSync(project, alias, "junction");
    expect(bindContext(plugin, {...a.ctx, cwd: alias}).repoRoot).toBe(existingPath(project));
    const lower = path.join(a.repo, "mixed case 中文");
    if (existsSync(lower)) expect(bindContext(plugin, {...a.ctx, cwd: lower}).repoRoot).toBe(existingPath(project));
  });
  test("methods use canonical text and omit Claude frontmatter", () => {
    const {bound}=fixture();
    expect(renderSkill(bound,"code-review")).toContain(pluginFile(plugin, "skills/code-review/SKILL.md"));
    expect(()=>renderSkill(bound,"../../secret")).toThrow("method_unknown");
    expect(body("---\nhooks:\n  Stop: foo\n---\nCanonical\n")).toBe("Canonical\n");
    expect(shellQuote("a'b")).toBe("'a'\\''b'");
  });
  test("runtime rejects other repositories and hosts before spawning", async () => {
    const a=fixture(),b=fixture();
    await expect(runRuntime(a.bound,"scripts/project_status.py",["--repo-root",b.repo])).rejects.toThrow("repo_mismatch");
    await expect(runRuntime(a.bound,"scripts/project_status.py",["--platform=codex"])).rejects.toThrow("host_mismatch");
    for (const args of [["--repo",b.repo],[`--repo=${b.repo}`],["--plat","codex"],["--plat=codex"],["--r",b.repo]]) {
      await expect(runRuntime(a.bound,"scripts/init_guidance.py",args)).rejects.toThrow("abbreviated_binding_option");
    }
    await expect(runRuntime(a.bound,"scripts/../credentials.py",[])).rejects.toThrow("arguments_invalid");
  });
  test("registered child checks are read-only and mutations stay bound", async () => {
    const a=fixture(),b=fixture(),c=fixture();
    writeFileSync(path.join(a.repo,"helixharness.workspace.yaml"),`repos:\n  child:\n    path: ${b.repo}\n`);
    expect(await workspaceRoots(a.bound)).toEqual([a.repo,b.repo]);
    const args=["--repo-root",b.repo,"archive-preflight","--feature","synthetic"];
    expect(workspaceCompletionCheck("scripts/workflow.py",args)).toBe(true);
    // Missing child evidence is returned by the shared validator, not bypassed.
    expect((await runRuntime(a.bound,"scripts/workflow.py",args)).code).toBe(2);
    await expect(runRuntime(a.bound,"scripts/workflow.py",["--repo-root",c.repo,...args.slice(2)])).rejects.toThrow("repo_mismatch");
    await expect(runRuntime(a.bound,"scripts/workflow.py",["--repo-root",b.repo,"bind-apply","--feature","synthetic"])).rejects.toThrow("repo_mismatch");
    expect(workspaceCompletionCheck("scripts/workflow.py",[...args,"--review-choice"])).toBe(false);
  });
  test("child revision permits only its registered workspace repo key", async () => {
    const a=fixture(),b=fixture();
    writeFileSync(path.join(a.repo,"helixharness.workspace.yaml"),`repos:\n  child:\n    path: ${b.repo}\n`);
    const args=["--workspace-root",a.repo,"workspace-begin-revision","--repo","child","--help"];
    expect((await runRuntime(b.bound,"scripts/workspace.py",args)).code).toBe(0);
    await expect(runRuntime(b.bound,"scripts/workspace.py",args.map(v=>v==="child"?"foreign":v))).rejects.toThrow("workspace_mismatch");
    await expect(runRuntime(b.bound,"scripts/telemetryctl.py",["repair","--repo",a.repo])).rejects.toThrow("repo_mismatch");
  });
});

describe("Pi native commands and tool hooks", () => {
  test("registers exact colon names with no hyphen aliases", () => {
    const e=extension();
    expect([...e.commands.keys()].sort()).toEqual(COMMANDS.map(c=>`helix:${c}`).sort());
  });
  test("context injection uses the current turn and keeps other sections", () => {
    const e=extension(),a=fixture(),b=fixture();
    const event={systemPromptOptions:{sections:{custom:"preserve"}}};
    e.handlers.get("before_agent_start")(event,a.ctx);
    expect((event.systemPromptOptions.sections as any).helixharness).toContain(JSON.stringify(a.repo));
    e.handlers.get("before_agent_start")(event,b.ctx);
    expect((event.systemPromptOptions.sections as any).helixharness).toContain(JSON.stringify(b.repo));
    expect((event.systemPromptOptions.sections as any).helixharness).not.toContain(JSON.stringify(a.repo));
    expect(event.systemPromptOptions.sections.custom).toBe("preserve");
  });
  test("duplicate installation is rejected instead of selecting a cache", () => {
    const e=extension(),a=fixture();
    e.commands.set("helix:status:1",{});
    expect(()=>e.handlers.get("before_agent_start")({systemPromptOptions:{sections:{}}},a.ctx)).toThrow("installation_conflict");
  });
  test("busy commands do not queue a stale binding", async () => {
    const e=extension(),a=fixture(); a.ctx.isIdle=()=>false;
    await expect(e.commands.get("helix:apply").handler("sample",a.ctx)).rejects.toThrow("command_busy");
    expect(e.messages).toHaveLength(0);
  });
  test("cancelled questions stay blocked, chosen answer is explicit", async () => {
    const e=extension(),a=fixture(),ask=e.tools.get("helix_ask");
    expect((await ask.execute("q",{question:"Continue?",options:["yes","no"]},undefined,undefined,a.ctx)).details.status).toBe("input_required");
    a.ctx.ui.select=async()=>"no";
    expect((await ask.execute("q",{question:"Continue?",options:["yes","no"]},undefined,undefined,a.ctx)).details).toEqual({status:"answered",answer:"no"});
  });
  test("D2C gate is explicitly unsupported", async () => {
    const e=extension(),a=fixture();
    expect((await e.tools.get("helix_skill").execute("s",{name:"d-d2c"},undefined,undefined,a.ctx)).details.status).toBe("unsupported");
  });
  test("registered spawn captures the current parent thinking and uses the API fallback only when absent", async () => {
    const e=extension(),a=fixture();
    a.ctx.model={provider:"synthetic-provider",id:"synthetic-model"};
    a.ctx.thinkingLevel="off";
    let reads=0;
    e.pi.getThinkingLevel=()=>{ reads++; return "high"; };
    const tool=e.tools.get("helix_job");
    const prepared=await tool.execute("prepare",{action:"prepare"},undefined,undefined,a.ctx);
    temporary.push(prepared.details.temporary_base);
    const selection=spyOn(JobManager.prototype,"setExecutionSelection");
    // The transport suite covers actual RPC children; here exercise the registered extension boundary.
    const spawn=spyOn(JobManager.prototype,"spawn").mockResolvedValue({state:"running"} as any);
    try {
      await tool.execute("a",{action:"spawn",spec:{job_id:"a"}},undefined,undefined,a.ctx);
      a.ctx.thinkingLevel="low";
      await tool.execute("b",{action:"spawn",spec:{job_id:"b"}},undefined,undefined,a.ctx);
      delete a.ctx.thinkingLevel;
      await tool.execute("c",{action:"spawn",spec:{job_id:"c"}},undefined,undefined,a.ctx);
      expect(selection.mock.calls).toEqual([
        ["synthetic-provider","synthetic-model","off"],
        ["synthetic-provider","synthetic-model","low"],
        ["synthetic-provider","synthetic-model","high"],
      ]);
      expect(reads).toBe(1);
      expect(spawn).toHaveBeenCalledTimes(3);
    } finally {
      selection.mockRestore(); spawn.mockRestore();
      await e.handlers.get("session_shutdown")();
    }
  });
  test("missing or invalid parent thinking prevents registered spawn but still permits preparation", async () => {
    const e=extension(),a=fixture();
    a.ctx.model={provider:"synthetic-provider",id:"synthetic-model"};
    const tool=e.tools.get("helix_job");
    const prepared=await tool.execute("prepare",{action:"prepare"},undefined,undefined,a.ctx);
    expect(prepared.details.status).toBe("ready");
    temporary.push(prepared.details.temporary_base);
    const selection=spyOn(JobManager.prototype,"setExecutionSelection");
    const spawn=spyOn(JobManager.prototype,"spawn").mockResolvedValue({state:"running"} as any);
    try {
      for (const value of [undefined,"unsupported",42]) {
        a.ctx.thinkingLevel=value;
        await expect(tool.execute("bad",{action:"spawn",spec:{job_id:"bad"}},undefined,undefined,a.ctx))
          .rejects.toThrow("pi_job_thinking_unavailable");
      }
      delete a.ctx.thinkingLevel;
      e.pi.getThinkingLevel=()=>"unsupported";
      await expect(tool.execute("fallback",{action:"spawn",spec:{job_id:"bad"}},undefined,undefined,a.ctx))
        .rejects.toThrow("pi_job_thinking_unavailable");
      expect(selection).not.toHaveBeenCalled();
      expect(spawn).not.toHaveBeenCalled();
    } finally {
      selection.mockRestore(); spawn.mockRestore();
      await e.handlers.get("session_shutdown")();
    }
  });
  test("shell receives per-call identity without mutating process env", async () => {
    const e=extension(),a=fixture(),previous=process.env.HELIXHARNESS_SESSION_ID;
    const event={toolName:"bash",input:{command:"printf synthetic"}};
    await e.handlers.get("tool_call")(event,a.ctx);
    expect(event.input.command).toContain(`HELIXHARNESS_SESSION_ID='${SESSION}'`);
    expect(event.input.command).toContain(`HELIXHARNESS_SESSION_CWD=${shellQuote(bashPath(a.repo))}`);
    expect(event.input.command).toEndWith("printf synthetic");
    expect(process.env.HELIXHARNESS_SESSION_ID).toBe(previous);
    const optionalPowerShell = {toolName:"powershell",input:{command:"Get-Location"}};
    await e.handlers.get("tool_call")(optionalPowerShell, a.ctx);
    expect(optionalPowerShell.input.command).toBe("Get-Location");
  });
  test("Pi's native Bash passes the bound cwd and prepared worker temp to Python", async () => {
    const e = extension(), a = fixture();
    const repo = path.join(a.repo, "Bob's 合成 项目");
    mkdirSync(repo);
    a.ctx.cwd = repo;
    const prepared = await e.tools.get("helix_job").execute("prepare", {action:"prepare"}, undefined, undefined, a.ctx);
    temporary.push(prepared.details.temporary_base);
    try {
      const {python} = await preflight({...a.bound, repoRoot:repo});
      const probe = 'import os,tempfile,json; from pathlib import Path; print(json.dumps([os.environ["HELIXHARNESS_SESSION_ID"],str(Path(os.environ["HELIXHARNESS_SESSION_CWD"]).resolve()),str(Path(tempfile.gettempdir()).resolve())]))';
      const command = [bashPath(python.executable), ...python.arguments, "-c", probe].map(shellQuote).join(" ");
      const event = {toolName:"bash", input:{ command }};
      await e.handlers.get("tool_call")(event,a.ctx);
      const {createLocalBashOperations} = await import("@earendil-works/pi-coding-agent");
      const env: NodeJS.ProcessEnv = {};
      for (const key of ["PATH", "SystemRoot", "ComSpec", "PATHEXT", "TEMP", "TMP", "LANG", "LC_ALL"]) {
        if (process.env[key]) env[key] = process.env[key];
      }
      const output: Buffer[] = [];
      const result = await createLocalBashOperations().exec(event.input.command, repo, {env, timeout:10, onData:part => output.push(part)});
      expect(result.exitCode).toBe(0);
      expect(JSON.parse(Buffer.concat(output).toString("utf8"))).toEqual([SESSION, existingPath(repo), existingPath(prepared.details.temporary_base)]);
    } finally { await e.handlers.get("session_shutdown")(); }
  }, 30000);
  test("native UT direct writes are blocked and staging stays allowed", async () => {
    const e=extension(),a=fixture();
    const blocked=await e.handlers.get("tool_call")({toolName:"write",input:{path:"docs/specs/active/example/unittest-queue.md"}},a.ctx);
    expect(blocked.block).toBe(true); expect(blocked.reason).toContain("ut_atomic_write_required");
    expect(blocked.reason).toContain("helix_runtime");
    expect(await e.handlers.get("tool_call")({toolName:"write",input:{path:"docs/specs/active/example/.unittest-queue.stage.md"}},a.ctx)).toBeUndefined();
  });
  test("normal settling never writes stage completion", async () => {
    const e=extension(); await e.handlers.get("agent_settled")({aborted:false});
    expect(e.messages).toHaveLength(0);
  });
});

describe("Pi status and guard edge cases", () => {
  test("Windows check requires a valid receipt and preserves py.exe launcher arguments", async () => {
    const a = fixture();
    const root = path.join(a.repo, "合成 Bob's plugin");
    const scripts = path.join(root, "scripts");
    mkdirSync(scripts, {recursive: true});
    const receipt = path.join(scripts, "receipt.json");
    const code = path.join(scripts, "code.txt");
    writeFileSync(path.join(scripts, "runtime_preflight.ps1"), [
      'param([string]$Action)',
      '[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)',
      'if ($Action -ne "check") { exit 99 }',
      'if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "delay")) { Start-Sleep -Seconds 5 }',
      'Get-Content -LiteralPath (Join-Path $PSScriptRoot "receipt.json") -Encoding UTF8 -Raw',
      'exit [int](Get-Content -LiteralPath (Join-Path $PSScriptRoot "code.txt"))',
    ].join("\n"));
    const original = Object.getOwnPropertyDescriptor(process, "platform")!;
    const systemRoot = process.env.SystemRoot;
    if (process.platform !== "win32") {
      // The real PowerShell script is covered on Windows CI. Elsewhere exercise
      // its full launcher argv and response protocol, leaving Python uninvoked.
      const system = path.join(a.repo, "synthetic system");
      const powershell = path.join(system, "System32", "WindowsPowerShell", "v1.0");
      mkdirSync(powershell, {recursive: true});
      writeFileSync(path.join(powershell, "powershell.exe"), [
        '#!/bin/sh', 'set -eu',
        '[ "$#" -eq 7 ] && [ "$1" = -NoProfile ] && [ "$2" = -NonInteractive ] && [ "$3" = -ExecutionPolicy ] && [ "$4" = Bypass ] && [ "$5" = -File ] && [ "$7" = check ] || exit 99',
        'cd "$(dirname "$6")"', '[ ! -f delay ] || exec sleep 5', 'cat receipt.json', 'exit "$(cat code.txt)"',
      ].join("\n"), {mode: 0o700});
      process.env.SystemRoot = system;
      Object.defineProperty(process, "platform", {value: "win32", configurable: true});
    }
    try {
      const check = () => preflight({...a.bound, pluginRoot: root});
      const python = {status: "ready", executable: path.join(a.repo, "Python 安装", "py.exe"), arguments: ["-3", "-X", "utf8"]};
      const ready = {ok: true, python, git: {status: "ready"}};
      writeFileSync(receipt, JSON.stringify(ready));
      writeFileSync(code, "0");
      expect((await check()).python).toEqual(python);
      expect(bashPath("C:\\Bob's 仓库\\项目")).toBe("C:/Bob's 仓库/项目");
      expect(bashPath("\\\\server\\share\\project")).toBe("//server/share/project");
      for (const invalid of [{...ready, ok: false}, {...ready, git: {status: "missing"}},
        {...ready, python: {...python, status: "unsupported_version"}}, {...ready, python: {...python, executable: ""}},
        {...ready, python: {...python, arguments: "-3"}}]) {
        writeFileSync(receipt, JSON.stringify(invalid));
        await expect(check()).rejects.toThrow("pi_runtime_preflight_failed");
      }
      writeFileSync(receipt, "invalid json");
      await expect(check()).rejects.toThrow("pi_runtime_preflight_invalid_response");
      writeFileSync(receipt, JSON.stringify(ready));
      writeFileSync(code, "3");
      await expect(check()).rejects.toThrow("pi_runtime_preflight_failed");
      // Exercise a real bounded launcher failure, not a swallowed retry or stale receipt.
      writeFileSync(path.join(scripts, "delay"), "synthetic delay");
      try {
        await preflight({...a.bound, pluginRoot: root}, 50);
        throw new Error("expected preflight timeout");
      } catch (error) {
        const message = (error as Error).message;
        expect(message).toStartWith("pi_process_failed: ");
        const diagnostic = JSON.parse(message.slice("pi_process_failed: ".length));
        expect(diagnostic.operation).toBe("windows_preflight");
        expect(diagnostic.timeout_ms).toBe(50);
        expect(diagnostic.elapsed_ms).toBeGreaterThanOrEqual(40);
        expect(diagnostic.killed).toBe(true);
        expect(diagnostic).toHaveProperty("code");
        expect(diagnostic).toHaveProperty("signal");
        expect(message).not.toContain(root);
        expect(message).not.toContain("receipt.json");
      }
    } finally {
      if (original.value !== "win32") {
        Object.defineProperty(process, "platform", original);
        if (systemRoot === undefined) delete process.env.SystemRoot;
        else process.env.SystemRoot = systemRoot;
      }
    }
  }, 30000);
  test("native post-edit checks run both linters and preserve failed edit warnings", async () => {
    const a = fixture();
    const folder = path.join(a.repo, "docs/harness/linters");
    mkdirSync(folder, {recursive: true});
    for (const name of ["invariant-check", "spec-sync-check"]) {
      writeFileSync(path.join(folder, name + ".py"), `from pathlib import Path\nPath("${name}.ran").touch()\n`);
    }
    expect(await projectChecks(a.bound)).toBeUndefined();
    for (const name of ["invariant-check", "spec-sync-check"]) {
      expect(readFileSync(path.join(a.repo, name + ".ran"), "utf8")).toBe("");
    }
    writeFileSync(path.join(folder, "spec-sync-check.py"), 'raise SystemExit(3)\n');
    expect(await projectChecks(a.bound)).toContain("WARN:project_check_failed");
  }, 20000);
  test("empty status is read-only and does not invent a next command", async () => {
    const a=fixture(),output=await runStatus(plugin,a.ctx,"");
    expect(output.details.result.empty).toBe(true); expect(output.details.preflight).toBe(true);
    expect(output.content).not.toContain("/helix:");
    expect(output.content.split("\n")).toHaveLength(3);
  });
  test("bad status flags fail without a model or shell evaluation", async () => {
    const a=fixture();
    await expect(runStatus(plugin,a.ctx,"--unknown")).rejects.toThrow("status_failed");
    await expect(runStatus(plugin,a.ctx,"--completed --completed")).rejects.toThrow("status_failed");
  });
  test("completed fallback and workspace child advice are displayed", () => {
    const text=statusText({empty:false,query:{feature:"sample",completed:false},features:[{feature:"sample",location:"completed",status:"completed",execution_scope:"workspace",repositories:[{repo:"child",status:"planning",next_command:"/helix:propose sample"}]}]},"/synthetic");
    expect(text).toContain("completed；sample"); expect(text).toContain("/helix:propose sample");
  });
  test("UT state detection follows a symlinked target", () => {
    const a=fixture(),folder=path.join(a.repo,"docs/specs/active/example");mkdirSync(folder,{recursive:true});
    symlinkSync(folder,path.join(a.repo,"link"),"junction");
    expect(()=>guardUtWrite(a.repo,"link/unittest-session.md")).toThrow("ut_atomic_write_required");
  });
  test("read-only shell rejects arbitrary commands and revisions", async () => {
    const a=fixture();
    await expect(readonlyGit(a.repo,"bash")).rejects.toThrow("operation_invalid");
    await expect(readonlyGit(a.repo,"diff","HEAD; touch evil")).rejects.toThrow("revision_invalid");
  });
});
