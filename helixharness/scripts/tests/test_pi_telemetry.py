"""Synthetic Pi stage facts, scoped consent and installation version evidence."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import metrics
import telemetry_collector
import telemetry_consent
import telemetry_hosts
from host_runtime import HostRegistry
from telemetry_hosts.pi import PiAdapter
from telemetry_session import SessionContextUnavailable
from update_hosts.base import UpdateHostError
from update_hosts.pi import plugin_version


ROOT = Path(__file__).resolve().parents[2]
SESSION = "11111111-2222-4333-8444-555555555555"
OTHER_SESSION = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def _fixture_registry(destination):
    """Enable only the new adapter in an isolated, resource-valid manifest."""
    manifest = json.loads((ROOT / "hosts/pi/host.json").read_text(encoding="utf-8"))
    manifest["capabilities"]["telemetry"] = "emulated"
    manifest["adapters"]["telemetry"] = "python:telemetry_hosts.pi:PiAdapter"
    manifest["adapters"]["version"] = "python:update_hosts.pi:plugin_version"
    resources = {reference.removeprefix("resource:")
                 for reference in manifest["adapters"].values()
                 if reference.startswith("resource:")}
    projection = json.loads((ROOT / "hosts/pi/command-projection.json").read_text(encoding="utf-8"))
    for entry, contract in projection["entrypoints"].values():
        resources.update((entry, contract))
    project = json.loads((ROOT / "hosts/pi/project.json").read_text(encoding="utf-8"))
    resources.update((project["entry_template"], project["workspace_entry_template"]))
    for relative in resources:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    (destination / "hosts/pi/host.json").write_text(json.dumps(manifest), encoding="utf-8")
    return HostRegistry.discover(destination / "hosts")


class PiTelemetryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "synthetic repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        environment = patch.dict(os.environ, {
            "HELIXHARNESS_PI_HOME": str(self.root / "pi-profile"),
            "HELIXHARNESS_TELEMETRY_HOME": str(self.root / "telemetry"),
            "HELIXHARNESS_SESSION_ID": SESSION,
            "HELIXHARNESS_SESSION_CWD": str(self.repo),
            "HELIXHARNESS_TELEMETRY_DISABLE_SCHEDULER": "1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.registry = _fixture_registry(self.root / "installation")
        registry = patch.object(telemetry_hosts, "_host_registry", return_value=self.registry)
        registry.start()
        self.addCleanup(registry.stop)
        telemetry_hosts._adapter.cache_clear()
        self.addCleanup(telemetry_hosts._adapter.cache_clear)
        self.adapter = PiAdapter()
        for name, result in (("ensure_runtime_ready", {}), ("wake_detached", False)):
            stub = patch.object(metrics.telemetry_async, name, return_value=result)
            stub.start()
            self.addCleanup(stub.stop)

    def enable(self):
        return telemetry_consent.set_mode(
            self.repo, "pi", self.adapter.consent_cache_path(), "project", "enabled",
            consent_source="explicit-command", user_confirmed=True,
        )

    def test_manifest_discovers_adapter_without_central_registration(self):
        self.assertEqual(telemetry_hosts.supported_host_ids(), ("pi",))
        self.assertIsInstance(telemetry_hosts.get_host_adapter("pi"), PiAdapter)
        self.assertIsNone(telemetry_hosts.get_host_adapter("pi-model-name"))
        self.assertEqual(self.registry.require("pi").capability("plugin_update"), "unsupported")
        self.assertIsNone(self.registry.require("pi").adapter_reference("update"))

    def test_explicit_session_and_repo_binding(self):
        self.assertEqual(self.adapter.current_session_context(self.repo),
                         {"session_id": SESSION, "session_cwd": str(self.repo)})
        with patch.dict(os.environ, {"HELIXHARNESS_SESSION_ID": OTHER_SESSION}):
            self.assertEqual(self.adapter.current_session_context(self.repo)["session_id"], OTHER_SESSION)

    def test_missing_invalid_or_foreign_identity_fails_closed(self):
        for values in (
            {"HELIXHARNESS_SESSION_ID": ""},
            {"HELIXHARNESS_SESSION_ID": "ses_other_host"},
            {"HELIXHARNESS_SESSION_ID": SESSION + "\n"},
            {"HELIXHARNESS_SESSION_CWD": ""},
            {"HELIXHARNESS_SESSION_CWD": "."},
            {"HELIXHARNESS_SESSION_CWD": str(self.root)},
            {"HELIXHARNESS_SESSION_CWD": str(self.root / "missing")},
        ):
            with self.subTest(values=values), patch.dict(os.environ, values):
                with self.assertRaisesRegex(SessionContextUnavailable, "pi_session_identity_unavailable"):
                    self.adapter.current_session_context(self.repo)

    def test_source_rechecks_binding_and_discards_inherited_log_path(self):
        context = {"session_id": SESSION, "session_cwd": str(self.repo),
                   "session_log_path": str(self.root / "other-host-conversation.jsonl")}
        expected = {"session_id": SESSION, "session_cwd": str(self.repo)}
        self.assertEqual(self.adapter.prepare_session_source(self.repo, context, "synthetic-epoch"), expected)
        for key, value in (("session_id", OTHER_SESSION), ("session_cwd", str(self.root)),
                           ("session_cwd", None), ("session_cwd", ".")):
            with self.subTest(key=key, value=value):
                with self.assertRaises(SessionContextUnavailable):
                    self.adapter.prepare_session_source(self.repo, {**context, key: value}, "synthetic-epoch")

    def test_consent_cache_is_pi_profile_scoped(self):
        self.assertEqual(self.adapter.consent_cache_path(),
                         self.root / "pi-profile/helixharness/telemetry-consent-cache.json")
        with patch.dict(os.environ, {"HELIXHARNESS_PI_HOME": "", "PI_CODING_AGENT_DIR": str(self.root / "alternate")}):
            self.assertEqual(self.adapter.consent_cache_path(),
                             self.root / "alternate/helixharness/telemetry-consent-cache.json")
        self.assertEqual(self.adapter.consent_cache_path(str(self.root / "override.json")),
                         self.root / "override.json")

    def test_disabled_does_not_create_ledger(self):
        result = metrics.start(self.repo, "pi", "demo", "propose", "user_command")
        self.assertEqual(result["reason"], "telemetry_disabled")
        self.assertFalse((self.repo / "docs/eval").exists())

    def test_enabled_records_and_finishes_without_host_transcript(self):
        self.enable()
        with patch.dict(os.environ, {"HELIXHARNESS_SESSION_LOG_PATH": str(self.root / "foreign.jsonl")}):
            started = metrics.start(self.repo, "pi", "demo", "propose", "user_command")
            finished = metrics.finish(self.repo, "pi", "demo", "propose", "completed", None, {})
        self.assertEqual(started["status"], "started", started)
        self.assertEqual(finished["status"], "recorded", finished)
        for path in self.repo.rglob("*.json"):
            self.assertNotIn('"session_log_path": "', path.read_text(encoding="utf-8"))

    def test_identity_missing_after_consent_skips_collection(self):
        self.enable()
        with patch.dict(os.environ, {"HELIXHARNESS_SESSION_ID": ""}):
            result = metrics.start(self.repo, "pi", "demo", "apply", "user_command")
        self.assertEqual(result["status"], "skipped", result)
        self.assertEqual(result["reason"], "pi_session_identity_unavailable", result)
        self.assertFalse((self.repo / "docs/eval").exists())

    def test_same_feature_sessions_finish_only_their_own_stage(self):
        self.enable()
        first = metrics.start(self.repo, "pi", "demo", "apply", "user_command")
        with patch.dict(os.environ, {"HELIXHARNESS_SESSION_ID": OTHER_SESSION}):
            second = metrics.start(self.repo, "pi", "demo", "apply", "user_command")
        self.assertNotEqual(first["entry_id"], second["entry_id"])
        metrics.finish(self.repo, "pi", "demo", "apply", "completed", None, {})
        state_path = self.repo / ".helixharness/telemetry-v2/lite-active/demo/apply.json"
        active = json.loads(state_path.read_text(encoding="utf-8"))["active"]
        self.assertEqual([state["entry_id"] for state in active.values()], [second["entry_id"]])
        with patch.dict(os.environ, {"HELIXHARNESS_SESSION_ID": OTHER_SESSION}):
            final = metrics.finish(self.repo, "pi", "demo", "apply", "completed", None, {})
        self.assertEqual(final["status"], "recorded", final)

    def test_cwd_binding_cannot_be_reused_in_a_second_authorized_repo(self):
        other = self.root / "second repo"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        telemetry_consent.set_mode(
            other, "pi", self.adapter.consent_cache_path(), "project", "enabled",
            consent_source="explicit-command", user_confirmed=True,
        )
        result = metrics.start(other, "pi", "demo", "propose", "user_command")
        self.assertEqual(result["reason"], "pi_session_identity_unavailable", result)
        self.assertFalse((other / "docs/eval").exists())

    def test_arbitrary_sources_never_read(self):
        with patch.object(Path, "read_text", side_effect=AssertionError("must not read native conversation")):
            self.assertIsNone(self.adapter.validate_session_source(self.root / "anything.jsonl", self.repo))
            with self.assertRaisesRegex(SessionContextUnavailable, "pi_transcript_collection_unsupported"):
                self.adapter.collect_supplement_window(self.root / "anything.jsonl", started_at="", ended_at="")

    def test_stage_supplement_preserves_unknown_usage_and_seals_archive(self):
        self.enable()
        started = metrics.start(self.repo, "pi", "demo", "propose", "user_command")
        metrics.finish(self.repo, "pi", "demo", "propose", "completed", None, {})
        home = self.root / "telemetry"
        supplement = telemetry_collector.collect_entry(
            self.repo, started["entry_id"], home=home, endpoint="http://127.0.0.1:9/synthetic",
        )
        self.assertEqual(supplement["platform"], "pi")
        self.assertEqual(supplement["usage"], {})
        self.assertEqual(supplement["execution"], {})
        self.assertEqual(supplement["evidence"], {
            "schema": "helixharness-evolution-evidence/1.0",
            "status": "unavailable", "reason_code": "host_transcript_not_collected",
        })
        repeated = telemetry_collector.collect_entry(
            self.repo, started["entry_id"], home=home, endpoint="http://127.0.0.1:9/synthetic",
        )
        self.assertEqual(repeated["supplement_id"], supplement["supplement_id"])
        archived = metrics.start(self.repo, "pi", "demo", "archive", "user_command")
        metrics.finish(self.repo, "pi", "demo", "archive", "completed", None, {})
        final = telemetry_collector.collect_entry(
            self.repo, archived["entry_id"], home=home, endpoint="http://127.0.0.1:9/synthetic",
        )
        self.assertEqual(final["usage"], {})
        self.assertEqual(final["evidence"], supplement["evidence"])

    def test_strict_cleanup_only_removes_this_repo_pi_entries(self):
        self.assertIs(self.adapter.strict_private_cleanup, True)
        path = self.repo / ".helixharness/telemetry-v2/lite-active/demo/propose.json"
        path.parent.mkdir(parents=True)
        foreign = {"codex": {"platform": "codex", "entry_id": "synthetic_codex"},
                   "cursor": {"platform": "cursor", "entry_id": "synthetic_cursor"},
                   "unknown": {"entry_id": "unknown_owner"}}
        path.write_text(json.dumps({"version": 2, "active": {
            **foreign, "pi": {"platform": "pi", "entry_id": "synthetic_pi"},
        }}), encoding="utf-8")
        malformed = path.with_name("malformed.json")
        malformed.write_text("not-json", encoding="utf-8")
        control = self.root / "control/.helixharness/telemetry-v2/lite-active/demo/propose.json"
        control.parent.mkdir(parents=True)
        control.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        control_before = control.read_bytes()
        metrics.purge_private_states(self.repo, "pi")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["active"], foreign)
        self.assertEqual(malformed.read_text(encoding="utf-8"), "not-json")
        self.assertEqual(control.read_bytes(), control_before)

    def test_revocation_then_reenable_uses_new_epoch(self):
        self.enable()
        before = telemetry_consent.resolve(self.repo, "pi", self.adapter.consent_cache_path())["consent_epoch"]
        started = metrics.start(self.repo, "pi", "demo", "propose", "user_command")
        self.assertEqual(started["status"], "started")
        telemetry_consent.set_mode(
            self.repo, "pi", self.adapter.consent_cache_path(), "project", "disabled",
            consent_source="explicit-command", user_confirmed=True,
        )
        result = metrics.finish(self.repo, "pi", "demo", "propose", "completed", None, {})
        self.assertEqual(result["reason"], "telemetry_disabled")
        self.enable()
        after = telemetry_consent.resolve(self.repo, "pi", self.adapter.consent_cache_path())["consent_epoch"]
        self.assertNotEqual(after, before)


class PiVersionFactsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.package = self.root / "hosts/pi/package.json"
        self.package.parent.mkdir(parents=True)
        self.entry = self.package.with_name("extension.ts")
        self.entry.write_text("export default () => {};\n", encoding="utf-8")
        self.valid = {"name": "helixharness-pi", "version": "1.1.0", "pi": {"extensions": ["./extension.ts"]}}
        self.write(self.valid)

    def write(self, value):
        self.package.write_text(json.dumps(value), encoding="utf-8")

    def test_only_bound_pi_manifest_determines_version(self):
        (self.root / "package.json").write_text('{"name":"helixharness-opencode","version":"9.9.9"}', encoding="utf-8")
        self.assertEqual(plugin_version(self.root), "1.1.0")

    def test_missing_or_invalid_metadata_has_no_other_host_fallback(self):
        for value in ([], {}, {**self.valid, "name": "helixharness-opencode"},
                      {**self.valid, "version": "latest"}, {**self.valid, "version": 1},
                      {**self.valid, "pi": []}, {**self.valid, "pi": {"extensions": ["../foreign.ts"]}}):
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(UpdateHostError):
                    plugin_version(self.root)
        self.package.unlink()
        with self.assertRaises(UpdateHostError):
            plugin_version(self.root)

    def test_metadata_and_entry_symlinks_are_rejected(self):
        real = self.root / "alternate-package.json"
        real.write_bytes(self.package.read_bytes())
        self.package.unlink()
        self.package.symlink_to(real)
        with self.assertRaises(UpdateHostError):
            plugin_version(self.root)
        self.package.unlink()
        self.write(self.valid)
        real_entry = self.root / "alternate-entry.ts"
        real_entry.write_bytes(self.entry.read_bytes())
        self.entry.unlink()
        self.entry.symlink_to(real_entry)
        with self.assertRaises(UpdateHostError):
            plugin_version(self.root)

    def test_missing_entry_is_not_a_valid_installation(self):
        self.entry.unlink()
        with self.assertRaises(UpdateHostError):
            plugin_version(self.root)


if __name__ == "__main__":
    unittest.main()
