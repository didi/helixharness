import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install_cli
from workflow_plugins import editor_service


SCRIPTS = Path(__file__).resolve().parents[1]


class TerminalLauncherTest(unittest.TestCase):
    def test_wsl_opens_windows_browser_with_the_complete_url(self):
        url = "http://127.0.0.1:7863/#token=test&project=%2Ftmp%2Ftest"
        bridge = "/mnt/c/Windows/System32/rundll32.exe"
        with (
            patch.dict(os.environ, clear=True),
            patch.object(sys, "platform", "linux"),
            patch.object(editor_service.platform, "release", return_value="6.6.87-microsoft-standard-WSL2"),
            patch.object(editor_service.shutil, "which", return_value=bridge),
            patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run,
            patch.object(editor_service.webbrowser, "open") as browser,
        ):
            self.assertTrue(editor_service.open_in_browser(url))
            self.assertEqual(run.call_args.args[0], [bridge, "url.dll,FileProtocolHandler", url])
            browser.assert_not_called()

    def test_explicit_browser_and_native_platform_use_webbrowser(self):
        url = "http://127.0.0.1:7863/"
        cases = [("linux", "microsoft", {"BROWSER": "alternate-browser"}),
                 ("linux", "generic", {}), ("win32", "microsoft", {})]
        for system, release, environment in cases:
            with (
                self.subTest(system=system, release=release, environment=environment),
                patch.dict(os.environ, environment, clear=True),
                patch.object(sys, "platform", system),
                patch.object(editor_service.platform, "release", return_value=release),
                patch.object(editor_service.shutil, "which") as find,
                patch.object(editor_service.webbrowser, "open", return_value=True) as browser,
            ):
                self.assertTrue(editor_service.open_in_browser(url))
                find.assert_not_called()
                browser.assert_called_once_with(url)

    def test_failed_wsl_bridge_falls_back_to_webbrowser(self):
        url = "http://127.0.0.1:7863/"
        with (
            patch.dict(os.environ, clear=True),
            patch.object(sys, "platform", "linux"),
            patch.object(editor_service.platform, "release", return_value="microsoft"),
            patch.object(editor_service.shutil, "which", return_value="/path/rundll32.exe"),
            patch.object(subprocess, "run", side_effect=OSError),
            patch.object(editor_service.webbrowser, "open", return_value=False) as browser,
        ):
            self.assertFalse(editor_service.open_in_browser(url))
            browser.assert_called_once_with(url)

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
