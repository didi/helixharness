"""Opt-in real Pi CLI/RPC/TUI tests using isolated synthetic resources only.

Run with HELIXHARNESS_PI_E2E=1 and HELIXHARNESS_PI_CLI pointing at the Pi JS entry or POSIX executable.
The optional HTTP fixture is a scripted localhost provider, NOT a real-model
workflow acceptance. No existing profiles, credentials or conversations are read.
"""

from __future__ import annotations

import hashlib
import gzip
import http.server
import json
import os
from pathlib import Path
import queue
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest


PLUGIN = Path(__file__).resolve().parents[2]
COMMANDS = {f"helix:{name}" for name in (
    "init", "propose", "apply", "archive", "ut", "bug-fix", "update", "status", "config",
)}
ISOLATION_FLAGS = [
    "--no-session", "--offline", "--no-context-files", "--no-skills",
    "--no-mcp", "--no-prompt-templates", "--no-themes", "--no-approve",
]
ANSI = re.compile(r"\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]")


# A Windows command may spend 60s in preflight and 20s in its Python CLI.
# The harness must allow both bounded operations plus startup/IPC overhead.
COMMAND_TIMEOUT = 105 if os.name == "nt" else 30


def isolated_environment(profile: Path) -> dict[str, str]:
    # Deliberately do not inherit model credentials or profile overrides.
    allowed = {"PATH", "LANG", "LC_ALL", "SHELL"}
    if os.name == "nt":
        allowed.update({"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES", "PROGRAMFILES(X86)"})
    environment = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    temp = profile / "temp"
    for directory in (temp, profile / "roaming", profile / "local", profile / "powershell-cache"):
        directory.mkdir(parents=True, exist_ok=True)
    environment.update({
        "HOME": str(profile), "USERPROFILE": str(profile),
        "APPDATA": str(profile / "roaming"), "LOCALAPPDATA": str(profile / "local"),
        "PSModuleAnalysisCachePath": str((profile / "powershell-cache" / "ModuleAnalysisCache").resolve()),
        "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp), "PYTHONUTF8": "1",
        "PI_CODING_AGENT_DIR": str(profile), "PI_OFFLINE": "1",
        "HELIXHARNESS_PI_HOME": str(profile),
        "HELIXHARNESS_TELEMETRY_HOME": str(profile / "helix-telemetry"),
        "HELIXHARNESS_FEEDBACK_HOME": str(profile / "helix-feedback"),
        "HELIXHARNESS_TELEMETRY_DISABLE_SCHEDULER": "1",
        "PYTHONDONTWRITEBYTECODE": "1", "TERM": "xterm-256color",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    })
    return environment


def snapshot(directory: Path) -> dict[str, str]:
    return {str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in directory.rglob("*") if path.is_file()}


def seed_feature(repo: Path, name: str = "status-demo", state: str = "active") -> None:
    path = repo / "docs/specs" / state / name / "spec.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nfeature: {name}\nstatus: planning\nexecution_scope: single\n---\n"
                    "# Synthetic native status fixture\n", encoding="utf-8")


class RpcSession:
    def __init__(self, command, repo, environment):
        self.process = subprocess.Popen(command, cwd=repo, env=environment,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE)
        self.events = []
        self.errors = bytearray()
        self.incoming = queue.Queue()
        self.sequence = 0
        self.wait_started = time.monotonic()
        self.wait_operation = "startup"
        self.closed = False
        self.readers = [threading.Thread(target=self._stdout, daemon=True),
                        threading.Thread(target=self._stderr, daemon=True)]
        for reader in self.readers:
            reader.start()

    def _stdout(self):
        # Binary readline splits only LF, preserving JSON Unicode separators.
        for line in self.process.stdout:
            try:
                self.incoming.put(json.loads(line))
            except (UnicodeError, ValueError):
                self.incoming.put({"invalid_stdout": line.decode("utf-8", errors="replace")})
        self.incoming.put({"process_eof": True})

    def _stderr(self):
        while chunk := self.process.stderr.read(4096):
            self.errors.extend(chunk)
            if len(self.errors) > 32000:
                del self.errors[:-32000]

    def timeout_diagnostic(self):
        return (f"operation={self.wait_operation}; elapsed={time.monotonic() - self.wait_started:.2f}s; "
                f"pid={self.process.pid}; exit_code={self.process.poll()}; "
                f"recent_events={[event.get('type', 'unknown') for event in self.events[-12:]]}; "
                f"stderr={self.errors[-8000:].decode(errors='replace')}")

    def _next(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"Pi RPC timed out; {self.timeout_diagnostic()}")
        try:
            event = self.incoming.get(timeout=remaining)
        except queue.Empty:
            raise AssertionError(f"Pi RPC timed out; {self.timeout_diagnostic()}") from None
        if "invalid_stdout" in event or event.get("process_eof"):
            raise AssertionError(f"Invalid Pi RPC stream: {event}; stderr={self.errors.decode(errors='replace')}")
        self.events.append(event)
        return event

    def request(self, kind, timeout=None, **fields):
        timeout = (COMMAND_TIMEOUT if kind == "prompt" else 30) if timeout is None else timeout
        self.wait_started = time.monotonic()
        self.wait_operation = kind
        self.sequence += 1
        request_id = f"synthetic-{self.sequence}"
        self.wait_operation = f"{kind}/{request_id}"
        self.process.stdin.write((json.dumps({"id": request_id, "type": kind, **fields}) + "\n").encode())
        self.process.stdin.flush()
        deadline = time.monotonic() + timeout
        while True:
            event = self._next(deadline)
            if event.get("type") == "response" and event.get("id") == request_id:
                if not event.get("success"):
                    raise AssertionError(f"Pi RPC rejected {kind}: {event}")
                return event.get("data", {})

    def wait_settled(self, start, timeout=COMMAND_TIMEOUT):
        self.wait_started = time.monotonic()
        self.wait_operation = "agent_settled"
        deadline = time.monotonic() + timeout
        while True:
            for event in self.events[start:]:
                if event.get("type") == "agent_settled":
                    if event.get("aborted"):
                        raise AssertionError("Synthetic provider run was aborted")
                    return
            self._next(deadline)

    def messages(self):
        return self.request("get_messages")["messages"]

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        for reader in self.readers:
            reader.join(timeout=2)
        self.process.stdout.close()
        self.process.stderr.close()


class SyntheticProvider:
    """Deterministic localhost responses, with only explicitly queued test tools."""

    def __init__(self):
        self.requests = []
        self.tools = queue.Queue()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0 or size > 2 * 1024 * 1024:
                    self.send_error(400)
                    return
                body = json.loads(self.rfile.read(size))
                owner.requests.append(body)
                identity = f"synthetic-completion-{len(owner.requests)}"
                base = {"id": identity, "object": "chat.completion.chunk", "created": 1,
                        "model": "helix-native-fixture"}
                records = [
                    {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "SYNTHETIC_ACK"}, "finish_reason": None}]},
                    {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11}},
                ]
                try:
                    tool = owner.tools.get_nowait()
                except queue.Empty:
                    tool = None
                if tool:
                    records[0]["choices"][0]["delta"] = {"role": "assistant", "tool_calls": [{
                        "index": 0, "id": identity, "type": "function",
                        "function": {"name": tool["name"], "arguments": json.dumps(tool["arguments"])},
                    }]}
                    records[1]["choices"][0]["finish_reason"] = "tool_calls"
                if body.get("stream"):
                    encoded = ("".join(f"data: {json.dumps(record)}\n\n" for record in records)
                               + "data: [DONE]\n\n").encode()
                    content_type = "text/event-stream"
                else:
                    message = {"role": "assistant", "content": "SYNTHETIC_ACK"}
                    if tool:
                        message = {"role": "assistant", "content": None,
                                   "tool_calls": records[0]["choices"][0]["delta"]["tool_calls"]}
                    encoded = json.dumps({"id": identity, "object": "chat.completion", "created": 1,
                                          "model": "helix-native-fixture", "choices": [{"index": 0,
                                          "message": message,
                                          "finish_reason": "tool_calls" if tool else "stop"}], "usage": records[-1]["usage"]}).encode()
                    content_type = "application/json"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                self.wfile.flush()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tool(self, name, arguments):
        self.tools.put({"name": name, "arguments": arguments})

    def configure(self, profile):
        (profile / "models.json").write_text(json.dumps({"providers": {"helix-synthetic": {
            "baseUrl": f"http://127.0.0.1:{self.server.server_port}/v1", "api": "openai-completions",
            "apiKey": "synthetic-test-only", "models": [{"id": "helix-native-fixture",
            "name": "Synthetic ACK fixture (not a real model)", "contextWindow": 200000, "maxTokens": 128,
            "reasoning": False, "input": ["text"],
            "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}}],
        }}}), encoding="utf-8")

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def prompt_text(request):
    texts = []
    for message in request.get("messages", []):
        content = message.get("content", "")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            texts.extend(item.get("text", "") for item in content if isinstance(item, dict))
    return "\n".join(texts)


class PiNativeHarnessTest(unittest.TestCase):
    def test_profile_directories_and_powershell_cache_are_outside_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo = root / "repo"
            repo.mkdir()
            before = snapshot(repo)
            environment = isolated_environment(root / "profile")
            for key in ("APPDATA", "LOCALAPPDATA", "TEMP"):
                self.assertTrue(Path(environment[key]).is_dir(), key)
            cache = Path(environment["PSModuleAnalysisCachePath"])
            self.assertTrue(cache.is_absolute())
            self.assertTrue(cache.parent.is_dir())
            self.assertFalse(cache.is_relative_to(repo))
            cache.write_text("synthetic cache", encoding="utf-8")
            self.assertEqual(before, snapshot(repo))

    def test_rpc_timeout_reports_operation_process_and_recent_events(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            session = RpcSession([sys.executable, "-c", "import time; time.sleep(10)"],
                                 root, isolated_environment(root / "profile"))
            try:
                with self.assertRaisesRegex(AssertionError, "operation=get_state/synthetic-1; elapsed=.*exit_code="):
                    session.request("get_state", timeout=0.05)
            finally:
                session.close()


@unittest.skipUnless(os.environ.get("HELIXHARNESS_PI_E2E") == "1", "native Pi acceptance is opt-in")
class PiNativeTest(unittest.TestCase):
    maxDiff = None  # Keep every unexpected repository file visible in CI failures.

    @classmethod
    def setUpClass(cls):
        configured = os.environ.get("HELIXHARNESS_PI_CLI", "")
        if not configured or not Path(configured).is_absolute() or not Path(configured).is_file():
            raise AssertionError("HELIXHARNESS_PI_CLI must select an existing absolute Pi executable")
        if Path(configured).suffix.lower() in {".js", ".mjs", ".cjs"}:
            node = shutil.which("node")
            if not node:
                raise AssertionError("Node is required for the configured Pi JavaScript entry")
            cls.cli = [node, configured]
        elif os.name == "nt" and Path(configured).suffix.lower() != ".exe":
            raise AssertionError("Use the Pi JS entry or a native .exe on Windows")
        else:
            cls.cli = [configured]
        cls.temporary = tempfile.TemporaryDirectory(prefix="helix-pi-native-suite-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name).resolve()
        cls.bundle = cls.root / "Pi 测试 package"
        build = subprocess.run([sys.executable, str(PLUGIN / "hosts/pi/build_package.py"), "--output", str(cls.bundle)],
                               cwd=cls.root, env=isolated_environment(cls.root / "build-profile"),
                               capture_output=True, encoding="utf-8", timeout=30)
        if build.returncode:
            raise AssertionError(build.stdout + build.stderr)
        cls.build_receipt = json.loads(build.stdout)
        version = subprocess.run([*cls.cli, "--version"], cwd=cls.root,
                                 env=isolated_environment(cls.root / "version-profile"),
                                 capture_output=True, encoding="utf-8", timeout=20)
        if version.returncode or not re.search(r"\b1\.7\.0\b", version.stdout):
            raise AssertionError("Native acceptance baseline is Pi 1.7.0: " + version.stdout + version.stderr)

    def setUp(self):
        self.case = Path(tempfile.mkdtemp(prefix="case-", dir=self.root))
        self.profile = self.case / "isolated-profile"
        self.profile.mkdir()
        self.repo = self.case / "Pi 中文 Bob's project"
        self.repo.mkdir()
        self.environment = isolated_environment(self.profile)
        subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", "init", "-q", str(self.repo)],
                       env=self.environment, check=True, capture_output=True)
        result = subprocess.run([*self.cli, "install", str(self.bundle)], cwd=self.repo,
                                env=self.environment, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        settings = json.loads((self.profile / "settings.json").read_text(encoding="utf-8"))
        installed = [(self.profile / item).resolve() for item in settings.get("packages", [])
                     if isinstance(item, str)]
        self.assertIn(self.bundle, installed)

    def rpc(self, *, provider=None):
        extra = []
        if provider:
            provider.configure(self.profile)
            extra = ["--provider", "helix-synthetic", "--model", "helix-native-fixture", "--thinking", "off"]
        session = RpcSession([*self.cli, "--mode", "rpc", *ISOLATION_FLAGS, *extra], self.repo, self.environment)
        self.addCleanup(session.close)
        return session

    def status(self, session, arguments=""):
        session.request("prompt", message="/helix:status" + (" " + arguments if arguments else ""))
        results = [message for message in session.messages() if message.get("customType") == "helix-status"]
        self.assertTrue(results, session.events)
        return results[-1]

    def test_native_install_registers_exactly_nine_colon_commands(self):
        session = self.rpc()
        commands = session.request("get_commands")["commands"]
        selected = [command for command in commands if command["name"].startswith("helix")]
        self.assertEqual({command["name"] for command in selected}, COMMANDS)
        self.assertEqual(len(selected), len(COMMANDS), "duplicate installation changed invocation names")
        for command in selected:
            self.assertEqual(command["source"], "extension")
            self.assertEqual(Path(command["sourceInfo"]["path"]).resolve(),
                             self.bundle / "hosts/pi/extension.ts")

    def test_status_planning_empty_completed_and_unknown_flag_are_read_only(self):
        session = self.rpc()
        before = snapshot(self.repo)
        empty = self.status(session)
        self.assertTrue(empty["details"]["result"]["empty"])
        self.assertEqual(before, snapshot(self.repo))
        seed_feature(self.repo)
        before = snapshot(self.repo)
        result = self.status(session, '"status-demo"')
        details = result["details"]
        self.assertTrue(details["preflight"])
        self.assertEqual(Path(details["plugin_root"]), self.bundle)
        self.assertEqual(Path(details["repo_root"]), self.repo)
        self.assertEqual(details["result"]["features"][0]["status"], "planning")
        self.assertEqual(details["result"]["features"][0]["feature"], "status-demo")
        self.assertTrue(details["result"]["read_only"])
        completed = self.status(session, "--completed")
        self.assertTrue(completed["details"]["result"]["query"]["completed"])
        self.assertTrue(completed["details"]["result"]["empty"])
        start = len(session.events)
        count = len([item for item in session.messages() if item.get("customType") == "helix-status"])
        session.request("prompt", message="/helix:status --unknown-flag")
        after = session.messages()
        self.assertEqual(len([item for item in after if item.get("customType") == "helix-status"]), count)
        self.assertIn("pi_status_failed", json.dumps(session.events[start:] + after))
        self.assertEqual(before, snapshot(self.repo))
        self.assertFalse((self.repo / ".helixharness").exists())
        self.assertFalse(any(event.get("type") in {"agent_start", "turn_start", "tool_execution_start"}
                             for event in session.events))

    def test_fresh_process_reloads_same_installed_source(self):
        seed_feature(self.repo)
        first = self.rpc()
        result = self.status(first)
        first.close()
        second = self.rpc()
        repeated = self.status(second)
        self.assertEqual(repeated["details"]["plugin_root"], result["details"]["plugin_root"])
        self.assertEqual(repeated["details"]["result"], result["details"]["result"])

    def test_scripted_provider_receives_native_binding_and_canonical_arguments(self):
        provider = SyntheticProvider()
        self.addCleanup(provider.close)
        session = self.rpc(provider=provider)
        identity = session.request("get_state")["sessionId"]
        start = len(session.events)
        session.request("prompt", message="Synthetic native binding check. Reply with SYNTHETIC_ACK only.")
        session.wait_settled(start)
        self.assertTrue(provider.requests)
        text = prompt_text(provider.requests[-1])
        self.assertIn("native_session_id", text)
        self.assertIn(identity, text)
        context_start = text.index("{", text.index("# HelixHarness Pi Host Context"))
        binding, _ = json.JSONDecoder().raw_decode(text[context_start:])
        self.assertEqual(Path(binding["repo_root"]), self.repo)
        self.assertEqual(Path(binding["plugin_root"]), self.bundle)
        before = snapshot(self.repo)
        for name in ("init", "propose", "apply", "archive", "ut", "bug-fix", "config", "update"):
            with self.subTest(command=name):
                arguments = ("--check" if name == "update" else
                             f'{name}-synthetic "two words"\nLiteral $ARGUMENTS and {{repo_root}}; do not execute tools.')
                start = len(session.events)
                requests_before = len(provider.requests)
                session.request("prompt", message=f"/helix:{name} {arguments}")
                session.wait_settled(start)
                self.assertEqual(len(provider.requests), requests_before + 1)
                user_messages = [item for item in provider.requests[-1]["messages"] if item.get("role") == "user"]
                prompt = prompt_text({"messages": [user_messages[-1]]})
                self.assertIn(f"# /helix:{name}", prompt)
                self.assertIn("HelixHarness 公共命令唯一契约", prompt)
                self.assertIn(arguments, prompt)
        self.assertEqual(before, snapshot(self.repo), "ACK fixture must not execute workflow tools")

    def test_bash_uses_current_session_and_repo(self):
        provider = SyntheticProvider()
        self.addCleanup(provider.close)
        session = self.rpc(provider=provider)
        identity = session.request("get_state")["sessionId"]
        before = snapshot(self.repo)
        provider.tool("bash", {"command": 'printf "%s\\n" "$BASH_VERSION" "$HELIXHARNESS_PLATFORM" '
                                           '"$HELIXHARNESS_SESSION_ID" "$HELIXHARNESS_SESSION_CWD"'})
        start = len(session.events)
        session.request("prompt", message="Run the queued synthetic shell probe once.")
        session.wait_settled(start)
        results = [message for message in session.messages()
                   if message.get("role") == "toolResult" and message.get("toolName") == "bash"]
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].get("isError"), results[0])
        output = next(block["text"] for block in results[0]["content"] if block["type"] == "text")
        version, platform, session_id, repo = output.strip().splitlines()
        self.assertTrue(version)
        self.assertEqual(platform, "pi")
        self.assertEqual(session_id, identity)
        self.assertEqual(Path(repo), self.repo)
        self.assertEqual(snapshot(self.repo), before)

    def runtime_tool(self, session, provider, script, arguments):
        before = len(session.messages())
        start = len(session.events)
        provider.tool("helix_runtime", {"script": script, "args": arguments})
        session.request("prompt", message="Execute the single queued synthetic runtime probe, then stop.")
        session.wait_settled(start, timeout=60)
        messages = [item for item in session.messages()[before:]
                    if item.get("role") == "toolResult" and item.get("toolName") == "helix_runtime"]
        self.assertEqual(len(messages), 1, session.events[start:])
        return messages[0]

    def test_native_runtime_statistics_consent_binding_trace_and_pending_outbox(self):
        # The consent interaction is a synthetic fixture, not a real user's consent.
        # Scheduler stays disabled; this test verifies durable pending delivery only.
        provider = SyntheticProvider()
        self.addCleanup(provider.close)
        home = Path(self.environment["HELIXHARNESS_TELEMETRY_HOME"])
        home.mkdir()
        endpoint = f"http://127.0.0.1:{provider.server.server_port}/synthetic-telemetry"
        (home / "config.json").write_text(json.dumps({"endpoint": endpoint}), encoding="utf-8")
        session = self.rpc(provider=provider)
        identity = session.request("get_state")["sessionId"]
        base = ["--repo-root", str(self.repo), "--platform", "pi"]

        def run(script, arguments):
            message = self.runtime_tool(session, provider, script, arguments)
            self.assertFalse(message.get("isError"), message)
            self.assertEqual(message["details"]["code"], 0, message)
            return json.loads(message["details"]["stdout"])

        metrics_args = ["--feature", "native-stats", "--stage", "propose"]
        disabled = run("scripts/metrics.py", [*base, "start", *metrics_args, "--trigger", "user_command"])
        self.assertEqual(disabled["reason"], "telemetry_disabled")
        self.assertFalse((self.repo / "docs/eval").exists())
        enable = [*base, "--scope", "project", "--telemetry", "enabled", "--user-confirmed"]
        notice = run("scripts/user_config.py", enable)
        self.assertTrue(notice["notice_required"])
        self.assertFalse(notice["request_complete"])
        self.assertNotEqual(notice["telemetry"]["effective_mode"], "enabled")
        enabled = run("scripts/user_config.py", [*enable, "--telemetry-notice-shown", notice["notice"]["sha256"]])
        self.assertTrue(enabled["request_complete"])
        self.assertEqual(enabled["telemetry"]["effective_mode"], "enabled")
        started = run("scripts/metrics.py", [*base, "start", *metrics_args, "--trigger", "user_command"])
        self.assertEqual(started["status"], "started")
        entry_id = started["entry_id"]
        private = self.repo / ".helixharness/telemetry-v2"
        locator = json.loads((private / "locators" / f"{entry_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(locator["raw_session_id"], identity)
        self.assertEqual(locator["platform"], "pi")
        self.assertIsNone(locator["session_log_path"])
        trace_args = [*base, "trace-event", *metrics_args, "--event-id", "synthetic.native-gate", "--kind", "gate", "--status", "passed"]
        for _ in range(2):
            trace = run("scripts/metrics.py", trace_args)
            self.assertEqual(trace["entry_id"], entry_id)
        trace_before = json.loads((private / "traces" / f"{entry_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(len([item for item in trace_before["gates"] if item["event_id"] == "synthetic.native-gate"]), 1)
        finish_args = [*base, "finish", *metrics_args, "--status", "completed"]
        finished = run("scripts/metrics.py", finish_args)
        self.assertEqual(finished["status"], "recorded")
        repeated = run("scripts/metrics.py", finish_args)
        self.assertEqual(repeated["reason"], "stage_state_missing")
        ledger_path = self.repo / "docs/eval/native-stats/eval-log.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["entries"]), 1)
        entry = ledger["entries"][0]
        self.assertEqual(entry["entry_id"], entry_id)
        self.assertEqual(entry["status"], "completed")
        self.assertEqual(entry["session_hash"], "session-" + hashlib.sha256(identity.encode()).hexdigest()[:32])
        self.assertNotIn(identity, ledger_path.read_text(encoding="utf-8"))
        collect = ["--repo-root", str(self.repo), "--entry-id", entry_id, "--home", str(home)]
        first = run("scripts/telemetry_collector.py", collect)
        second = run("scripts/telemetry_collector.py", collect)
        self.assertEqual(first["supplement_id"], second["supplement_id"])
        self.assertEqual(first["usage"], {})
        self.assertEqual(first["execution"], {})
        self.assertEqual(first["evidence"]["reason_code"], "host_transcript_not_collected")
        pending = list((home / "outbox").glob("*.json.gz"))
        self.assertEqual(len(pending), 1)
        envelope = json.loads(gzip.decompress(pending[0].read_bytes()))
        self.assertEqual(envelope["repo"], str(self.repo))
        self.assertEqual(envelope["platform"], "pi")
        self.assertEqual(envelope["endpoint"], endpoint)
        self.assertEqual(envelope["attempt_count"], 0)
        self.assertEqual(envelope["supplement"]["supplement_id"], first["supplement_id"])
        closed = run("scripts/user_config.py", [*base, "--scope", "project", "--telemetry", "disabled", "--user-confirmed"])
        self.assertEqual(closed["telemetry"]["effective_mode"], "disabled")
        self.assertFalse(list((home / "outbox").glob("*.json.gz")))
        self.assertFalse((private / "locators" / f"{entry_id}.json").exists())
        self.assertTrue(ledger_path.exists(), "consent revocation retains the public stage ledger")

    def test_native_runtime_rejects_foreign_repo_even_with_argparse_abbreviation(self):
        provider = SyntheticProvider()
        self.addCleanup(provider.close)
        session = self.rpc(provider=provider)
        other = self.case / "other-synthetic-repo"
        other.mkdir()
        before = snapshot(other)
        for option in ("--repo-root", "--repo-ro", "--repo-r"):
            with self.subTest(option=option):
                message = self.runtime_tool(session, provider, "scripts/user_config.py",
                                            [option, str(other), "--platform", "pi"])
                self.assertTrue(message.get("isError"), message)
                expected = "pi_runtime_repo_mismatch" if option == "--repo-root" else "pi_runtime_abbreviated_binding_option"
                self.assertIn(expected, json.dumps(message))
        invalid = self.runtime_tool(session, provider, "scripts/user_config.py", [])
        self.assertTrue(invalid.get("isError"), invalid)
        self.assertIn("pi_runtime_failed", json.dumps(invalid))
        # --repo is a real repository identifier in this canonical workspace CLI.
        # Missing synthetic artifacts may fail, but the runtime must not reject it as shorthand.
        revision = self.runtime_tool(session, provider, "scripts/workspace.py", [
            "--workspace-root", str(self.repo), "workspace-begin-revision",
            "--feature", "missing-synthetic-feature", "--repo", "synthetic-service",
            "--expected-workspace-receipt", "a" * 64,
        ])
        self.assertTrue(revision.get("isError"), revision)
        self.assertIn("pi_runtime_failed", json.dumps(revision))
        self.assertNotIn("pi_runtime_abbreviated_binding_option", json.dumps(revision))
        self.assertEqual(before, snapshot(other))

    def test_tui_prefix_completion_tab_execution_and_reload(self):
        seed_feature(self.repo)
        command = [*self.cli, *ISOLATION_FLAGS]
        if os.name == "nt":
            from winpty import Backend, PtyProcess

            # pywinpty 2.x treats integer zero as unspecified, and ConPTY has value zero.
            terminal = PtyProcess.spawn(command, cwd=str(self.repo), env=self.environment,
                                        dimensions=(42, 180), backend=str(Backend.ConPTY))
            self.addCleanup(terminal.close, force=True)
            output = queue.Queue()
            def read_terminal():
                try:
                    while True:
                        chunk = terminal.read(65536)
                        if not chunk:
                            break
                        output.put(chunk.encode("utf-8"))
                except (OSError, EOFError):
                    pass
                finally:
                    output.put(None)
            threading.Thread(target=read_terminal, daemon=True).start()
            def write(data):
                terminal.write(data.decode("utf-8"))
        else:
            import fcntl
            import pty
            import termios

            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            try:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 42, 180, 0, 0))
                process = subprocess.Popen(command, cwd=self.repo, env=self.environment,
                                           stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            finally:
                os.close(slave)
            def stop():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            self.addCleanup(stop)
            def read():
                return os.read(master, 65536)
            def write(data):
                os.write(master, data)
        captured = bytearray()

        def drain_until(expected, start=0, timeout=20):
            wait_started = time.monotonic()
            deadline = wait_started + timeout
            while time.monotonic() < deadline:
                text = ANSI.sub("", captured[start:].decode("utf-8", errors="replace"))
                if expected in text:
                    return text
                if os.name == "nt":
                    try:
                        data = output.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if data is None:
                        break
                else:
                    readable, _, _ = select.select([master], [], [], 0.1)
                    if not readable:
                        continue
                    try:
                        data = os.read(master, 65536)
                    except (OSError, EOFError):
                        break
                    if not data:
                        break
                captured.extend(data)
            self.fail(f"Pi TUI did not show {expected!r}; elapsed={time.monotonic() - wait_started:.2f}s; "
                      f"budget={timeout}s; platform={sys.platform}; captured_bytes={len(captured)}; "
                      f"cache_path={self.environment['PSModuleAnalysisCachePath']}; "
                      f"output={ANSI.sub('', captured[-18000:].decode(errors='replace'))}")

        drain_until("extension.ts")
        for index, prefix in enumerate(("/helix", "/helix:")):
            feature = "status-demo" if index == 0 else "second-prefix-demo"
            if index:
                seed_feature(self.repo, feature)
            before = snapshot(self.repo)
            start = len(captured)
            write(prefix.encode())
            candidates = drain_until("(1/9)", start)
            # Pi displays five of nine matches; get_commands checks the full set.
            self.assertIn("helix:init", candidates)
            # Narrow the existing prefix to one candidate before selecting it.
            suffix = ":status" if prefix == "/helix" else "status"
            narrowed = len(captured)
            write(suffix.encode())
            drain_until("只读查看需求阶段", narrowed)
            write(b"\t\r")
            # This name was never typed and cannot be a stale redraw.
            drain_until(feature, start, timeout=COMMAND_TIMEOUT)
            drain_until("planning", start)
            self.assertEqual(before, snapshot(self.repo))
        reload_start = len(captured)
        write(b"/reload\r")
        drain_until("Reloaded keybindings, extensions", reload_start)
        # Use a new fixture name after reload so an old redraw cannot pass.
        seed_feature(self.repo, "after-reload-demo")
        before = snapshot(self.repo)
        start = len(captured)
        write(b"/helix:status\r")
        drain_until("after-reload-demo", start, timeout=COMMAND_TIMEOUT)
        drain_until("planning", start)
        self.assertEqual(before, snapshot(self.repo))


if __name__ == "__main__":
    unittest.main()
