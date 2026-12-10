"""Pi Host Kit integration checks using synthetic repositories and public packages.

These tests exercise shared contracts, packaging and Init gates. They do not
stand in for native Pi command completion or a real model workflow.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import unittest

from host_runtime import HostContractError, HostRegistry
from host_runtime.command_projection import WORKFLOW_COMMANDS, load_command_projection
from host_runtime.project_config import load_project_config
from init_guidance import project_guidance
import init_state
from project_hooks_cli import project_hooks
from telemetry_hosts import build_runtime_snapshot
from update_hosts.cursor import _distributed


PLUGIN = Path(__file__).resolve().parents[2]


class PiHostTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="helix-pi-contract-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "synthetic project"
        self.repo.mkdir()

    def run_script(self, plugin, name, *arguments):
        environment = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("HELIXHARNESS_", "CLAUDE_", "CODEX_", "PI_"))
            and key not in {"PYTHONPATH", "PYTHONHOME", "NODE_PATH"}
        }
        environment.update({"HOME": str(self.root / "isolated-home"), "PYTHONDONTWRITEBYTECODE": "1"})
        return subprocess.run(
            [sys.executable, "-B", str(plugin / name), *map(str, arguments)],
            cwd=self.repo, env=environment, capture_output=True, text=True, timeout=30,
        )

    def test_pi_workflow_plugin_boundaries_accept_native_host(self):
        script = "scripts/workflow_plugins_cli.py"
        for arguments, expected in (
            (("doctor", "--host", "pi"), "unbound"),
            (("before-core", "--feature", "synthetic", "--core", "propose", "--host", "pi"), "ready"),
        ):
            with self.subTest(arguments=arguments):
                result = self.run_script(PLUGIN, script, "--repo-root", self.repo, *arguments)
                payload = json.loads(result.stdout)
                if arguments[0] == "doctor":
                    self.assertEqual(payload["host"], "pi")
                    self.assertEqual(payload["status"], expected)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(payload[expected])

    def test_pi_and_antigravity_workflow_entries_coexist(self):
        from workflow_plugins.adapters import HOSTS, command_entry
        from workflow_plugins.editor_validation import trial_prompts

        prompts = trial_prompts(self.repo, "synthetic", "Synthetic")
        for host, expected in (("pi", "/helix:propose"), ("antigravity", "/helix-propose")):
            with self.subTest(host=host):
                self.assertIn(host, HOSTS)
                self.assertEqual(command_entry(host, "propose"), expected)
                self.assertIn(expected, str(prompts[host]))

    def test_pi_and_original_hosts_resolve_their_own_resources(self):
        registry = HostRegistry.discover(PLUGIN / "hosts")
        for host in ("pi", "antigravity", "claude-code", "codex", "cursor"):
            with self.subTest(host=host):
                manifest = registry.require(host)
                projection = load_command_projection(manifest)
                self.assertEqual(set(projection.entrypoints), WORKFLOW_COMMANDS)
                for command, (_, contract) in projection.entrypoints.items():
                    self.assertEqual(contract, f"commands/{command}.md")
                result = self.run_script(PLUGIN, "scripts/host_runtime_cli.py", "resolve", "--platform", host)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                context = json.loads(result.stdout)
                self.assertEqual(context["host_id"], host)
                self.assertEqual(Path(context["plugin_root"]), PLUGIN)
                self.assertEqual(Path(context["host_manifest"]), PLUGIN / "hosts" / host / "host.json")
                for path in context["resolved_resources"].values():
                    self.assertTrue(Path(path).is_file(), path)
                    self.assertTrue(Path(path).is_relative_to(PLUGIN), path)

    def test_pi_resource_references_survive_cursor_distribution_selection(self):
        manifest = HostRegistry.discover(PLUGIN / "hosts").require("pi")
        for name in manifest.adapters:
            if manifest.adapter_reference(name).kind != "resource":
                continue
            resource = manifest.resolve_resource_adapter(name).relative_to(PLUGIN)
            self.assertTrue(_distributed(PurePosixPath(resource.as_posix())), name)

    def test_standalone_pi_package_has_no_dependency_on_other_host_installs(self):
        package = self.root / "installed package"
        result = self.run_script(PLUGIN, "hosts/pi/build_package.py", "--output", package)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        registry = HostRegistry.discover(package / "hosts")
        self.assertEqual(registry.supported_ids(), ("pi",))
        self.assertEqual(registry.require("pi").support_level, "stable")
        self.assertEqual([host["host_id"] for host in build_runtime_snapshot(package)["hosts"]], ["pi"])
        context_result = self.run_script(package, "scripts/host_runtime_cli.py", "resolve", "--platform", "pi")
        self.assertEqual(context_result.returncode, 0, context_result.stdout + context_result.stderr)
        context = json.loads(context_result.stdout)
        self.assertEqual(Path(context["plugin_root"]), package)
        for path in context["resolved_resources"].values():
            self.assertTrue(Path(path).is_file(), path)
            self.assertTrue(Path(path).is_relative_to(package), path)
        metadata = json.loads((package / "package.json").read_text())
        for relative in metadata["pi"]["extensions"]:
            self.assertTrue((package / relative).is_file(), relative)
        for host in ("claude-code", "codex", "cursor", "opencode", "qoder"):
            self.assertFalse((package / "hosts" / host).exists(), host)
        runtime = Path(context["resolved_resources"]["runtime"])
        runtime.unlink()
        with self.assertRaisesRegex(HostContractError, "适配器资源不存在: pi.runtime"):
            HostRegistry.discover(package / "hosts")
        for host in ("claude-code", "codex", "cursor"):
            self.assertEqual(HostRegistry.discover(PLUGIN / "hosts").require(host).host_id, host)

    def test_package_skips_dependency_links_and_rejects_redirected_resources(self):
        source = self.root / "standalone"
        first = self.run_script(PLUGIN, "hosts/pi/build_package.py", "--output", source)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        external = self.root / "external scripts"
        external.mkdir()
        (external / "external.py").write_text("# synthetic file\n", encoding="utf-8")

        def link(directory):
            if os.name == "nt":
                subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/j", str(directory), str(external)],
                               check=True, capture_output=True)
            else:
                directory.symlink_to(external, target_is_directory=True)

        link(source / "hosts/pi/node_modules")
        bundle = self.root / "rebuilt"
        rebuilt = self.run_script(source, "hosts/pi/build_package.py", "--output", bundle)
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stdout + rebuilt.stderr)
        self.assertFalse((bundle / "hosts/pi/node_modules").exists())
        self.assertTrue((bundle / "hosts/pi/windows_rpc_job.py").is_file())
        link(source / "hosts/pi/redirect")
        failed = self.run_script(source, "hosts/pi/build_package.py", "--output", self.root / "invalid")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("package resource is a link", failed.stderr)
        self.assertFalse((self.root / "invalid").exists())

    def test_pi_project_hooks_skip_without_touching_other_host_settings(self):
        preserved = {
            ".pi/settings.json": '{"packages":["./synthetic-package"]}\n',
            ".claude/settings.json": '{"custom":"claude"}\n',
            ".codex/hooks.json": '{"custom":"codex"}\n',
            ".cursor/hooks.json": '{"custom":"cursor"}\n',
        }
        for name, content in preserved.items():
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        manifest = HostRegistry.discover(PLUGIN / "hosts").require("pi")
        config = load_project_config(manifest)
        self.assertEqual(config.entry_file, "AGENTS.md")
        self.assertIsNone(config.settings_file)
        for action in ("merge", "check"):
            self.assertEqual(project_hooks(self.repo, "pi", action)["status"], "skipped")
        after = {p.relative_to(self.repo).as_posix(): p.read_text() for p in self.repo.rglob("*") if p.is_file()}
        self.assertEqual(after, preserved)

    def test_pi_scan_and_skipped_settings_do_not_complete_init_before_parent_gates(self):
        state_file = self.repo / "docs/.helixharness-init-state.json"
        state_file.parent.mkdir()
        deliverables = {
            "knowledge": ["docs/knowledge/index.md", "docs/knowledge/project-context.md"],
            "harness": ["docs/harness/index.md"],
            "hooks": ["docs/hooks/index.md"],
        }
        for relative in (path for paths in deliverables.values() for path in paths):
            target = self.repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("Synthetic verified artifact\n")
        gates = {"artifacts": True, "hooks": True, "telemetry": True}
        for mode, project_type in (("service", "backend"), ("frontend", "frontend"),
                                   ("fullstack", "fullstack-separated")):
            with self.subTest(mode=mode):
                state_file.write_text(json.dumps({
                    "projectType": project_type, "scanPlan": [],
                    "scanStatus": "pending", "bootstrapStatus": "pending",
                }))
                init_state.transition(self.repo, mode, "scan-complete", now=100)
                if mode == "fullstack":
                    init_state.transition(self.repo, mode, "backend-complete", deliverables=deliverables,
                                          verified={"artifacts": True}, now=200)
                self.assertEqual(project_hooks(self.repo, "pi", "check")["status"], "skipped")
                project_guidance(self.repo, "pi", mode, "merge")
                self.assertEqual(project_guidance(self.repo, "pi", mode, "check")["status"], "pass")
                before = state_file.read_bytes()
                self.assertNotIn("completedAt", json.loads(before))
                for gate in gates:
                    with self.assertRaisesRegex(init_state.InitStateError, "init_completion_gates_incomplete"):
                        init_state.transition(self.repo, mode, "complete", deliverables=deliverables,
                                              verified={**gates, gate: False}, now=300)
                    self.assertEqual(state_file.read_bytes(), before)
                artifact = self.repo / "docs/knowledge/project-context.md"
                saved = artifact.read_bytes()
                artifact.write_bytes(b"")
                with self.assertRaises(init_state.InitStateError):
                    init_state.transition(self.repo, mode, "complete", deliverables=deliverables,
                                          verified=gates, now=300)
                self.assertEqual(state_file.read_bytes(), before)
                artifact.write_bytes(saved)
                init_state.transition(self.repo, mode, "complete", deliverables=deliverables,
                                      verified=gates, now=300)
                completed = state_file.read_bytes()
                self.assertEqual(json.loads(completed)["completedAt"], 300)
                self.assertFalse(init_state.transition(self.repo, mode, "complete", deliverables=deliverables,
                                                      verified=gates, now=999)["changed"])
                self.assertEqual(state_file.read_bytes(), completed)


if __name__ == "__main__":
    unittest.main()
