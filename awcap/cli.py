"""awcap command line.

    awcap check FILE              validate one descriptor; print surfaces + schemas
    awcap check --all DIR         validate every awcap.yaml under DIR
    awcap index --out FILE F...   merge descriptors into one JSON index
    awcap scaffold BRICK          draft a descriptor for an installed brick
    awcap doctor                  what is installed around awcap
    awcap --self-test             prove each exit code still fires

Exit codes everywhere: 0 clean, 1 violation (each problem named), 2 could not
judge (unreadable input, nothing found). Silence is never a 0.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from awcap import __version__
from awcap.descriptor import Result, check_file, compile_capability, find_descriptors

_SURFACE_ORDER = ("cli", "python", "mcp", "relay")


def _surface_text(name: str, body: dict | None) -> str:
    if not body:
        return "-"
    if name == "cli":
        return " ".join(body.get("argv", []))
    if name == "python":
        return f"{body.get('module')}:{body.get('callable')}"
    if name == "mcp":
        return str(body.get("tool"))
    return f"{body.get('channel')} (kind {body.get('kind')})"


def _schema_line(schema: dict) -> str:
    slim = {k: v for k, v in schema.items() if k != "$schema"}
    return json.dumps(slim, sort_keys=True, separators=(",", ":"))


def _print_problems(res: Result, out) -> None:
    if res.unreadable is not None:
        print(f"UNREADABLE: {res.unreadable}", file=out)
        return
    print(f"INVALID: {len(res.problems)} problem(s) in {res.path}", file=out)
    for p in res.problems:
        print(f"  x {p}", file=out)


def cmd_check(args, out) -> int:
    if args.all:
        return cmd_check_all(Path(args.target), args, out)
    res = check_file(args.target)
    if args.json:
        print(json.dumps(res.as_dict(), indent=2, sort_keys=True), file=out)
        return res.exit_code
    if res.exit_code:
        _print_problems(res, out)
        return res.exit_code
    doc = res.doc or {}
    caps = doc["capabilities"]
    print(f"awcap check: {res.path}", file=out)
    print(f"brick: {doc['brick']} ({len(caps)} capabilities)", file=out)
    for cap in caps:
        c = compile_capability(cap)
        checks = ", ".join(c["checks"]) or "none"
        print(f"\n  {c['id']}  [{c['state']}, {c['effects']}]  checks: {checks}", file=out)
        for s in _SURFACE_ORDER:
            print(f"    {s + ':':8} {_surface_text(s, c['surfaces'].get(s))}", file=out)
        print(f"    input:   {_schema_line(c['input_schema'])}", file=out)
        print(f"    output:  {_schema_line(c['output_schema'])}", file=out)
    print("\nVALID", file=out)
    return 0


def cmd_check_all(root: Path, args, out) -> int:
    if not root.is_dir():
        print(f"COULD NOT JUDGE: {root} is not a directory", file=out)
        return 2
    files = find_descriptors(root)
    if not files:
        print(f"COULD NOT JUDGE: no awcap.yaml under {root} -- empty is not a pass", file=out)
        return 2
    results = [check_file(f) for f in files]
    if args.json:
        print(json.dumps([r.as_dict() for r in results], indent=2, sort_keys=True), file=out)
    else:
        for r in results:
            mark = {0: "ok", 1: "x ", 2: "? "}[r.exit_code]
            print(f"{mark} {r.path}", file=out)
            if r.exit_code:
                for p in r.problems or [r.unreadable or ""]:
                    print(f"     {p}", file=out)
    bad = sum(1 for r in results if r.exit_code == 1)
    dead = sum(1 for r in results if r.exit_code == 2)
    if not args.json:
        print(f"{len(results)} descriptor(s): {len(results) - bad - dead} valid, "
              f"{bad} invalid, {dead} unreadable", file=out)
    if bad:
        return 1
    return 2 if dead else 0


def cmd_index(args, out) -> int:
    from awcap.index import build_index, write_index

    if not args.files:
        print("COULD NOT JUDGE: no descriptor files given", file=out)
        return 2
    index, results, problems = build_index(args.files)
    for r in results:
        if r.exit_code:
            _print_problems(r, out)
    for p in problems:
        print(f"  x {p}", file=out)
    if index is None:
        worst = max([r.exit_code for r in results] + [1 if problems else 0])
        print(f"index NOT written to {args.out}", file=out)
        return 1 if (problems or worst == 1) else 2
    write_index(index, args.out)
    print(f"wrote {args.out}: {len(index['bricks'])} brick(s), "
          f"{index['capability_count']} capability(ies)", file=out)
    return 0


def cmd_scaffold(args, out) -> int:
    from awcap.scaffold import render, scaffold, self_check

    rep = scaffold(args.brick)
    for n in rep.notes:
        print(f"note: {n}", file=sys.stderr)
    if rep.descriptor is None:
        print(f"COULD NOT SCAFFOLD {args.brick}", file=out)
        return 2
    text = render(rep)
    problems = self_check(text)
    if problems:
        print("scaffold produced an invalid descriptor (a bug in awcap):", file=out)
        for p in problems:
            print(f"  x {p}", file=out)
        return 1
    if args.out == "-":
        out.write(text)
        return 0
    dest = Path(args.out)
    if dest.exists() and not args.force:
        print(f"refusing to overwrite {dest} (pass --force)", file=out)
        return 2
    dest.write_text(text, encoding="utf-8")
    n = len(rep.descriptor["capabilities"])
    print(f"wrote {dest}: {n} capability(ies), all planned", file=out)
    return 0


def cmd_doctor(_args, out) -> int:
    from awcap import _doctor

    return _doctor.report(out)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="awcap", description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", action="version", version=f"awcap {__version__}")
    ap.add_argument("--self-test", action="store_true", help="prove each exit code fires")
    sub = ap.add_subparsers(dest="cmd")

    c = sub.add_parser("check", help="validate a descriptor (or --all DIR)")
    c.add_argument("target", help="descriptor file, or a directory with --all")
    c.add_argument("--all", action="store_true", help="walk TARGET for awcap.yaml files")
    c.add_argument("--json", action="store_true", help="machine-readable output")

    i = sub.add_parser("index", help="merge descriptors into one JSON index")
    i.add_argument("--out", required=True, help="index file to write")
    i.add_argument("files", nargs="*", help="descriptor files")

    s = sub.add_parser("scaffold", help="draft a descriptor for an installed brick")
    s.add_argument("brick", help="installed package / console script name")
    s.add_argument("--out", default="awcap.yaml", help="file to write, or - for stdout")
    s.add_argument("--force", action="store_true", help="overwrite an existing file")

    sub.add_parser("doctor", help="what is installed around awcap")
    return ap


def main(argv: list[str] | None = None, out=None) -> int:
    out = out or sys.stdout
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.self_test:
        from awcap._selftest import run

        return run(out)
    handlers = {"check": cmd_check, "index": cmd_index, "scaffold": cmd_scaffold,
                "doctor": cmd_doctor}
    if args.cmd not in handlers:
        ap.print_help(out)
        return 2
    return handlers[args.cmd](args, out)


if __name__ == "__main__":
    raise SystemExit(main())
