"""Stage 4 usability tests: Docker preflight errors, bad projects, progress output."""
from __future__ import annotations

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from transfusion.core import Problem
from transfusion.crate_port import _check_docker_preflight, analyze_crate


class Stage4UsabilityTests(unittest.TestCase):
    def test_docker_cli_missing_gives_helpful_error(self) -> None:
        with patch("transfusion.crate_port.subprocess.run", side_effect=FileNotFoundError("docker")):
            with self.assertRaises(Problem) as ctx:
                _check_docker_preflight("tf-sandbox-clean:latest")
        self.assertIn("Docker CLI not found", str(ctx.exception))
        self.assertIn("docker info", str(ctx.exception))

    def test_docker_daemon_stopped_gives_windows_hint(self) -> None:
        fake = subprocess.CompletedProcess(
            ["docker", "info"], 1, stdout="", stderr="failed to connect to npipe:////./pipe/dockerDesktopLinuxEngine",
        )
        with patch("transfusion.crate_port.subprocess.run", return_value=fake), \
             patch("transfusion.crate_port.os.name", "nt"):
            with self.assertRaises(Problem) as ctx:
                _check_docker_preflight("tf-sandbox-clean:latest")
        self.assertIn("Docker Desktop", str(ctx.exception))
        self.assertIn("docker info", str(ctx.exception))

    def test_missing_sandbox_image_prints_build_command(self) -> None:
        ok_info = subprocess.CompletedProcess(["docker", "info"], 0, stdout="29.10.2\n", stderr="")
        bad_img = subprocess.CompletedProcess(["docker", "image", "inspect"], 1, stdout="", stderr="No such image")
        with patch("transfusion.crate_port.subprocess.run", side_effect=[ok_info, bad_img]):
            with self.assertRaises(Problem) as ctx:
                _check_docker_preflight("tf-custom:1")
        self.assertIn("docker build -f docker/Dockerfile.sandbox -t tf-custom:1 .", str(ctx.exception))

    def test_bad_project_paths_fail_before_docker_check(self) -> None:
        with TemporaryDirectory(prefix="tf-s4-bad-") as tmp:
            missing = Path(tmp) / "nope"
            with self.assertRaises(Problem) as ctx1:
                analyze_crate(missing)
            self.assertIn("not found", str(ctx1.exception))
            empty = Path(tmp) / "empty"
            empty.mkdir()
            with self.assertRaises(Problem) as ctx2:
                analyze_crate(empty)
            self.assertIn("no Cargo.toml", str(ctx2.exception))


if __name__ == "__main__":
    unittest.main()
