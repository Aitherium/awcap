"""awcap's own descriptor is valid, and every check it names really exists."""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import yaml
from awcap.descriptor import check_file

ROOT = Path(__file__).resolve().parents[1]


def _doc() -> dict:
    return yaml.safe_load((ROOT / "awcap.yaml").read_text(encoding="utf-8"))


def test_own_descriptor_is_valid():
    res = check_file(ROOT / "awcap.yaml")
    assert res.exit_code == 0, res.problems or res.unreadable


def test_every_live_check_names_a_real_test():
    live = [c for c in _doc()["capabilities"] if c["state"] == "live"]
    assert live, "awcap describes no live capability"
    missing = []
    for cap in live:
        for check in cap["checks"]:
            rel, _, func = check.partition("::")
            path = ROOT / rel
            if not path.is_file():
                missing.append(check)
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
            if func not in names:
                missing.append(check)
    assert not missing, f"checks that name no test: {missing}"


def test_python_surfaces_resolve():
    for cap in _doc()["capabilities"]:
        py = cap["surfaces"].get("python")
        if py:
            mod = importlib.import_module(py["module"])
            assert callable(getattr(mod, py["callable"])), cap["id"]
