"""`awcap scaffold` on a tiny fake brick: console script + functions + MCP list."""
from __future__ import annotations

import io
import os
import stat
import sys

import pytest
import yaml
from awcap.cli import main
from awcap.descriptor import validate
from awcap.scaffold import guess_effects, parse_positionals, parse_subcommands

PKG = "awcapfakebrick"

INIT = '''
def store(key: str, value: str, ttl: int = 0) -> dict:
    """Store a value."""
    return {"key": key}


def list_items(limit: int = 10) -> list:
    return []


def _private():
    return None
'''

CLI = '''
import argparse


def main(argv=None):
    ap = argparse.ArgumentParser(prog="awcapfakebrick")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("store")
    s.add_argument("key")
    s.add_argument("value")
    s.add_argument("--ttl", type=int, default=0)
    sub.add_parser("status")
    ap.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

MCP = 'TOOLS = [{"name": "awcapfakebrick_store"}, {"name": "awcapfakebrick_recall"}]\n'


@pytest.fixture
def fake_brick(tmp_path, monkeypatch):
    src = tmp_path / "src"
    pkg = src / PKG
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(INIT, encoding="utf-8")
    (pkg / "cli.py").write_text(CLI, encoding="utf-8")
    (pkg / "mcp_server.py").write_text(MCP, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if sys.platform == "win32":
        script = bindir / f"{PKG}.cmd"
        script.write_text(f'@"{sys.executable}" -m {PKG}.cli %*\r\n', encoding="utf-8")
    else:
        script = bindir / PKG
        script.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m {PKG}.cli "$@"\n',
                          encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("PYTHONPATH", str(src) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.syspath_prepend(str(src))
    yield tmp_path
    for name in [m for m in sys.modules if m == PKG or m.startswith(PKG + ".")]:
        del sys.modules[name]


def test_scaffold_fake_package_is_all_planned(fake_brick):
    out = fake_brick / "awcap.yaml"
    buf = io.StringIO()
    rc = main(["scaffold", PKG, "--out", str(out)], out=buf)
    assert rc == 0, buf.getvalue()
    doc = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert validate(doc) == []
    caps = {c["id"]: c for c in doc["capabilities"]}
    assert all(c["state"] == "planned" and c["checks"] == [] for c in caps.values())
    # One capability reached three ways: CLI subcommand, function, MCP tool.
    store = caps["store"]
    assert store["surfaces"]["cli"]["argv"] == [PKG, "store", "{key}", "{value}"]
    assert store["surfaces"]["python"] == {"module": PKG, "callable": "store"}
    assert store["surfaces"]["mcp"] == {"tool": f"{PKG}_store"}
    assert store["effects"] == "write"
    assert caps["status"]["effects"] == "read"
    assert caps["list_items"]["input"] == {"limit": "int?"}
    assert caps["recall"]["surfaces"] == {"mcp": {"tool": f"{PKG}_recall"}}
    assert "_private" not in caps
    # and the result checks clean through the CLI
    assert main(["check", str(out)], out=io.StringIO()) == 0


def test_scaffold_refuses_overwrite(fake_brick):
    out = fake_brick / "awcap.yaml"
    out.write_text("keep me", encoding="utf-8")
    assert main(["scaffold", PKG, "--out", str(out)], out=io.StringIO()) == 2
    assert out.read_text(encoding="utf-8") == "keep me"


def test_scaffold_not_installed_exits_2(tmp_path):
    buf = io.StringIO()
    rc = main(["scaffold", "awcap_no_such_brick_xyz", "--out", str(tmp_path / "a.yaml")],
              out=buf)
    assert rc == 2
    assert not (tmp_path / "a.yaml").exists()


def test_help_parsers():
    argparse_help = "usage: x [-h] {run,mcp,doctor} ...\n\npositional arguments:\n"
    assert parse_subcommands(argparse_help) == ["run", "mcp", "doctor"]
    click_help = "Usage: x [OPTIONS] COMMAND\n\nCommands:\n  serve  Run it\n  stop   Stop\n"
    assert parse_subcommands(click_help) == ["serve", "stop"]
    usage = "usage: x run [-h] [--rounds N] QUESTION [FILES ...]\n"
    assert parse_positionals(usage, "run") == ["question"]
    assert guess_effects("list_things") == "read"
    assert guess_effects("delete") == "write"
