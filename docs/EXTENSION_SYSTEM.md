# Extension system

## Format

```
my-extension/
  extension.json   manifest
  main.py          def register(api): ...
  test_main.py     pytest tests using jarvis_ext.TestAPI (required)
  README.md
```

`extension.json` fields: `id` (lowercase-dashes), `name`, `description`, `version` (semver), `author`, `category`
(`ai-tool, voice, computer-control, research, files, developer, monitoring, automation, dashboard-widget,
integration, agent`), `permissions`, `entry`, `dependencies {python, extensions}`,
`compatibility {jarvis, python, os}`, `tools [{name, description}]`, `install`, `security`.

## SDK (`evolution/sdk/jarvis_ext.py`)

Extensions use **only** the `api` object:

```python
def register(api):
    @api.tool("uptime_report", "Report uptime and load", risk="safe")
    def uptime_report(args):
        return api.system_snapshot()
    api.agent("key", "Name", "Description", system_prompt="…", tools=["uptime_report"], memory_access=False)
```

Capabilities and the permission each needs:

| Method | Permission |
|---|---|
| `http_get` (public addresses only; private/local networks blocked) | `network` |
| `notify` | `notify` |
| `memory_search` / `memory_add` | `memory.read` / `memory.write` |
| `read_file`, `list_dir` / `write_file` (allowed folders; overwritten files go to the recycle bin) | `files.read` / `files.write` |
| `system_snapshot` | `system.read` |
| `run_command` (through the approval-gated `run_command` tool) | `shell` |
| `ask_ai` | `ai` |
| `speak` | `speak` |
| `call_tool` (admin, update, install, delete and phone tools are blocked) | `tools.invoke` |
| `storage_get` / `storage_set` (private JSON storage) | none |

**Sensitive** permissions: `shell, network, files.write, memory.write, tools.invoke`. Tools of an extension holding
one are at least `moderate` (remote callers need approval).

## Validation (every install and update)

syntax → dependencies → **security scan** (AST: forbidden imports such as `subprocess`, `socket`, `ctypes`, `pickle`
and JARVIS internals; forbidden calls such as `eval`, `exec`, `__import__`, `os.remove`; introspection escapes; network
libraries only with `network`, `open` only with `files.read`) → permissions → compatibility → **API probe** (loads the
extension in the sandbox, checks declared tools) → **unit tests** (sandboxed, no network) → performance budget.
Any failure blocks installation and is recorded.

## Lifecycle

* **Install**: integrity hash (SHA-256 over the file tree), dependency resolution (library extensions, topological
  order, cycle detection), validation, approval, copy to `~/.local/share/jarvis-core/extensions/<id>/<version>/`,
  load into the orchestrator (name collisions with core tools are rejected), capability discovery, history.
* **Update**: same pipeline; the previous version is kept. A load failure after install rolls back automatically.
* **Rollback**: back to the previous version. **Disable/enable**: re-enabling checks integrity and applies the install
  approval rules. **Remove**: unload, refuse if other extensions depend on it, files kept for restore.
* **Integrity monitor** (hourly): files changed since installation → extension disabled and owner alerted.

## Marketplace

* **Trusted library**: `extensions/library/` in this repository (reviewed in git). Ships with `system-uptime`
  (read-only) and `website-monitor` (`network`, `notify`).
* **External repositories** (desktop-only setting, https): an index JSON `{"extensions": [{id, name, version,
  description, category, permissions, compatibility, url, sha256}]}`. Entries without `sha256` + `url` are refused.
  Downloads go to quarantine, the archive hash must match, unsafe paths and links in tar files are rejected, then
  full validation runs. External code always needs approval at the desktop. **Nothing is ever trusted automatically.**
