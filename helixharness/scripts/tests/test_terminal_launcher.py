import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install_cli


SCRIPTS = Path(__file__).resolve().parents[1]


class TerminalLauncherTest(unittest.TestCase):
    def test_platform_default_directories(self):
        with tempfile.TemporaryDirectory() as root, patch.object(Path, "home", return_value=Path(root)):
            home = Path(root)
            for platform in ("darwin", "linux"):
                with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                    self.assertEqual(install_cli.default_bin_dir(), home / ".local" / "bin")
            with patch.object(sys, "platform", "win32"):
                redirected = home / "redirected local data"
                with patch.dict(os.environ, {"LOCALAPPDATA": str(redirected)}):
                    self.assertEqual(install_cli.default_bin_dir(), redirected / "HelixHarness" / "bin")
                with patch.dict(os.environ, clear=True):
                    self.assertEqual(install_cli.default_bin_dir(), home / "AppData/Local/HelixHarness/bin")

    def test_install_reinstall_and_preserve_an_unrelated_command(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "user bin"
            installer = [sys.executable, str(SCRIPTS / "install_cli.py"), "--bin-dir", str(directory)]
            for _ in range(2):
                subprocess.run(installer, capture_output=True, check=True)
            command = directory / ("helix.cmd" if os.name == "nt" else "helix")
            help_result = subprocess.run([str(command), "workflow", "--help"], cwd=root,
                                         text=True, capture_output=True, check=True)
            self.assertIn("helix workflow", help_result.stdout)
            command.write_bytes(b"unrelated command")
            self.assertNotEqual(subprocess.run(installer, capture_output=True).returncode, 0)
            self.assertEqual(command.read_bytes(), b"unrelated command")
