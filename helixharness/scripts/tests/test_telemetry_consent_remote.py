from __future__ import annotations

import unittest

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


if __name__ == "__main__":
    unittest.main()
