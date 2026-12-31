"""Merge validated descriptors into one JSON index.

The index is generated, never hand-kept: every entry comes from a descriptor that
passed validation in the same run. One invalid or unreadable input refuses the
whole index -- a partial index reads as complete to whoever consumes it.
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path

from awcap import __version__
from awcap.descriptor import Result, check_file, compile_capability


def build_index(paths: list[str | Path]) -> tuple[dict | None, list[Result], list[str]]:
    """(index or None, per-file results, cross-file problems).

    The index is None whenever any input is unreadable or invalid, or two
    descriptors claim the same brick.
    """
    results = [check_file(p) for p in paths]
    problems: list[str] = []
    if not results or any(r.exit_code for r in results):
        return None, results, problems
    bricks: dict[str, dict] = {}
    for r in results:
        doc = r.doc or {}
        brick = doc["brick"]
        if brick in bricks:
            problems.append(
                f"brick {brick!r} is described twice: {bricks[brick]['source']} and {r.path}"
            )
            continue
        bricks[brick] = {
            "source": Path(r.path).as_posix(),
            "capabilities": [compile_capability(c) for c in doc["capabilities"]],
        }
    if problems:
        return None, results, problems
    count = sum(len(b["capabilities"]) for b in bricks.values())
    index = {
        "awcap_index": 1,
        "generated_by": f"awcap {__version__}",
        "bricks": dict(sorted(bricks.items())),
        "capability_count": count,
    }
    return index, results, problems


def write_index(index: dict, out: str | Path) -> None:
    """Write deterministically and atomically (sorted keys, trailing newline)."""
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(index, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
