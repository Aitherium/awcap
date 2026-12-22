"""The CLI wrapper: self-test, no-command, and the module entry point."""
from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

from awcap.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_self_test_passes():
    buf = io.StringIO()
    assert main(["--self-test"], out=buf) == 0, buf.getvalue()
    assert "PASS" in buf.getvalue()


def test_no_command_is_not_a_pass():
    assert main([], out=io.StringIO()) == 2


def test_module_entry_point_runs():
    cp = subprocess.run(
        [sys.executable, "-m", "awcap", "check", str(ROOT / "awcap.yaml")],
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT),
    )
    assert cp.returncode == 0, cp.stdout + cp.stderr
    assert "brick: awcap" in cp.stdout
