# awcap — Aither World capabilities

Describe one capability in one file and get the same name, arguments and JSON
back from CLI, Python, MCP and relay.

A tool that ships a CLI, a Python API and an MCP server usually ends up with
three names, three argument shapes and three result formats — and nothing says
which of them still work. `awcap` puts all of that in one `awcap.yaml` next to
the package, validates it, compiles the argument and result shapes to JSON
Schema, and refuses to let a capability call itself `live` unless it names a
check that can fail.

Status: **MVP, not yet published.** No daemon, no network; the only dependency
is PyYAML. Python 3.10+.

## The descriptor

```yaml
awcap: 1
brick: notes                      # the package this describes
capabilities:
  - id: notes.add
    summary: Add a note.
    surfaces:
      cli:    {argv: [notes, add, "{title}", "{body}"]}
      python: {module: notes.store, callable: add}
      mcp:    {tool: notes_add}
      relay:  {channel: "#notes", kind: finding}
    input:  {title: str, body: str, tags: "list[str]?"}
    output: {id: str, created_at: str}
    effects: write                # read | write | spend | irreversible
    state: live                   # live | planned | retired
    checks: [tests/test_add.py::test_add_roundtrip]
```

Rules `awcap check` enforces, each one named when it fails:

- `awcap: 1`, a lowercase `brick`, and a non-empty `capabilities` list.
- Every capability has a unique `id`, at least one surface, and only the keys
  above; each surface carries exactly its own keys.
- Every `{placeholder}` in a CLI `argv` is a declared input.
- Types are `str int float bool list dict any`, `list[T]`, and `T?` for an
  optional field. They compile to JSON Schema (`additionalProperties: false`).
- `effects` and `state` come from the fixed sets above.
- **`state: live` requires a non-empty `checks` list.** A live claim nothing
  can falsify is not live.

Unknown top-level keys are allowed, so a descriptor can sit alongside other
package metadata in the same file.

## Commands

```bash
awcap check awcap.yaml                  # surfaces + compiled schemas; 0/1/2
awcap check --json awcap.yaml           # the same, machine-readable
awcap check --all .                     # every awcap.yaml under a tree
awcap index --out caps.json a/awcap.yaml b/awcap.yaml
awcap scaffold <installed-package>      # draft a descriptor, all `planned`
awcap doctor                            # what is installed around awcap
awcap --self-test                       # prove each exit code fires
```

Exit codes everywhere: **0** clean, **1** a violation (every problem printed),
**2** could not judge — an unreadable file, a directory with no descriptors, a
package that is not installed. An empty directory is never a pass.

`index` validates every input first and writes nothing if any of them is
invalid, unreadable, or describes a brick another file already described: a
partial index reads as complete to whoever consumes it. Output is
deterministic (sorted keys, no timestamps).

## Scaffolding

`awcap scaffold <pkg>` looks at an installed package three ways, all local:

1. its console script's `--help` (argparse or click subcommands) and each
   subcommand's `--help` for positional arguments;
2. its public functions, via `importlib` and `inspect` (types from annotations,
   defaults become optional fields);
3. a static MCP tool list, if a `mcp_server`/`mcp_tools`/`mcp` submodule
   defines `TOOLS` or `TOOL_NAMES`. Anything that would need a running server
   is skipped, and a note says so.

A subcommand, function and tool with the same name merge into one capability
with several surfaces. Every capability is written as `state: planned` with no
checks — scaffolding never claims anything is live. `effects` is guessed from
the verb (`list`, `show`, `status` … are `read`; the rest `write`) and
`output` is left empty: review both before promoting anything.

## Python

```python
from awcap.descriptor import check_file
from awcap.index import build_index

res = check_file("awcap.yaml")
res.exit_code, res.problems, res.as_dict()
```

## License

Apache-2.0.
