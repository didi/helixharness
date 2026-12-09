/** Native Windows Job Object acceptance. All PIDs and files belong to this test. */
import { describe, expect, test } from "bun:test";
import { spawn, type ChildProcess } from "node:child_process";
import { once } from "node:events";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const nativeTest = process.platform === "win32" ? test : test.skip;
const helper = fileURLToPath(new URL("../../../hosts/pi/windows_rpc_job.py", import.meta.url));

function alive(pid: number): boolean {
  try { process.kill(pid, 0); return true; }
  catch (error) { if ((error as NodeJS.ErrnoException).code === "ESRCH") return false; throw error; }
}

async function waitUntil(check: () => boolean): Promise<void> {
  const until = Date.now() + 8000;
  while (!check() && Date.now() < until) await Bun.sleep(25);
  expect(check()).toBe(true);
}

describe("owned Windows RPC process trees", () => {
  for (const mode of ["leader-exit", "forced-cancel", "owner-exit"] as const) {
    nativeTest(mode + " reaps a grandchild even with separate stdio", async () => {
      const root = mkdtempSync(path.join(os.tmpdir(), "Pi Job 中文 "));
      const python = Bun.which("python")!;
      const node = Bun.which("node")!;
      const mark = path.join(root, "ready.json");
      const script = path.join(root, "worker.cjs");
      writeFileSync(script, `
        const {spawn} = require("node:child_process");
        const fs = require("node:fs");
        const [mode, mark] = process.argv.slice(2);
        const child = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], {stdio:"ignore"});
        child.unref();
        fs.writeFileSync(mark + ".tmp", JSON.stringify([process.pid, child.pid]));
        fs.renameSync(mark + ".tmp", mark);
        if (mode === "leader-exit") process.exit(7);
        setInterval(() => {}, 1000);
      `);
      const args = ["-IB", helper, "supervise", String(process.pid), node, script, mode, mark];
      let launched: ChildProcess | undefined;
      let pids: number[] = [];
      try {
        if (mode === "owner-exit") {
          const ownerScript = `const {spawn} = require("node:child_process");
            const [py, ...args] = process.argv.slice(1);
            args[3] = String(process.pid);
            spawn(py, args, {stdio:"ignore"});
            setInterval(() => {}, 1000);`;
          launched = spawn(node, ["-e", ownerScript, python, ...args], { stdio: "ignore" });
        } else {
          launched = spawn(python, args, { stdio: "pipe" });
        }
        const closed = once(launched, "close");
        await waitUntil(() => existsSync(mark));
        pids = JSON.parse(readFileSync(mark, "utf8"));
        if (mode !== "leader-exit") {
          expect(pids.every(alive)).toBe(true);
          expect(launched.kill()).toBe(true);
        }
        const [code] = await closed;
        if (mode === "leader-exit") expect(code).toBe(7);
        await waitUntil(() => pids.every(pid => !alive(pid)));
      } finally {
        if (launched && launched.exitCode === null && !launched.killed) launched.kill();
        for (const pid of pids) if (alive(pid)) process.kill(pid);
        rmSync(root, { recursive: true, force: true });
      }
    }, 20000);
  }

  nativeTest("failed worker creation returns failure and writes no RPC success", async () => {
    const missing = path.join(os.tmpdir(), "missing-" + crypto.randomUUID() + ".exe");
    const supervisor = spawn(Bun.which("python")!, ["-IB", helper, "supervise", String(process.pid), missing]);
    let stdout = "";
    supervisor.stdout.on("data", chunk => { stdout += chunk; });
    supervisor.stderr.resume();
    const [code] = await once(supervisor, "close");
    expect(code).not.toBe(0);
    expect(stdout).toBe("");
  });
});
