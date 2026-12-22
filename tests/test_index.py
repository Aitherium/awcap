"""`awcap index`: one merged JSON, refused whole on any bad input."""
from __future__ import annotations

import io
import json

from awcap._selftest import BAD_YAML, LIVE_NO_CHECKS, VALID
from awcap.cli import main


def run(argv):
    buf = io.StringIO()
    rc = main(argv, out=buf)
    return rc, buf.getvalue()


def write(tmp_path, rel, text):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_index_merges_valid_descriptors(tmp_path):
    a = write(tmp_path, "a/awcap.yaml", VALID)
    b = write(tmp_path, "b/awcap.yaml", VALID.replace("brick: demo", "brick: zeta"))
    out = tmp_path / "index.json"
    rc, text = run(["index", "--out", str(out), b, a])
    assert rc == 0, text
    idx = json.loads(out.read_text(encoding="utf-8"))
    assert list(idx["bricks"]) == ["demo", "zeta"]
    assert idx["capability_count"] == 2
    cap = idx["bricks"]["demo"]["capabilities"][0]
    assert cap["input_schema"]["required"] == ["text"]
    first = out.read_bytes()
    run(["index", "--out", str(out), b, a])
    assert out.read_bytes() == first  # deterministic


def test_index_refuses_invalid_input(tmp_path):
    a = write(tmp_path, "a/awcap.yaml", VALID)
    b = write(tmp_path, "b/awcap.yaml", LIVE_NO_CHECKS.replace("brick: demo", "brick: b"))
    out = tmp_path / "index.json"
    rc, text = run(["index", "--out", str(out), a, b])
    assert rc == 1 and "NOT written" in text
    assert not out.exists()


def test_index_refuses_duplicate_brick(tmp_path):
    a = write(tmp_path, "a/awcap.yaml", VALID)
    b = write(tmp_path, "b/awcap.yaml", VALID)
    rc, text = run(["index", "--out", str(tmp_path / "i.json"), a, b])
    assert rc == 1 and "described twice" in text


def test_index_unreadable_exits_2(tmp_path):
    a = write(tmp_path, "a/awcap.yaml", VALID)
    b = write(tmp_path, "b/awcap.yaml", BAD_YAML)
    rc, _ = run(["index", "--out", str(tmp_path / "i.json"), a, b])
    assert rc == 2


def test_index_no_files_exits_2(tmp_path):
    rc, _ = run(["index", "--out", str(tmp_path / "i.json")])
    assert rc == 2
