"""`awcap check`: the verdicts a single file can get, and `--all`."""
from __future__ import annotations

import io
import json

from awcap._selftest import BAD_EFFECTS, BAD_YAML, LIVE_NO_CHECKS, VALID
from awcap.cli import main
from awcap.descriptor import check_file, type_schema


def run(argv):
    buf = io.StringIO()
    rc = main(argv, out=buf)
    return rc, buf.getvalue()


def write(tmp_path, rel, text):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_valid_descriptor_exits_0(tmp_path):
    rc, out = run(["check", write(tmp_path, "awcap.yaml", VALID)])
    assert rc == 0, out
    for surface in ("cli:", "python:", "mcp:", "relay:"):
        assert surface in out
    assert "demo echo {text}" in out
    assert '"required":["text"]' in out  # `times` is optional
    assert "VALID" in out


def test_valid_json_carries_compiled_schema(tmp_path):
    rc, out = run(["check", "--json", write(tmp_path, "awcap.yaml", VALID)])
    assert rc == 0
    doc = json.loads(out)
    schema = doc["capabilities"][0]["input_schema"]
    assert schema["properties"]["times"] == {"type": "integer"}
    assert schema["required"] == ["text"]
    assert schema["additionalProperties"] is False


def test_live_without_checks_exits_1(tmp_path):
    rc, out = run(["check", write(tmp_path, "awcap.yaml", LIVE_NO_CHECKS)])
    assert rc == 1
    assert "state live requires a non-empty checks" in out


def test_unknown_effects_exits_1(tmp_path):
    rc, out = run(["check", write(tmp_path, "awcap.yaml", BAD_EFFECTS)])
    assert rc == 1
    assert "effects: 'maybe'" in out


def test_every_problem_is_named(tmp_path):
    text = (VALID.replace("effects: read", "effects: maybe")
            .replace("state: live", "state: alive")
            .replace('"{text}"', '"{nope}"'))
    res = check_file(write(tmp_path, "awcap.yaml", text))
    joined = "\n".join(res.problems)
    assert res.exit_code == 1
    assert "effects" in joined and "state" in joined and "{nope}" in joined


def test_unknown_keys_and_surfaces_are_violations(tmp_path):
    text = (VALID.replace("python: {module: demo.core, callable: echo}", "grpc: {svc: x}")
            .replace("state: live", "state: live\n    owner: me"))
    res = check_file(write(tmp_path, "awcap.yaml", text))
    joined = "\n".join(res.problems)
    assert "unknown surface" in joined and "unknown key 'owner'" in joined


def test_unreadable_exits_2(tmp_path):
    rc, out = run(["check", str(tmp_path / "missing.yaml")])
    assert rc == 2 and "UNREADABLE" in out
    rc, out = run(["check", write(tmp_path, "bad.yaml", BAD_YAML)])
    assert rc == 2 and "UNREADABLE" in out


def test_non_mapping_is_invalid_not_unreadable(tmp_path):
    rc, out = run(["check", write(tmp_path, "awcap.yaml", "- just\n- a list\n")])
    assert rc == 1 and "must be a mapping" in out


def test_all_empty_dir_exits_2(tmp_path):
    rc, out = run(["check", "--all", str(tmp_path)])
    assert rc == 2 and "empty is not a pass" in out


def test_all_missing_dir_exits_2(tmp_path):
    rc, _ = run(["check", "--all", str(tmp_path / "nope")])
    assert rc == 2


def test_all_mixed_tree_exits_1(tmp_path):
    write(tmp_path, "a/awcap.yaml", VALID)
    write(tmp_path, "b/awcap.yaml", LIVE_NO_CHECKS)
    write(tmp_path, "node_modules/x/awcap.yaml", BAD_YAML)  # skipped directory
    rc, out = run(["check", "--all", str(tmp_path)])
    assert rc == 1
    assert "2 descriptor(s): 1 valid, 1 invalid, 0 unreadable" in out


def test_all_unreadable_only_exits_2(tmp_path):
    write(tmp_path, "a/awcap.yaml", VALID)
    write(tmp_path, "b/awcap.yaml", BAD_YAML)
    rc, _ = run(["check", "--all", str(tmp_path)])
    assert rc == 2


def test_all_clean_tree_exits_0(tmp_path):
    write(tmp_path, "a/awcap.yaml", VALID)
    write(tmp_path, "b/other.awcap.yaml", VALID.replace("brick: demo", "brick: other"))
    rc, out = run(["check", "--all", str(tmp_path)])
    assert rc == 0 and "2 valid" in out


def test_type_grammar():
    assert type_schema("list[int]")[0] == {"type": "array", "items": {"type": "integer"}}
    assert type_schema("str?")[1] is False
    assert type_schema("widget")[2] is not None
    assert type_schema("list[str?]")[2] is not None


def test_bool_awcap_version_rejected(tmp_path):
    text = VALID.replace("awcap: 1", "awcap: true")
    res = check_file(write(tmp_path, "awcap.yaml", text))
    assert res.exit_code == 1
    assert any("awcap:" in p for p in res.problems)


def test_whitespace_checks_argv_and_unmatched_braces_rejected(tmp_path):
    bad_checks = VALID.replace("demo.echo.smoke", '"   "')
    res1 = check_file(write(tmp_path, "c1.yaml", bad_checks))
    assert res1.exit_code == 1
    assert any(".checks:" in p for p in res1.problems)

    bad_argv = VALID.replace('"{text}"', '"{text"')
    res2 = check_file(write(tmp_path, "c2.yaml", bad_argv))
    assert res2.exit_code == 1
    assert any("unmatched brace" in p for p in res2.problems)


def test_capability_to_mcp_tool_projection():
    from awcap.descriptor import capability_to_mcp_tool

    raw_cap = {
        "id": "demo.echo",
        "summary": "Echo text",
        "input": {"text": "str", "times": "int?"},
        "output": {"text": "str"},
        "surfaces": {"mcp": {"tool": "demo_echo"}},
        "effects": "read",
        "state": "live",
        "checks": ["tests/test_echo.py::test_echo"],
    }
    tool = capability_to_mcp_tool(raw_cap)
    assert tool is not None
    assert tool["name"] == "demo_echo"
    assert tool["description"] == "Echo text"
    assert tool["inputSchema"]["required"] == ["text"]
    assert capability_to_mcp_tool({"id": "x", "surfaces": {"cli": {"argv": ["x"]}}}) is None


def test_scaffold_word_boundary_and_optional_types():
    import inspect
    import typing

    from awcap.scaffold import _type_of, parse_positionals

    # Must not match 'run' inside 'runner'
    help_text = "usage: tool runner run [-h] target\n"
    assert parse_positionals(help_text, "run") == ["target"]

    def fn(a: str | None = None, b: list[int] = [], c: typing.Optional[int] = None):  # noqa: B006, UP045
        pass

    sig = inspect.signature(fn)
    assert _type_of(sig.parameters["a"], {}) == "str?"
    assert _type_of(sig.parameters["b"], {}) == "list[int]?"
    assert _type_of(sig.parameters["c"], {}) == "int?"
    assert _type_of(sig.parameters["a"], {"a": "Optional[str]"}) == "str?"


def test_write_index_creates_parents_atomically(tmp_path):
    from awcap.index import write_index

    out = tmp_path / "nested" / "dir" / "index.json"
    write_index({"awcap_index": 1, "bricks": {}}, out)
    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["awcap_index"] == 1
    assert not list(out.parent.glob("*.tmp"))
