from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

import telemetry_consent
import telemetry_consent_state


class NormalizedRemoteConsistencyTest(unittest.TestCase):
    def test_writer_and_reader_agree_on_remote_forms(self) -> None:
        remotes = [
            "ssh://git@git.example.com:2222/team/repo.git",
            "ssh://git@git.example.com/team/repo.git",
            "ssh://git@git.example.com:22/team/repo.git",
            "https://git.example.com:8443/team/repo.git",
            "https://git.example.com:443/team/repo.git",
            "git://git.example.com:9419/team/repo.git",
            "git@git.example.com:team/repo.git",
            "ssh://git@git.example.com:notaport/team/repo.git",
            "ssh://git@[2001:db8::1]:2222/team/repo.git",
            "ssh://git@[2001:db8::1:2222]/team/repo.git",
            "ssh://git@[2001:db8::1]/team/repo.git",
            "git@[2001:db8::1]:team/repo.git",
        ]
        for remote in remotes:
            with self.subTest(remote=remote):
                self.assertEqual(
                    telemetry_consent._normalized_remote(remote),
                    telemetry_consent_state._normalized_remote(remote),
                )

    def test_non_default_port_is_part_of_the_identity(self) -> None:
        self.assertEqual(
            "remote:git.example.com:2222/team/repo",
            telemetry_consent_state._normalized_remote(
                "ssh://git@git.example.com:2222/team/repo.git"
            ),
        )

    def test_ipv6_literal_keeps_brackets(self) -> None:
        self.assertEqual(
            "remote:[2001:db8::1]:2222/team/repo",
            telemetry_consent_state._normalized_remote(
                "ssh://git@[2001:db8::1]:2222/team/repo.git"
            ),
        )
        self.assertEqual(
            "remote:[2001:db8::1:2222]/team/repo",
            telemetry_consent_state._normalized_remote(
                "ssh://git@[2001:db8::1:2222]/team/repo.git"
            ),
        )


class Ipv6ConsentIsolationTest(unittest.TestCase):
    def _repo(self, root: Path, name: str, remote: str) -> Path:
        repo = root / name
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "remote", "add", "origin", remote],
            check=True,
        )
        return repo

    def test_grant_for_ipv6_host_does_not_cover_port_variant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "consent.json"
            port_variant = self._repo(
                root, "a", "ssh://git@[2001:db8::1]:2222/team/repo.git"
            )
            host_variant = self._repo(
                root, "b", "ssh://git@[2001:db8::1:2222]/team/repo.git"
            )

            telemetry_consent.set_mode(
                host_variant,
                "cursor",
                cache,
                "project",
                "enabled",
                consent_source="explicit-command",
                user_confirmed=True,
            )

            self.assertEqual(
                "enabled",
                telemetry_consent_state.resolve_for_platform(
                    host_variant, "cursor", cache
                )["effective_mode"],
            )
            self.assertEqual(
                "disabled",
                telemetry_consent_state.resolve_for_platform(
                    port_variant, "cursor", cache
                )["effective_mode"],
            )


if __name__ == "__main__":
    unittest.main()
