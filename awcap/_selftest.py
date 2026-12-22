"""`awcap --self-test`: prove every exit code still fires, on throwaway files.

A checker whose failure path nobody has watched fire is indistinguishable from
one that always passes. Each case below asserts the exit code AND, for a
violation, that the problem is named in the output.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
from pathlib import Path

VALID = """\
awcap: 1
brick: demo
capabilities:
  - id: demo.echo
    surfaces:
      cli: {argv: [demo, echo, "{text}"]}
      python: {module: demo.core, callable: echo}
    input: {text: str, times: "int?"}
    output: {text: str}
    effects: read
    state: live
    checks: [demo.echo.smoke]
"""

LIVE_NO_CHECKS = VALID.replace("checks: [demo.echo.smoke]", "checks: []")
BAD_EFFECTS = VALID.replace("effects: read", "effects: maybe")
BAD_YAML = "awcap: 1\ncapabilities: [unclosed\n"


def _cases(tmp: Path) -> list[tuple[str, list[str], int, str]]:
    def put(rel: str, text: str) -> str:
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return str(p)

    valid = put("good/awcap.yaml", VALID)
    live = put("live/awcap.yaml", LIVE_NO_CHECKS)
    eff = put("eff.awcap.yaml", BAD_EFFECTS)
    bad_yaml = put("yaml/awcap.yaml", BAD_YAML)
    (tmp / "empty").mkdir()
    out_ok = str(tmp / "index.json")
    out_bad = str(tmp / "index-bad.json")
    return [
        ("valid descriptor", ["check", valid], 0, "VALID"),
        ("live without checks", ["check", live], 1, "requires a non-empty checks"),
        ("unknown effects", ["check", eff], 1, "effects"),
        ("missing file", ["check", str(tmp / "nope.yaml")], 2, "UNREADABLE"),
        ("not YAML", ["check", bad_yaml], 2, "UNREADABLE"),
        ("--all on an empty dir", ["check", "--all", str(tmp / "empty")], 2, "empty"),
        ("--all on a valid tree", ["check", "--all", str(tmp / "good")], 0, "1 valid"),
        ("--all with a violation", ["check", "--all", str(tmp)], 1, "invalid"),
        ("index of valid", ["index", "--out", out_ok, valid], 0, "wrote"),
        ("index refuses invalid", ["index", "--out", out_bad, valid, live], 1, "NOT written"),
    ]


def run(out=None) -> int:
    from awcap.cli import main

    out = out or sys.stdout
    failures = 0
    with tempfile.TemporaryDirectory(prefix="awcap-selftest-") as d:
        tmp = Path(d)
        for name, argv, want, needle in _cases(tmp):
            buf = io.StringIO()
            got = main(argv, out=buf)
            text = buf.getvalue()
            ok = got == want and needle in text
            failures += 0 if ok else 1
            print(f"  {'ok' if ok else 'FAIL'}  {name}: exit {got} (want {want})", file=out)
            if not ok:
                print("    " + text.replace("\n", "\n    "), file=out)
        idx = tmp / "index.json"
        written = idx.exists() and json.loads(idx.read_text(encoding="utf-8"))
        ok = bool(written) and written.get("capability_count") == 1
        failures += 0 if ok else 1
        print(f"  {'ok' if ok else 'FAIL'}  index content: one capability", file=out)
        ok = not (tmp / "index-bad.json").exists()
        failures += 0 if ok else 1
        print(f"  {'ok' if ok else 'FAIL'}  refused index left no file", file=out)
    print("awcap self-test: " + ("PASS" if not failures else f"{failures} FAILED"), file=out)
    return 0 if not failures else 1
