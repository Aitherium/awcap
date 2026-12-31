"""Write a first-draft descriptor for an installed brick by looking at it.

Three sources, all local and cheap:
  1. the console script's `--help` (argparse `{a,b,c}` or a click `Commands:`
     section) and each subcommand's own `--help` for its positional arguments;
  2. the package's public functions, via importlib + inspect;
  3. a static MCP tool list, when the package exposes one as a module constant
     (`TOOLS` / `TOOL_NAMES` in `<pkg>.mcp_server`, `<pkg>.mcp_tools`, `<pkg>.mcp`).
     Anything that would need a running server is skipped and said so.

Every capability is written at `state: planned` with no checks. Scaffolding
never claims live: only a check that can fail earns that.
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import pkgutil
import re
import shutil
import subprocess
import sys
import typing
from dataclasses import dataclass, field

import yaml

from awcap.descriptor import validate

HELP_TIMEOUT_S = 15
MAX_SUBCOMMANDS = 60
MAX_CALLABLES = 200

#: Verbs whose capability only looks. Everything else is guessed `write`; a
#: human reviews effects before anything is promoted.
READ_VERBS = (
    "list", "show", "get", "status", "check", "doctor", "search", "find", "recall",
    "read", "query", "version", "help", "describe", "info", "inspect", "verify",
    "validate", "explain", "diff", "stats", "health", "load", "parse", "compile",
    "render", "index", "scan", "peek", "ls", "cat", "where", "which", "whoami",
)

_SKIP_SUBMODULES = {"cli", "_doctor", "__main__", "_selftest", "tests", "conftest"}
_MCP_MODULES = ("mcp_server", "mcp_tools", "mcp")


@dataclass
class Draft:
    """A capability being assembled from one or more sources."""

    id: str
    surfaces: dict = field(default_factory=dict)
    input: dict = field(default_factory=dict)


@dataclass
class Report:
    brick: str
    descriptor: dict | None = None
    notes: list[str] = field(default_factory=list)


def norm(name: str) -> str:
    out = re.sub(r"[^a-z0-9_.-]+", "_", name.strip().lower()).strip("_.-")
    return out or "cap"


def guess_effects(name: str) -> str:
    head = re.split(r"[_.\-]", name.lower(), maxsplit=1)[0]
    return "read" if head in READ_VERBS else "write"


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def run_help(argv: list[str]) -> str | None:
    """stdout+stderr of `argv --help`, or None when it cannot run."""
    try:
        cp = subprocess.run(
            [*argv, "--help"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=HELP_TIMEOUT_S, creationflags=_no_window(),
            stdin=subprocess.DEVNULL, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (cp.stdout or "") + (cp.stderr or "")


def parse_subcommands(help_text: str) -> list[str]:
    """Subcommand names from argparse (`{a,b}`) or click (`Commands:`) help."""
    for m in re.finditer(r"\{([A-Za-z0-9_][A-Za-z0-9_,\-]*)\}", help_text):
        names = [n for n in m.group(1).split(",") if n]
        if len(names) > 1 or "positional" in help_text:
            return names[:MAX_SUBCOMMANDS]
    out: list[str] = []
    in_cmds = False
    for line in help_text.splitlines():
        if re.match(r"^\s*(Commands|Subcommands)\s*:\s*$", line):
            in_cmds = True
            continue
        if in_cmds:
            if not line.strip():
                if out:
                    break
                continue
            m = re.match(r"^\s{1,8}([A-Za-z0-9][A-Za-z0-9_\-]*)(\s|$)", line)
            if m:
                out.append(m.group(1))
            elif not line.startswith(" "):
                break
    return out[:MAX_SUBCOMMANDS]


def parse_positionals(help_text: str, sub: str) -> list[str]:
    """Positional argument names from a subcommand's usage line."""
    lines = help_text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.lower().startswith("usage:")), None)
    if start is None:
        return []
    usage = []
    for ln in lines[start:]:
        if usage and not ln.strip():
            break
        usage.append(ln.strip())
    text = " ".join(usage)
    m = re.search(rf"(?:^|\s){re.escape(sub)}(?:\s|$)", text)
    text = text[m.end():] if m is not None else ""
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\[[^\[\]]*\]", " ", text)
        text = re.sub(r"\{[^{}]*\}", " ", text)
    names: list[str] = []
    for tok in text.split():
        tok = tok.strip(".")
        if not tok or tok.startswith("-") or tok.upper() in ("OPTIONS", "ARGS", "..."):
            continue
        name = re.sub(r"[^a-z0-9_]+", "_", tok.lower()).strip("_")
        if name and name[0].isalpha() and name not in names:
            names.append(name)
    return names


def _unwrap_ann(ann: typing.Any) -> tuple[str, bool]:
    """Return (awcap_type, allows_none) for a runtime or string annotation."""
    import types

    if ann is inspect.Parameter.empty or ann is typing.Any:
        return "any", False
    if isinstance(ann, str):
        a = ann.replace(" ", "")
        allows_none = False
        for opt_prefix in ("Optional[", "typing.Optional["):
            if a.startswith(opt_prefix) and a.endswith("]"):
                allows_none = True
                a = a[len(opt_prefix):-1]
                break
        else:
            for union_prefix in ("Union[", "typing.Union["):
                if a.startswith(union_prefix) and a.endswith("]"):
                    parts = [p for p in a[len(union_prefix):-1].split(",") if p]
                    if "None" in parts:
                        allows_none = True
                        parts = [p for p in parts if p != "None"]
                    if len(parts) == 1:
                        a = parts[0]
                    break
            else:
                if "|" in a:
                    parts = [p for p in a.split("|") if p]
                    if "None" in parts:
                        allows_none = True
                        parts = [p for p in parts if p != "None"]
                    if len(parts) == 1:
                        a = parts[0]
        if a in ("str", "int", "float", "bool", "list", "dict"):
            return a, allows_none
        if a.startswith("list[") and a.endswith("]"):
            inner_t, _ = _unwrap_ann(a[5:-1])
            return (f"list[{inner_t}]" if inner_t != "any" else "list"), allows_none
        if a.startswith("dict["):
            return "dict", allows_none
        if a in ("Path", "pathlib.Path"):
            return "str", allows_none
        return "any", allows_none

    origin = typing.get_origin(ann)
    args = typing.get_args(ann)
    union_types = (typing.Union, getattr(types, "UnionType", object()))
    if origin in union_types:
        non_none = [t for t in args if t is not type(None)]
        allows_none = len(non_none) < len(args)
        if len(non_none) == 1:
            inner_t, inner_none = _unwrap_ann(non_none[0])
            return inner_t, allows_none or inner_none
        return "any", allows_none
    if origin is list and len(args) == 1:
        inner_t, _ = _unwrap_ann(args[0])
        return (f"list[{inner_t}]" if inner_t != "any" else "list"), False
    mapping = {str: "str", int: "int", float: "float", bool: "bool",
               list: "list", dict: "dict", tuple: "list"}
    if (origin or ann) in mapping:
        return mapping[origin or ann], False
    if getattr(ann, "__name__", "") in ("Path", "PurePath"):
        return "str", False
    return "any", False


def _type_of(param: inspect.Parameter, hints: dict) -> str:
    ann = hints.get(param.name, param.annotation)
    base, allows_none = _unwrap_ann(ann)
    optional = param.default is not inspect.Parameter.empty or allows_none
    return f"{base}?" if optional else base


def _signature_input(fn) -> dict:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return {}
    try:
        hints = typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001 - unresolvable hints fall back to raw annotations
        hints = {}
    out = {}
    for p in sig.parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or p.name in ("self", "cls"):
            continue
        out[p.name] = _type_of(p, hints)
    return out


def _import(name: str, notes: list[str]):
    try:
        return importlib.import_module(name)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - a broken submodule is a note
        notes.append(f"python: could not import {name}: {type(exc).__name__}: {exc}")
        return None


def python_callables(pkg: str, notes: list[str]) -> list[tuple[str, str, object]]:
    """(name, module, function) for each public function the package defines."""
    root = _import(pkg, notes)
    if root is None:
        return []
    modules = [root]
    for info in pkgutil.iter_modules(getattr(root, "__path__", []) or []):
        if info.name.startswith("_") or info.name in _SKIP_SUBMODULES:
            continue
        if info.name in _MCP_MODULES:
            continue
        mod = _import(f"{pkg}.{info.name}", notes)
        if mod is not None:
            modules.append(mod)
    out: list[tuple[str, str, object]] = []
    seen: set[int] = set()
    for mod in modules:
        names = getattr(mod, "__all__", None) or [n for n in dir(mod) if not n.startswith("_")]
        for name in names:
            obj = getattr(mod, name, None)
            if not inspect.isfunction(obj) or id(obj) in seen:
                continue
            if not getattr(obj, "__module__", "").startswith(pkg):
                continue
            if obj.__name__.startswith("_"):
                continue
            seen.add(id(obj))
            out.append((obj.__name__, obj.__module__, obj))
            if len(out) >= MAX_CALLABLES:
                notes.append(f"python: stopped at {MAX_CALLABLES} callables")
                return out
    return out


def mcp_tools(pkg: str, notes: list[str]) -> list[str]:
    """Tool names from a static module constant; never starts a server."""
    for sub in _MCP_MODULES:
        modname = f"{pkg}.{sub}"
        try:
            spec = importlib.util.find_spec(modname)
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            continue
        mod = _import(modname, notes)
        if mod is None:
            notes.append("mcp: skipped (its module needs dependencies that are not installed)")
            return []
        for attr in ("TOOLS", "TOOL_NAMES"):
            val = getattr(mod, attr, None)
            if isinstance(val, (list, tuple)):
                names = []
                for t in val:
                    n = t if isinstance(t, str) else (t.get("name") if isinstance(t, dict)
                                                       else getattr(t, "name", None))
                    if isinstance(n, str) and n:
                        names.append(n)
                return names
        notes.append(f"mcp: skipped ({modname} has no static TOOLS list; listing needs a server)")
        return []
    notes.append("mcp: none found")
    return []


def scaffold(brick: str) -> Report:
    """Introspect an installed brick into a draft descriptor (all `planned`)."""
    rep = Report(brick=brick)
    drafts: dict[str, Draft] = {}

    def draft(name: str) -> Draft:
        key = norm(name)
        if key not in drafts:
            drafts[key] = Draft(id=key)
        return drafts[key]

    try:
        installed = importlib.util.find_spec(brick) is not None
    except (ImportError, ValueError):
        installed = False
    script = shutil.which(brick)
    if not installed and not script:
        rep.notes.append(f"{brick} is not installed (no importable package, no console script)")
        return rep

    if script:
        top = run_help([script])
        subs = parse_subcommands(top or "")
        if not subs:
            rep.notes.append(f"cli: `{brick} --help` listed no subcommands")
        for sub in subs:
            if sub in ("help",):
                continue
            pos = parse_positionals(run_help([script, sub]) or "", sub)
            d = draft(sub)
            d.surfaces["cli"] = {"argv": [brick, sub, *[f"{{{p}}}" for p in pos]]}
            for p in pos:
                d.input.setdefault(p, "str")
    else:
        rep.notes.append("cli: no console script on PATH")

    if installed:
        for name, module, fn in python_callables(brick, rep.notes):
            d = draft(name)
            if "python" in d.surfaces:
                continue
            d.surfaces["python"] = {"module": module, "callable": name}
            sig_in = _signature_input(fn)
            if "cli" not in d.surfaces:
                d.input.update(sig_in)
        for tool in mcp_tools(brick, rep.notes):
            short = tool[len(brick) + 1:] if tool.startswith(f"{brick}_") else tool
            draft(short).surfaces["mcp"] = {"tool": tool}

    if not drafts:
        rep.notes.append("nothing to describe: no subcommand, function or tool found")
        return rep

    caps = []
    for d in sorted(drafts.values(), key=lambda x: x.id):
        caps.append({
            "id": d.id,
            "surfaces": d.surfaces,
            "input": d.input,
            "output": {},
            "effects": guess_effects(d.id),
            "state": "planned",
            "checks": [],
        })
    rep.descriptor = {"awcap": 1, "brick": brick, "capabilities": caps}
    return rep


HEADER = (
    "# Scaffolded by `awcap scaffold {brick}` -- a DRAFT.\n"
    "# Every capability is `planned`: promote one to `live` only after adding a\n"
    "# check id that can fail. `effects` and `output` are guesses -- review them.\n"
)


def render(rep: Report) -> str:
    body = yaml.safe_dump(rep.descriptor, sort_keys=False, default_flow_style=None,
                          allow_unicode=True, width=100)
    return HEADER.format(brick=rep.brick) + body


def self_check(text: str) -> list[str]:
    """Scaffold output must pass the same validator it will face later."""
    return validate(yaml.safe_load(text))
