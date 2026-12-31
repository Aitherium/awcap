"""Load, validate and compile an `awcap.yaml` capability descriptor.

A descriptor names each capability a brick offers once, and says how to reach it
from every surface (CLI, Python, MCP, relay) with one argument shape and one
result shape. This module is the single place those rules live; the CLI, the
index and the scaffolder all go through it.

Exit contract shared by every caller: 0 valid, 1 invalid (every problem named),
2 could not read the file at all. A file that cannot be read is never a pass.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

#: Format version this release understands.
FORMAT = 1

EFFECTS = ("read", "write", "spend", "irreversible")
STATES = ("live", "planned", "retired")
SURFACES = ("cli", "python", "mcp", "relay")
CAP_KEYS = {"id", "surfaces", "input", "output", "effects", "state", "checks", "summary"}
SURFACE_KEYS = {
    "cli": {"argv"},
    "python": {"module", "callable"},
    "mcp": {"tool"},
    "relay": {"channel", "kind"},
}

#: Scalar type names and the JSON Schema each compiles to.
SCALARS: dict[str, dict] = {
    "str": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "bool": {"type": "boolean"},
    "list": {"type": "array"},
    "dict": {"type": "object"},
    "any": {},
}

_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
_BRICK = re.compile(r"^[a-z][a-z0-9_-]*$")
_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_LIST_OF = re.compile(r"^list\[(.+)\]$")


class UnreadableError(Exception):
    """The file could not be read or parsed. Callers map this to exit 2."""


@dataclass
class Result:
    """The verdict on one descriptor."""

    path: str
    doc: dict | None = None
    problems: list[str] = field(default_factory=list)
    unreadable: str | None = None

    @property
    def exit_code(self) -> int:
        if self.unreadable is not None:
            return 2
        return 1 if self.problems else 0

    def as_dict(self) -> dict:
        caps = []
        if self.doc and not self.problems:
            caps = [compile_capability(c) for c in self.doc.get("capabilities", [])]
        return {
            "path": self.path,
            "valid": self.exit_code == 0,
            "exit": self.exit_code,
            "unreadable": self.unreadable,
            "problems": list(self.problems),
            "brick": (self.doc or {}).get("brick"),
            "capabilities": caps,
        }


def load(path: str | Path) -> Any:
    """Read a descriptor as YAML. Raises UnreadableError for anything that is not
    a readable YAML document (missing, a directory, not UTF-8, bad syntax)."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UnreadableError(f"cannot read {p}: {exc}") from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise UnreadableError(f"not YAML: {p}: {exc}") from exc


def type_schema(spec: Any) -> tuple[dict | None, bool, str | None]:
    """Compile one type name to (schema, required, problem).

    Grammar: a scalar from SCALARS, `list[T]` for a typed list, and a trailing `?`
    for an optional field.
    """
    if not isinstance(spec, str) or not spec.strip():
        return None, True, f"type must be a non-empty string, got {spec!r}"
    s = spec.strip()
    required = True
    if s.endswith("?"):
        required, s = False, s[:-1].strip()
    if s in SCALARS:
        return dict(SCALARS[s]), required, None
    m = _LIST_OF.match(s)
    if m:
        inner, _, problem = type_schema(m.group(1))
        if problem or inner is None:
            return None, required, f"bad list item type in {spec!r}"
        if m.group(1).strip().endswith("?"):
            return None, required, f"a list item cannot be optional: {spec!r}"
        return {"type": "array", "items": inner}, required, None
    known = ", ".join(sorted(SCALARS))
    return None, required, f"unknown type {spec!r} (known: {known}, list[T], T?)"


def object_schema(fields: dict | None) -> dict:
    """JSON Schema for an input/output mapping. Assumes it already validated."""
    props: dict[str, dict] = {}
    required: list[str] = []
    for name, spec in (fields or {}).items():
        schema, req, _ = type_schema(spec)
        props[str(name)] = schema if schema is not None else {}
        if req:
            required.append(str(name))
    out: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": props,
        "additionalProperties": False,
    }
    if required:
        out["required"] = required
    return out


def compile_capability(cap: dict) -> dict:
    """One capability with its input/output compiled to JSON Schema."""
    return {
        "id": cap["id"],
        "summary": cap.get("summary", ""),
        "surfaces": cap.get("surfaces") or {},
        "effects": cap["effects"],
        "state": cap["state"],
        "checks": list(cap.get("checks") or []),
        "input_schema": object_schema(cap.get("input")),
        "output_schema": object_schema(cap.get("output")),
    }


def _fields(where: str, value: Any, problems: list[str]) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, dict):
        problems.append(f"{where}: must be a mapping of name: type")
        return set()
    names = set()
    for name, spec in value.items():
        if not isinstance(name, str) or not _FIELD.match(name):
            problems.append(f"{where}: field name {name!r} is not an identifier")
            continue
        names.add(name)
        _, _, problem = type_schema(spec)
        if problem:
            problems.append(f"{where}.{name}: {problem}")
    return names


def _surfaces(where: str, value: Any, inputs: set[str], problems: list[str]) -> None:
    if not isinstance(value, dict) or not value:
        problems.append(f"{where}: needs at least one of {', '.join(SURFACES)}")
        return
    for name, body in value.items():
        w = f"{where}.{name}"
        if name not in SURFACE_KEYS:
            problems.append(f"{w}: unknown surface (known: {', '.join(SURFACES)})")
            continue
        if not isinstance(body, dict):
            problems.append(f"{w}: must be a mapping")
            continue
        for extra in sorted(set(body) - SURFACE_KEYS[name]):
            problems.append(f"{w}: unknown key {extra!r}")
        for key in sorted(SURFACE_KEYS[name]):
            if key not in body:
                problems.append(f"{w}: missing {key!r}")
        if name == "cli" and "argv" in body:
            argv = body["argv"]
            if not isinstance(argv, list) or not argv or not all(
                isinstance(a, str) and a.strip() for a in argv
            ):
                problems.append(f"{w}.argv: must be a non-empty list of strings")
                continue
            for arg in argv:
                stripped = _PLACEHOLDER.sub("", arg)
                if "{" in stripped or "}" in stripped:
                    problems.append(f"{w}.argv: unmatched brace in {arg!r}")
                for ph in _PLACEHOLDER.findall(arg):
                    if ph not in inputs:
                        problems.append(
                            f"{w}.argv: placeholder {{{ph}}} is not a declared input"
                        )
        if name == "python":
            for key in ("module", "callable"):
                v = body.get(key)
                if key in body and (not isinstance(v, str) or not _DOTTED.match(v)):
                    problems.append(f"{w}.{key}: {v!r} is not a dotted Python name")
        if name in ("mcp", "relay"):
            for key in SURFACE_KEYS[name]:
                v = body.get(key)
                if key in body and (not isinstance(v, str) or not v.strip()):
                    problems.append(f"{w}.{key}: must be a non-empty string")


def _capability(i: int, cap: Any, seen: set[str], problems: list[str]) -> None:
    where = f"capabilities[{i}]"
    if not isinstance(cap, dict):
        problems.append(f"{where}: must be a mapping")
        return
    cid = cap.get("id")
    if not isinstance(cid, str) or not _ID.match(cid):
        problems.append(f"{where}.id: {cid!r} must match {_ID.pattern}")
    else:
        where = f"capability {cid}"
        if cid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(cid)
    for extra in sorted(set(cap) - CAP_KEYS):
        problems.append(f"{where}: unknown key {extra!r}")
    inputs = _fields(f"{where}.input", cap.get("input"), problems)
    _fields(f"{where}.output", cap.get("output"), problems)
    _surfaces(f"{where}.surfaces", cap.get("surfaces"), inputs, problems)
    effects = cap.get("effects")
    if effects not in EFFECTS:
        problems.append(f"{where}.effects: {effects!r} is not one of {'|'.join(EFFECTS)}")
    state = cap.get("state")
    if state not in STATES:
        problems.append(f"{where}.state: {state!r} is not one of {'|'.join(STATES)}")
    checks = cap.get("checks", [])
    if checks is None:
        checks = []
    if not isinstance(checks, list) or not all(isinstance(c, str) and c.strip() for c in checks):
        problems.append(f"{where}.checks: must be a list of non-empty check ids")
        checks = []
    if state == "live" and not checks:
        problems.append(
            f"{where}: state live requires a non-empty checks list "
            "(a live claim nothing can falsify is not live)"
        )
    if "summary" in cap and not isinstance(cap["summary"], str):
        problems.append(f"{where}.summary: must be a string")


def validate(doc: Any) -> list[str]:
    """Every problem in a parsed descriptor; an empty list means valid."""
    problems: list[str] = []
    if not isinstance(doc, dict):
        return [f"descriptor must be a mapping, got {type(doc).__name__}"]
    awcap_ver = doc.get("awcap")
    if isinstance(awcap_ver, bool) or awcap_ver != FORMAT:
        problems.append(f"awcap: must be {FORMAT}, got {awcap_ver!r}")
    brick = doc.get("brick")
    if not isinstance(brick, str) or not _BRICK.match(brick):
        problems.append(f"brick: {brick!r} must match {_BRICK.pattern}")
    caps = doc.get("capabilities")
    if not isinstance(caps, list) or not caps:
        problems.append("capabilities: must be a non-empty list")
        return problems
    seen: set[str] = set()
    for i, cap in enumerate(caps):
        _capability(i, cap, seen, problems)
    return problems


def capability_to_mcp_tool(cap: dict[str, Any]) -> dict[str, Any] | None:
    """Project one compiled (or raw) capability with an mcp surface to an MCP tool dict."""
    surfaces = cap.get("surfaces") or {}
    mcp = surfaces.get("mcp")
    if not isinstance(mcp, dict) or not isinstance(mcp.get("tool"), str) or not mcp["tool"].strip():
        return None
    schema = cap.get("input_schema")
    if not isinstance(schema, dict):
        compiled = compile_capability(cap)
        schema = compiled["input_schema"]
    return {
        "name": mcp["tool"],
        "description": str(cap.get("summary") or cap.get("id") or ""),
        "inputSchema": schema,
    }


def check_file(path: str | Path) -> Result:
    """Validate one descriptor file. Never raises for a bad file."""
    res = Result(path=str(path))
    try:
        doc = load(path)
    except UnreadableError as exc:
        res.unreadable = str(exc)
        return res
    res.doc = doc if isinstance(doc, dict) else None
    res.problems = validate(doc)
    return res


#: Directory names never worth walking.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".tox", "dist", "build"}


def find_descriptors(root: str | Path) -> list[Path]:
    """Every `awcap.yaml` (or `*.awcap.yaml`) under root, sorted."""
    found: list[Path] = []
    base = Path(root)
    stack = [base]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if e.name not in SKIP_DIRS and not e.is_symlink():
                    stack.append(e)
            elif e.name == "awcap.yaml" or e.name.endswith(".awcap.yaml"):
                found.append(e)
    return sorted(found)
