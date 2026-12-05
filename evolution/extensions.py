"""Extension system: manifest, validation, installation, versions, rollback, marketplace.

Locations
  extensions/library/<id>/            trusted local library (ships with JARVIS, reviewed in git)
  <data>/workspaces/<task>/<id>/      generated / in-development extensions (isolated)
  <data>/quarantine/<id>-<ver>/       downloaded from external repositories (untrusted)
  <data>/extensions/<id>/<version>/   installed versions (previous kept for rollback)
  <data>/extension-data/<id>/         per-extension private storage

Nothing is ever trusted automatically: every install runs integrity hashing, the full
validation suite (sandboxed) and requires approval according to its permissions and
the autonomy policy.
"""
from __future__ import annotations

import contextvars
import hashlib
import importlib.util
import ipaddress
import json
import re
import shutil
import socket
import sys
import tarfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from core.config import ROOT_DIR, VERSION, settings
from core.events import bus
from core.orchestration.registry import Tool, registry
from database.db import db, now
from evolution import history, testing
from security.auth import Principal, SYSTEM

sys.path.insert(0, str(ROOT_DIR / "evolution" / "sdk"))
from jarvis_ext import BaseAPI, PermissionDenied  # noqa: E402

LIBRARY = ROOT_DIR / "extensions" / "library"
INSTALL_DIR = settings.data_dir / "extensions"
QUARANTINE = settings.data_dir / "quarantine"
EXT_DATA = settings.data_dir / "extension-data"
for _d in (INSTALL_DIR, QUARANTINE, EXT_DATA):
    _d.mkdir(parents=True, exist_ok=True)

REQUIRED_FIELDS = ("id", "name", "description", "version", "author", "category", "permissions", "entry")
CATEGORIES = ["ai-tool", "voice", "computer-control", "research", "files", "developer", "monitoring",
              "automation", "dashboard-widget", "integration", "agent"]
ID_RE = re.compile(r"^[a-z][a-z0-9-]{2,40}$")
_current_principal: contextvars.ContextVar[Principal] = contextvars.ContextVar("ext_principal", default=SYSTEM)
agent_profiles: dict[str, dict] = {}   # agent key -> {system_prompt, tools, memory_access, extension}
_loaded: dict[str, dict] = {}          # ext id -> {"tools": [...], "agents": [...]}
BLOCKED_TOOLS_FOR_EXTENSIONS = {"install_extension", "remove_extension", "update_extension", "rollback_extension",
                                "apply_update", "propose_self_upgrade", "prepare_upgrade", "service_control",
                                "install_software", "apply_diagnostic_fix", "delete_permanently", "phone_call"}


# ===================================================================== manifest & integrity
def load_manifest(folder: Path) -> dict:
    f = folder / "extension.json"
    if not f.exists():
        raise ValueError(f"No extension.json in {folder}")
    m = json.loads(f.read_text())
    missing = [k for k in REQUIRED_FIELDS if k not in m]
    if missing:
        raise ValueError(f"Manifest missing fields: {', '.join(missing)}")
    if not ID_RE.match(m["id"]):
        raise ValueError("Extension id must be lowercase letters, digits and dashes (3-41 chars)")
    if m["category"] not in CATEGORIES:
        raise ValueError(f"Unknown category '{m['category']}' (one of {', '.join(CATEGORIES)})")
    if not (folder / m["entry"]).is_file():
        raise ValueError(f"Entry file {m['entry']} not found")
    m.setdefault("dependencies", {"python": [], "extensions": []})
    m.setdefault("compatibility", {"jarvis": f">={VERSION}", "python": ">=3.11", "os": "linux"})
    m.setdefault("tools", [])
    return m


def tree_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith(".pyc"):
            h.update(str(p.relative_to(folder)).encode())
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def max_risk(*risks: str) -> str:
    order = ["safe", "moderate", "dangerous"]
    return max(risks, key=lambda r: order.index(r) if r in order else 2)


def install_risk(manifest: dict) -> tuple[str, str]:
    """Risk of *installing* an extension (decides approval) – honours autonomy policy, never bypasses security."""
    from evolution.autonomy import policy
    sensitive = [p for p in manifest.get("permissions", []) if p in testing.SENSITIVE_PERMISSIONS]
    if sensitive:
        return "dangerous", f"Extension requests sensitive permissions ({', '.join(sensitive)}) – owner approval required."
    if policy()["auto_install_low_risk"]:
        return "moderate", "Low-risk extension; autonomy mode 3 allows installation after successful validation."
    return "dangerous", "Installing software requires owner approval (autonomy mode does not allow auto-install)."


# ===================================================================== runtime API (real implementation)
class RuntimeAPI(BaseAPI):
    def __init__(self, ext_id: str, permissions: list[str]):
        super().__init__(permissions, ext_id)
        self.data_dir = EXT_DATA / ext_id
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def log(self, message: str) -> None:
        import logging
        logging.getLogger(f"jarvis.ext.{self.ext_id}").info(message)

    def http_get(self, url, params=None, timeout=15):
        self.require("network")
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Only http(s) URLs are allowed")
        for info in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise PermissionDenied("Extensions may not access local/private network addresses")
        t0 = time.time()
        r = httpx.get(url, params=params, timeout=min(timeout, 30), follow_redirects=False,
                      headers={"User-Agent": f"JARVIS-extension/{self.ext_id}"})
        try:
            j = r.json()
        except ValueError:
            j = None
        return {"status": r.status_code, "text": r.text[:200000], "json": j, "elapsed_ms": int((time.time() - t0) * 1000),
                "headers": dict(r.headers)}

    def notify(self, title, body="", level="info"):
        self.require("notify")
        from backend.services.notifications import notify
        return notify(title, body, level if level in ("info", "warning") else "info", category=f"ext:{self.ext_id}")

    def memory_search(self, query):
        self.require("memory.read")
        from memory import store
        return store.search(query, limit=30)

    def memory_add(self, content, kind="fact"):
        self.require("memory.write")
        from memory import store
        return store.add(content, kind, source=f"ext:{self.ext_id}")

    def read_file(self, path):
        self.require("files.read")
        from core.computer_control import files
        return files.read_document(path)["text"]

    def list_dir(self, path):
        self.require("files.read")
        from core.computer_control import files
        return files.list_dir(path)["items"]

    def write_file(self, path, content):
        self.require("files.write")
        from core.computer_control import files
        p = files.resolve(path)
        if p.exists():
            files.recycle(str(p))  # keep previous content recoverable
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        files._record("write", None, p)
        return {"written": str(p), "bytes": len(content)}

    def system_snapshot(self):
        self.require("system.read")
        from core.monitoring.monitor import snapshot
        return snapshot()

    def run_command(self, command):
        self.require("shell")
        return registry.execute("run_command", {"command": command}, _current_principal.get())

    def ask_ai(self, prompt):
        self.require("ai")
        from core.intelligence.engine import complete
        return complete(prompt, purpose=f"ext:{self.ext_id}")

    def speak(self, text):
        self.require("speak")
        from voice.fish_audio import speak_anywhere
        return speak_anywhere(text)

    def call_tool(self, name, args=None):
        self.require("tools.invoke")
        if name in BLOCKED_TOOLS_FOR_EXTENSIONS or name.startswith(("evolution_", "ext_admin")):
            raise PermissionDenied(f"Extensions may not invoke '{name}'")
        return registry.execute(name, args or {}, _current_principal.get())

    def _store(self) -> Path:
        return self.data_dir / "storage.json"

    def storage_get(self, key, default=None):
        f = self._store()
        return json.loads(f.read_text()).get(key, default) if f.exists() else default

    def storage_set(self, key, value):
        f = self._store()
        d = json.loads(f.read_text()) if f.exists() else {}
        d[key] = value
        f.write_text(json.dumps(d))


# ===================================================================== loading into the orchestrator
def _import_entry(ext_id: str, folder: Path, entry: str):
    mod_name = f"jarvis_extension_{ext_id.replace('-', '_')}_{int(time.time() * 1000)}"
    spec = importlib.util.spec_from_file_location(mod_name, folder / entry)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(folder))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(folder))
    return mod


def load(ext: dict) -> dict:
    """Register an installed extension's tools/agents with the central orchestrator."""
    manifest = json.loads(ext["manifest"]) if isinstance(ext["manifest"], str) else ext["manifest"]
    perms = json.loads(ext["permissions_granted"] or "[]") if isinstance(ext.get("permissions_granted"), str) else ext.get("permissions_granted") or []
    folder = Path(ext["path"])
    unload(ext["id"])
    api = RuntimeAPI(ext["id"], perms)
    mod = _import_entry(ext["id"], folder, manifest["entry"])
    mod.register(api)
    agent_key = None
    for a in api.agents:
        agent_key = a["key"]
        if agent_key in registry.agents and agent_key not in {p for p, v in agent_profiles.items() if v["extension"] == ext["id"]}:
            if not any(t.startswith("ext") for t in registry.agents[agent_key].tools):
                raise ValueError(f"Agent key '{agent_key}' collides with a core agent")
        registry.agent(agent_key, a["name"], a["description"])
        agent_profiles[agent_key] = {**a, "extension": ext["id"], "version": ext["version"]}
    default_agent = agent_key or f"ext:{ext['id']}"
    if default_agent not in registry.agents:
        registry.agent(default_agent, manifest["name"], manifest["description"])
    perm_floor = "moderate" if set(perms) & testing.SENSITIVE_PERMISSIONS else "safe"
    tools = []
    for name, t in api.tools.items():
        if name in registry.tools and not registry.tools[name].extension:
            raise ValueError(f"Tool '{name}' collides with a core JARVIS tool")
        handler = t["handler"]
        params = {"type": "object", "properties": {}, **(t["parameters"] or {})}

        def wrapped(args, ctx, _h=handler):
            token = _current_principal.set(ctx.principal)
            try:
                return _h(args)
            finally:
                _current_principal.reset(token)
        tool = Tool(name=name, agent=default_agent, description=t["description"], parameters=params,
                    handler=wrapped, risk=max_risk(t["risk"], perm_floor), extension=ext["id"])
        registry.tools[name] = tool
        if name not in registry.agents[default_agent].tools:
            registry.agents[default_agent].tools.append(name)
        tools.append(name)
    for a in api.agents:  # agent may also use existing core tools it was granted
        for tname in a["tools"]:
            if tname in registry.tools and tname not in registry.agents[a["key"]].tools:
                registry.agents[a["key"]].tools.append(tname)
    _loaded[ext["id"]] = {"tools": tools, "agents": [a["key"] for a in api.agents] or [default_agent]}
    bus.publish("evolution.extension", {"id": ext["id"], "action": "loaded", "tools": tools})
    return _loaded[ext["id"]]


def unload(ext_id: str) -> None:
    info = _loaded.pop(ext_id, None)
    if not info:
        return
    for t in info["tools"]:
        tool = registry.tools.get(t)
        if tool and tool.extension == ext_id:
            del registry.tools[t]
    for key in info["agents"]:
        prof = agent_profiles.get(key)
        if (prof and prof["extension"] == ext_id) or key == f"ext:{ext_id}":
            agent_profiles.pop(key, None)
            registry.agents.pop(key, None)
        elif key in registry.agents:
            registry.agents[key].tools = [t for t in registry.agents[key].tools if t not in info["tools"]]


def load_all() -> dict:
    loaded, errors = [], {}
    for ext in db.query("SELECT * FROM extensions WHERE status='installed' AND enabled=1"):
        try:
            load(ext)
            loaded.append(ext["id"])
        except Exception as exc:
            errors[ext["id"]] = f"{type(exc).__name__}: {exc}"
            db.execute("UPDATE extensions SET status='error', updated_at=? WHERE id=?", (now(), ext["id"]))
            history.record("bug", f"Extension {ext['id']} failed to load", {"error": str(exc)}, ref=ext["id"], outcome="error")
    return {"loaded": loaded, "errors": errors}


# ===================================================================== install / update / remove / rollback
def _resolve_dependencies(manifest: dict, seen: set | None = None) -> list[str]:
    """Return library extensions that must be installed first (topological order)."""
    seen = seen or set()
    order = []
    for dep in manifest.get("dependencies", {}).get("extensions", []):
        if dep in seen:
            raise ValueError(f"Circular extension dependency involving '{dep}'")
        if db.one("SELECT 1 FROM extensions WHERE id=? AND status='installed'", (dep,)):
            continue
        lib = LIBRARY / dep
        if not lib.exists():
            raise ValueError(f"Dependency '{dep}' is not installed and not in the trusted library")
        order += _resolve_dependencies(load_manifest(lib), seen | {dep}) + [dep]
    return order


def install_from_folder(folder: Path, source: str, principal: Principal = SYSTEM,
                        expected_sha256: str | None = None, skip_validation_run: dict | None = None) -> dict:
    folder = Path(folder)
    manifest = load_manifest(folder)
    digest = tree_hash(folder)
    if expected_sha256 and digest != expected_sha256:
        raise ValueError(f"Integrity check failed: expected {expected_sha256[:16]}…, got {digest[:16]}…")
    for dep in _resolve_dependencies(manifest):
        install_from_folder(LIBRARY / dep, "library", principal)
    validation = skip_validation_run or testing.validate_extension(folder, manifest)
    if not validation["passed"]:
        history.record("failed_change", f"Install of {manifest['id']} {manifest['version']} blocked by failed validation",
                       {"failed": validation["failed"]}, ref=manifest["id"], outcome="blocked")
        return {"ok": False, "installed": False, "error": "Validation failed – not installed", "validation": validation}
    existing = db.one("SELECT * FROM extensions WHERE id=?", (manifest["id"],))
    dest = INSTALL_DIR / manifest["id"] / manifest["version"]
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(folder, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
    row = {"name": manifest["name"], "version": manifest["version"], "category": manifest["category"],
           "author": manifest["author"], "status": "installed", "enabled": 1, "path": str(dest),
           "manifest": json.dumps(manifest), "sha256": digest, "permissions_granted": json.dumps(manifest["permissions"]),
           "source": source, "last_test_run": validation["run_id"], "updated_at": now()}
    if existing:
        prev_ok = existing["status"] in ("installed", "disabled") and existing["version"] != manifest["version"]
        db.execute("UPDATE extensions SET " + ", ".join(f"{k}=?" for k in row) + ", previous_version=?, previous_path=? WHERE id=?",
                   [*row.values(), existing["version"] if prev_ok else existing["previous_version"],
                    existing["path"] if prev_ok else existing["previous_path"], manifest["id"]])
        kind = "extension_updated"
    else:
        db.insert("extensions", id=manifest["id"], installed_at=now(), **row)
        kind = "extension_installed"
    ext = db.one("SELECT * FROM extensions WHERE id=?", (manifest["id"],))
    try:
        loaded = load(ext)
    except Exception as exc:  # load failure → automatic rollback
        history.record("failed_change", f"{manifest['id']} {manifest['version']} failed to load after install",
                       {"error": str(exc)}, ref=manifest["id"], outcome="rolled_back")
        if existing and existing["version"] != manifest["version"]:
            rollback(manifest["id"])
        else:
            db.execute("UPDATE extensions SET status='error' WHERE id=?", (manifest["id"],))
        return {"ok": False, "error": f"Load failed, rolled back: {exc}"}
    from evolution.capabilities import discover
    discover()
    history.record(kind, f"{manifest['name']} {manifest['version']} ({source})",
                   {"permissions": manifest["permissions"], "tools": loaded["tools"], "sha256": digest,
                    "by": principal.username, "via": principal.client}, ref=manifest["id"], outcome="installed")
    if manifest["category"] == "agent":
        history.record("agent_created", f"Agent from {manifest['id']} activated", {"agents": loaded["agents"]},
                       ref=manifest["id"], outcome="active")
    bus.publish("evolution.extension", {"id": manifest["id"], "action": "installed", "version": manifest["version"]})
    return {"ok": True, "installed": manifest["id"], "version": manifest["version"], "tools": loaded["tools"],
            "agents": loaded["agents"], "sha256": digest, "validation_run": validation["run_id"]}


def remove(ext_id: str, principal: Principal = SYSTEM) -> dict:
    ext = db.one("SELECT * FROM extensions WHERE id=?", (ext_id,))
    if not ext or ext["status"] == "removed":
        raise KeyError(f"Extension '{ext_id}' is not installed")
    dependants = [r["id"] for r in db.query("SELECT id, manifest FROM extensions WHERE status='installed'")
                  if ext_id in json.loads(r["manifest"]).get("dependencies", {}).get("extensions", [])]
    if dependants:
        raise ValueError(f"Cannot remove: required by {', '.join(dependants)}")
    unload(ext_id)
    db.execute("UPDATE extensions SET status='removed', enabled=0, updated_at=? WHERE id=?", (now(), ext_id))
    from evolution.capabilities import discover
    discover()
    history.record("extension_removed", f"{ext['name']} {ext['version']} removed", {"by": principal.username},
                   ref=ext_id, outcome="removed")
    bus.publish("evolution.extension", {"id": ext_id, "action": "removed"})
    return {"removed": ext_id, "files_kept_at": ext["path"], "note": "Files are kept so the extension can be restored."}


def set_enabled(ext_id: str, enabled: bool) -> dict:
    ext = db.one("SELECT * FROM extensions WHERE id=?", (ext_id,))
    if not ext:
        raise KeyError(ext_id)
    db.execute("UPDATE extensions SET enabled=?, status=?, updated_at=? WHERE id=?",
               (int(enabled), "installed" if enabled else "disabled", now(), ext_id))
    if enabled:
        load(db.one("SELECT * FROM extensions WHERE id=?", (ext_id,)))
    else:
        unload(ext_id)
    from evolution.capabilities import discover
    discover()
    return {"id": ext_id, "enabled": enabled}


def rollback(ext_id: str) -> dict:
    ext = db.one("SELECT * FROM extensions WHERE id=?", (ext_id,))
    if not ext or not ext["previous_version"] or not ext["previous_path"] or not Path(ext["previous_path"]).exists():
        raise ValueError("No previous version available to roll back to")
    prev_manifest = load_manifest(Path(ext["previous_path"]))
    db.execute("UPDATE extensions SET version=?, path=?, manifest=?, previous_version=?, previous_path=?, status='installed', "
               "enabled=1, sha256=?, permissions_granted=?, updated_at=? WHERE id=?",
               (ext["previous_version"], ext["previous_path"], json.dumps(prev_manifest), ext["version"], ext["path"],
                tree_hash(Path(ext["previous_path"])), json.dumps(prev_manifest["permissions"]), now(), ext_id))
    load(db.one("SELECT * FROM extensions WHERE id=?", (ext_id,)))
    from evolution.capabilities import discover
    discover()
    history.record("extension_rollback", f"{ext_id} rolled back {ext['version']} → {ext['previous_version']}",
                   ref=ext_id, outcome="rolled_back")
    return {"id": ext_id, "now": ext["previous_version"], "was": ext["version"]}


def installed() -> list[dict]:
    rows = db.query("SELECT * FROM extensions ORDER BY updated_at DESC")
    for r in rows:
        r["manifest"] = json.loads(r["manifest"])
        r["permissions_granted"] = json.loads(r["permissions_granted"] or "[]")
        r["loaded"] = r["id"] in _loaded
        r["integrity_ok"] = Path(r["path"]).exists() and tree_hash(Path(r["path"])) == r["sha256"]
    return rows


# ===================================================================== marketplace
def library() -> list[dict]:
    out = []
    for f in sorted(LIBRARY.glob("*/extension.json")) if LIBRARY.exists() else []:
        try:
            m = load_manifest(f.parent)
            out.append({**m, "source": "library", "trusted": True, "sha256": tree_hash(f.parent)})
        except ValueError as exc:
            out.append({"id": f.parent.name, "error": str(exc), "source": "library"})
    return out


def repositories() -> list[str]:
    from backend.services import kv
    return kv.get("extension_repositories", []) or []


def _fetch_index(url: str) -> list[dict]:
    r = httpx.get(url, timeout=20, follow_redirects=True)
    r.raise_for_status()
    data = r.json()
    items = data.get("extensions", data if isinstance(data, list) else [])
    return [{**e, "source": url, "trusted": False} for e in items if isinstance(e, dict) and "id" in e]


def search(query: str = "", category: str | None = None) -> dict:
    inst = {e["id"]: e for e in installed()}
    items, errors = library(), {}
    for repo in repositories():
        try:
            items += _fetch_index(repo)
        except Exception as exc:
            errors[repo] = str(exc)
    q = query.lower()
    out = []
    for e in items:
        if q and q not in (e.get("id", "") + e.get("name", "") + e.get("description", "")).lower():
            continue
        if category and e.get("category") != category:
            continue
        i = inst.get(e["id"])
        e["installed_version"] = i["version"] if i and i["status"] == "installed" else None
        e["update_available"] = bool(i and i["status"] == "installed" and testing._ver(e.get("version", "0")) > testing._ver(i["version"]))
        e["compatible"] = testing.version_satisfies(VERSION, (e.get("compatibility") or {}).get("jarvis", ""))
        e["sensitive_permissions"] = [p for p in e.get("permissions", []) if p in testing.SENSITIVE_PERMISSIONS]
        out.append(e)
    return {"extensions": out, "repository_errors": errors, "categories": CATEGORIES}


def stage_from_marketplace(ext_id: str, source: str = "library") -> tuple[Path, str | None]:
    """Copy (library) or download (repository) an extension into a staging/quarantine folder."""
    if source == "library":
        src = LIBRARY / ext_id
        if not src.exists():
            raise KeyError(f"'{ext_id}' not in the trusted library")
        return src, None
    entry = next((e for e in _fetch_index(source) if e["id"] == ext_id), None)
    if not entry:
        raise KeyError(f"'{ext_id}' not found in {source}")
    if not entry.get("sha256") or not entry.get("url"):
        raise ValueError("Repository entry has no sha256/url – refusing to install unverifiable code")
    qdir = QUARANTINE / f"{ext_id}-{entry.get('version', 'x')}-{int(time.time())}"
    qdir.mkdir(parents=True)
    tarball = qdir / "package.tar.gz"
    with httpx.stream("GET", entry["url"], timeout=60, follow_redirects=True) as r:
        r.raise_for_status()
        with open(tarball, "wb") as fh:
            for chunk in r.iter_bytes():
                fh.write(chunk)
    digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
    if digest != entry["sha256"]:
        raise ValueError(f"Download integrity check failed (sha256 {digest[:16]}… ≠ {entry['sha256'][:16]}…)")
    out = qdir / "src"
    with tarfile.open(tarball) as tf:
        for m in tf.getmembers():
            if m.name.startswith("/") or ".." in Path(m.name).parts or m.issym() or m.islnk():
                raise ValueError(f"Unsafe path in archive: {m.name}")
        tf.extractall(out, filter="data")
    roots = [p.parent for p in out.rglob("extension.json")]
    if len(roots) != 1:
        raise ValueError("Archive must contain exactly one extension.json")
    history.record("analysis", f"Downloaded {ext_id} from {source} into quarantine (hash verified)",
                   {"sha256": digest}, ref=ext_id, outcome="quarantined")
    return roots[0], None
