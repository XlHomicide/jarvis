"""Project registry, indexing and code analysis for developer mode."""

from __future__ import annotations

import ast
import asyncio
import difflib
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from jarvis.core.db import Database
from jarvis.services.terminal import run_exec

log = logging.getLogger("jarvis.projects")

LANG_BY_EXT = {".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript",
               ".tsx": "typescript", ".jsx": "javascript", ".json": "json", ".yml": "yaml", ".yaml": "yaml",
               ".html": "html", ".css": "css", ".md": "markdown", ".sh": "shell", ".sql": "sql", ".toml": "toml",
               ".ini": "ini", ".cfg": "ini", ".go": "go", ".rs": "rust", ".java": "java", ".c": "c", ".cpp": "cpp",
               ".h": "c", ".txt": "text", ".env.example": "env", ".dockerfile": "docker"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", ".env", "dist", "build", ".mypy_cache",
             ".pytest_cache", ".tox", ".idea", ".vscode", "site-packages", ".next", "coverage", ".ruff_cache", "logs"}
MAX_INDEX_FILES = 20000
MAX_PARSE_BYTES = 1_000_000

IMPORT_TO_PACKAGE = {
    "discord": "py-cord / discord.py", "dotenv": "python-dotenv", "yaml": "PyYAML", "PIL": "Pillow",
    "bs4": "beautifulsoup4", "cv2": "opencv-python", "sklearn": "scikit-learn", "jwt": "PyJWT",
    "Crypto": "pycryptodome", "dateutil": "python-dateutil", "telegram": "python-telegram-bot", "git": "GitPython",
    "magic": "python-magic", "serial": "pyserial", "usb": "pyusb", "nacl": "PyNaCl", "socketio": "python-socketio",
    "engineio": "python-engineio", "multipart": "python-multipart", "attr": "attrs", "googleapiclient":
    "google-api-python-client", "OpenSSL": "pyOpenSSL", "psycopg2": "psycopg2-binary", "MySQLdb": "mysqlclient",
    "aiohttp": "aiohttp", "fitz": "PyMuPDF", "docx": "python-docx", "pptx": "python-pptx", "Levenshtein":
    "python-Levenshtein", "websocket": "websocket-client", "slugify": "python-slugify", "zmq": "pyzmq",
}
PKG_NORMALISE = {"py-cord": "discord", "discord.py": "discord", "discord-py": "discord", "python-dotenv": "dotenv",
                 "pyyaml": "yaml", "pillow": "PIL", "beautifulsoup4": "bs4", "opencv-python": "cv2",
                 "opencv-python-headless": "cv2", "scikit-learn": "sklearn", "pyjwt": "jwt", "pycryptodome": "Crypto",
                 "python-dateutil": "dateutil", "gitpython": "git", "pynacl": "nacl", "psycopg2-binary": "psycopg2",
                 "python-socketio": "socketio", "python-multipart": "multipart", "attrs": "attr",
                 "websocket-client": "websocket", "pymupdf": "fitz", "python-docx": "docx", "nextcord": "nextcord",
                 "disnake": "disnake", "uvicorn[standard]": "uvicorn"}

DISCORD_CMD_RE = re.compile(
    r"@(?P<obj>[\w.]+)\.(?P<kind>slash_command|command|user_command|message_command|hybrid_command|subcommand)\s*\((?P<args>[^)]*)\)"
    r"(?:\s*@[^\n]+)*\s*(?:async\s+)?def\s+(?P<func>\w+)", re.S)


def detect_kind(path: Path) -> str:
    names = set(os.listdir(path)) if path.is_dir() else set()
    kinds = []
    if names & {"pyproject.toml", "requirements.txt", "setup.py", "Pipfile"} or any(n.endswith(".py") for n in names):
        kinds.append("python")
    if "package.json" in names:
        kinds.append("node")
    if names & {"Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml"}:
        kinds.append("docker")
    if "python" in kinds and _looks_like_discord_bot(path):
        kinds.insert(0, "discord-bot")
    return ",".join(kinds) or "generic"


def _looks_like_discord_bot(path: Path) -> bool:
    for req in ("requirements.txt", "pyproject.toml"):
        f = path / req
        if f.exists():
            try:
                t = f.read_text(errors="replace").lower()
            except OSError:
                continue
            if any(x in t for x in ("py-cord", "discord.py", "discord-py", "nextcord", "disnake", "discord ")):
                return True
    for name in ("main.py", "bot.py", "app.py", "run.py", "__main__.py"):
        f = path / name
        if f.exists():
            try:
                t = f.read_text(errors="replace")[:20000]
            except OSError:
                continue
            if re.search(r"^\s*(import|from)\s+(discord|nextcord|disnake)\b", t, re.M):
                return True
    return False


def find_venv(path: Path) -> Path | None:
    for name in (".venv", "venv", "env", ".env"):
        cand = path / name / "bin" / "python"
        if cand.exists():
            return path / name
    return None


def find_entrypoint(path: Path) -> str | None:
    for name in ("main.py", "bot.py", "run.py", "app.py", "start.py", "__main__.py"):
        if (path / name).exists():
            return name
    pj = path / "package.json"
    if pj.exists():
        try:
            data = json.loads(pj.read_text())
            if data.get("scripts", {}).get("start"):
                return "npm start"
            if data.get("main"):
                return data["main"]
        except (ValueError, OSError):
            pass
    return None


class ProjectService:
    def __init__(self, db: Database, file_backup_dir: Path):
        self.db = db
        self.backup_dir = file_backup_dir

    # ---------------------------------------------------------- registry
    def register(self, name: str, path: str, description: str = "", tags: str = "") -> dict[str, Any]:
        p = Path(os.path.expanduser(path)).resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"directory not found: {p}")
        kind = detect_kind(p)
        meta = {"venv": str(find_venv(p) or ""), "entrypoint": find_entrypoint(p) or "",
                "git": (p / ".git").exists()}
        existing = self.db.query_one("SELECT * FROM projects WHERE path=? OR name=?", (str(p), name))
        if existing:
            self.db.execute("UPDATE projects SET name=?, path=?, kind=?, description=?, tags=?, meta=? WHERE id=?",
                            (name, str(p), kind, description or existing.get("description", ""), tags, meta, existing["id"]))
            return self.get(existing["id"])  # type: ignore[return-value]
        cur = self.db.execute("INSERT INTO projects(name, path, kind, description, tags, meta, created_at) VALUES(?,?,?,?,?,?,?)",
                              (name, str(p), kind, description, tags, meta, time.time()))
        return self.get(cur.lastrowid)  # type: ignore[return-value]

    def get(self, ident: int | str) -> dict[str, Any] | None:
        if isinstance(ident, int) or (isinstance(ident, str) and ident.isdigit()):
            row = self.db.query_one("SELECT * FROM projects WHERE id=?", (int(ident),))
        else:
            row = self.db.query_one("SELECT * FROM projects WHERE name=? COLLATE NOCASE", (ident,))
            if not row:
                rows = self.db.query("SELECT * FROM projects")
                low = str(ident).lower().replace(" ", "")
                row = next((r for r in rows if low in r["name"].lower().replace(" ", "")), None)
        if row and row.get("meta"):
            try:
                row["meta"] = json.loads(row["meta"])
            except ValueError:
                pass
        if row:
            row["exists"] = os.path.isdir(row["path"])
            row["file_count"] = self.db.scalar("SELECT COUNT(*) FROM project_files WHERE project_id=?", (row["id"],))
        return row

    def require(self, ident: int | str) -> dict[str, Any]:
        p = self.get(ident)
        if not p:
            names = [r["name"] for r in self.db.query("SELECT name FROM projects")]
            raise KeyError(f"No registered project '{ident}'. Registered: {', '.join(names) or 'none'}. "
                           "Register one with register_project (path), or discover_projects.")
        return p

    def list(self) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM projects ORDER BY name")
        for r in rows:
            try:
                r["meta"] = json.loads(r["meta"]) if r.get("meta") else {}
            except ValueError:
                r["meta"] = {}
            r["exists"] = os.path.isdir(r["path"])
        return rows

    def remove(self, ident: int | str) -> bool:
        p = self.get(ident)
        if not p:
            return False
        self.db.execute("DELETE FROM projects WHERE id=?", (p["id"],))
        return True

    def active_paths(self) -> list[Path]:
        return [Path(r["path"]) for r in self.db.query("SELECT path FROM projects")]

    async def discover(self, roots: list[str], depth: int = 4, limit: int = 60) -> list[dict[str, Any]]:
        def run() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            registered = {r["path"] for r in self.db.query("SELECT path FROM projects")}
            for root in roots:
                base = Path(os.path.expanduser(root)).resolve()
                if not base.is_dir():
                    continue
                base_depth = len(base.parts)
                for dirpath, dirnames, filenames in os.walk(base):
                    d = Path(dirpath)
                    level = len(d.parts) - base_depth
                    dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")
                                   and x not in ("snap", "Trash")]
                    if level > depth:
                        dirnames[:] = []
                        continue
                    names = set(filenames)
                    is_proj = bool(names & {"requirements.txt", "pyproject.toml", "package.json", "setup.py"}) or \
                        ((d / ".git").exists() and level > 0) or \
                        (sum(1 for n in names if n.endswith(".py")) >= 2 and names & {"main.py", "bot.py", "app.py"})
                    if is_proj and level > 0:
                        found.append({"name": d.name, "path": str(d), "kind": detect_kind(d),
                                      "entrypoint": find_entrypoint(d), "venv": str(find_venv(d) or ""),
                                      "registered": str(d) in registered,
                                      "modified": os.path.getmtime(d)})
                        dirnames[:] = []  # don't descend into a project
                    if len(found) >= limit:
                        return found
            return found

        return await asyncio.to_thread(run)

    # ----------------------------------------------------------- indexing
    async def index(self, ident: int | str) -> dict[str, Any]:
        proj = self.require(ident)
        root = Path(proj["path"])

        def run() -> dict[str, Any]:
            rows = []
            langs: dict[str, int] = {}
            total_lines = 0
            count = 0
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")]
                for fn in filenames:
                    count += 1
                    if count > MAX_INDEX_FILES:
                        break
                    fp = Path(dirpath) / fn
                    ext = fp.suffix.lower()
                    lang = LANG_BY_EXT.get(ext)
                    if fn == "Dockerfile":
                        lang = "docker"
                    if not lang:
                        continue
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    rel = str(fp.relative_to(root))
                    lines = 0
                    symbols: list[str] = []
                    imports: list[str] = []
                    if st.st_size <= MAX_PARSE_BYTES:
                        try:
                            text = fp.read_text("utf-8", errors="replace")
                        except OSError:
                            text = ""
                        lines = text.count("\n") + (1 if text else 0)
                        if lang == "python":
                            symbols, imports = _py_symbols(text)
                        elif lang in ("javascript", "typescript"):
                            symbols = re.findall(r"(?:function\s+(\w+)|class\s+(\w+)|(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?\()", text)
                            symbols = [next(x for x in t if x) for t in symbols][:200]
                            imports = re.findall(r"(?:from\s+['\"]([^'\"]+)['\"]|require\(['\"]([^'\"]+)['\"]\))", text)
                            imports = sorted({a or b for a, b in imports})[:100]
                    total_lines += lines
                    langs[lang] = langs.get(lang, 0) + 1
                    rows.append((proj["id"], rel, lang, st.st_size, lines, st.st_mtime, json.dumps(symbols[:300]),
                                 json.dumps(imports[:200])))
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM project_files WHERE project_id=?", (proj["id"],))
                conn.executemany("INSERT INTO project_files(project_id, path, lang, size, lines, mtime, symbols, imports) "
                                 "VALUES(?,?,?,?,?,?,?,?)", rows)
                conn.execute("UPDATE projects SET indexed_at=?, kind=? WHERE id=?", (time.time(), detect_kind(root), proj["id"]))
            return {"project": proj["name"], "files": len(rows), "lines": total_lines, "languages": langs,
                    "truncated": count > MAX_INDEX_FILES}

        return await asyncio.to_thread(run)

    def overview(self, ident: int | str) -> dict[str, Any]:
        proj = self.require(ident)
        root = Path(proj["path"])
        files = self.db.query("SELECT path, lang, lines, size, symbols FROM project_files WHERE project_id=? ORDER BY path",
                              (proj["id"],))
        top = sorted(files, key=lambda f: -(f["lines"] or 0))[:15]
        readme = ""
        for name in ("README.md", "readme.md", "README.txt", "README"):
            if (root / name).exists():
                readme = (root / name).read_text(errors="replace")[:3000]
                break
        tree = _tree(root, max_entries=150)
        return {"project": {k: proj[k] for k in ("name", "path", "kind", "description", "meta", "indexed_at")},
                "file_count": len(files), "total_lines": sum(f["lines"] or 0 for f in files),
                "largest_files": [{"path": f["path"], "lines": f["lines"]} for f in top], "tree": tree,
                "readme_excerpt": readme, "indexed": bool(proj.get("indexed_at"))}

    def find_symbol(self, ident: int | str, name: str) -> list[dict[str, Any]]:
        proj = self.require(ident)
        rows = self.db.query("SELECT path, symbols FROM project_files WHERE project_id=? AND symbols LIKE ?",
                             (proj["id"], f"%{name}%"))
        out = []
        for r in rows:
            syms = [s for s in json.loads(r["symbols"] or "[]") if name.lower() in s.lower()]
            if syms:
                out.append({"path": r["path"], "symbols": syms[:20]})
        return out

    # ------------------------------------------------------------- search
    async def search_code(self, root: str, pattern: str, glob: str = "", regex: bool = False,
                          case_sensitive: bool = False, max_results: int = 100) -> dict[str, Any]:
        base = Path(root)
        if shutil.which("rg"):
            argv = ["rg", "--line-number", "--no-heading", "--color=never", "--max-columns=300",
                    "--max-count=20", "-g", "!node_modules", "-g", "!.venv", "-g", "!venv", "-g", "!.git"]
            if not case_sensitive:
                argv.append("-i")
            if not regex:
                argv.append("-F")
            if glob:
                argv += ["-g", glob]
            argv += ["--", pattern, str(base)]
            rc, out, err = await run_exec(argv, timeout=60)
            if rc in (0, 1):
                matches = []
                for line in out.splitlines()[:max_results]:
                    parts = line.split(":", 2)
                    if len(parts) == 3:
                        matches.append({"path": os.path.relpath(parts[0], base), "line": int(parts[1]) if parts[1].isdigit() else 0,
                                        "text": parts[2].strip()[:300]})
                return {"matches": matches, "count": len(matches), "engine": "ripgrep"}

        def run() -> dict[str, Any]:
            flags = 0 if case_sensitive else re.I
            rx = re.compile(pattern if regex else re.escape(pattern), flags)
            matches = []
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")]
                for fn in filenames:
                    if glob and not Path(fn).match(glob):
                        continue
                    fp = Path(dirpath) / fn
                    if fp.suffix.lower() not in LANG_BY_EXT:
                        continue
                    try:
                        if fp.stat().st_size > MAX_PARSE_BYTES:
                            continue
                        for i, line in enumerate(fp.read_text("utf-8", errors="replace").splitlines(), 1):
                            if rx.search(line):
                                matches.append({"path": str(fp.relative_to(base)), "line": i, "text": line.strip()[:300]})
                                if len(matches) >= max_results:
                                    return {"matches": matches, "count": len(matches), "engine": "python", "limited": True}
                    except OSError:
                        continue
            return {"matches": matches, "count": len(matches), "engine": "python"}

        return await asyncio.to_thread(run)

    # ----------------------------------------------------------- analysis
    async def find_duplicates(self, root: str) -> dict[str, Any]:
        base = Path(root)

        def run() -> dict[str, Any]:
            commands: dict[str, list[dict[str, Any]]] = {}
            funcs: dict[str, list[dict[str, Any]]] = {}
            bodies: dict[str, list[dict[str, Any]]] = {}
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")]
                for fn in filenames:
                    if not fn.endswith(".py"):
                        continue
                    fp = Path(dirpath) / fn
                    rel = str(fp.relative_to(base))
                    try:
                        text = fp.read_text("utf-8", errors="replace")
                    except OSError:
                        continue
                    for m in DISCORD_CMD_RE.finditer(text):
                        args = m.group("args")
                        nm = re.search(r"name\s*=\s*['\"]([^'\"]+)['\"]", args)
                        cname = nm.group(1) if nm else m.group("func")
                        group = m.group("obj") if m.group("kind") in ("command", "subcommand") and m.group("obj") not in ("bot", "client", "commands", "discord", "app_commands", "tree", "bot.tree", "self.bot") else ""
                        key = f"{group}:{cname.lower()}" if group else cname.lower()
                        line = text[: m.start()].count("\n") + 1
                        commands.setdefault(key, []).append({"file": rel, "line": line, "kind": m.group("kind"),
                                                             "decorator": f"@{m.group('obj')}.{m.group('kind')}"})
                    try:
                        tree = ast.parse(text)
                    except SyntaxError:
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            if node.name.startswith("__"):
                                continue
                            funcs.setdefault(node.name, []).append({"file": rel, "line": node.lineno})
                            try:
                                body = ast.dump(ast.Module(body=node.body, type_ignores=[]), annotate_fields=False)
                            except Exception:
                                continue
                            if len(body) > 400:
                                h = hashlib.sha1(body.encode()).hexdigest()
                                bodies.setdefault(h, []).append({"file": rel, "line": node.lineno, "name": node.name})
            dup_cmds = {k: v for k, v in commands.items() if len(v) > 1}
            dup_funcs = {k: v for k, v in funcs.items() if len({x["file"] for x in v}) > 1 and k not in
                         ("setup", "main", "run", "on_ready", "cog_load", "cog_unload", "teardown")}
            dup_bodies = [v for v in bodies.values() if len(v) > 1]
            return {"duplicate_discord_commands": dup_cmds, "discord_command_count": len(commands),
                    "functions_defined_in_multiple_files": dict(list(dup_funcs.items())[:60]),
                    "identical_function_bodies": dup_bodies[:40]}

        return await asyncio.to_thread(run)

    async def dependency_report(self, root: str) -> dict[str, Any]:
        base = Path(root)

        def run() -> dict[str, Any]:
            imports: dict[str, set[str]] = {}
            local_modules = set()
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")]
                d = Path(dirpath)
                for x in dirnames:
                    if (d / x / "__init__.py").exists() or any(f.endswith(".py") for f in os.listdir(d / x)):
                        local_modules.add(x)
                for fn in filenames:
                    if fn.endswith(".py"):
                        local_modules.add(fn[:-3])
                for fn in filenames:
                    if not fn.endswith(".py"):
                        continue
                    fp = d / fn
                    try:
                        tree = ast.parse(fp.read_text("utf-8", errors="replace"))
                    except (SyntaxError, OSError, ValueError):
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            for a in node.names:
                                imports.setdefault(a.name.split(".")[0], set()).add(str(fp.relative_to(base)))
                        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                            imports.setdefault(node.module.split(".")[0], set()).add(str(fp.relative_to(base)))
            stdlib = set(getattr(sys, "stdlib_module_names", ()))
            third = {m for m in imports if m not in stdlib and m not in local_modules and m != "__future__"}
            declared_raw = _declared_requirements(base)
            declared = {PKG_NORMALISE.get(r.lower(), r.lower().replace("-", "_")) for r in declared_raw}
            missing = sorted(m for m in third if m.lower() not in {d.lower() for d in declared}
                             and m.lower().replace("_", "-") not in {r.lower() for r in declared_raw})
            used_lower = {m.lower() for m in third}
            unused = sorted(r for r in declared_raw
                            if PKG_NORMALISE.get(r.lower(), r.lower().replace("-", "_")).lower() not in used_lower
                            and r.lower() not in used_lower)
            return {"third_party_imports": {m: sorted(v)[:5] for m, v in sorted(imports.items()) if m in third},
                    "declared_requirements": sorted(declared_raw),
                    "imported_but_not_declared": [{"module": m, "suggested_package": IMPORT_TO_PACKAGE.get(m, m)} for m in missing],
                    "declared_but_not_imported": unused,
                    "note": "Packages used only via plugins/CLI may legitimately appear unused."}

        report = await asyncio.to_thread(run)
        venv = find_venv(base)
        if venv:
            mods = list(report["third_party_imports"].keys())
            code = ("import importlib.util,json,sys;mods=json.loads(sys.argv[1]);"
                    "print(json.dumps([m for m in mods if importlib.util.find_spec(m) is None]))")
            rc, out, err = await run_exec([str(venv / "bin" / "python"), "-c", code, json.dumps(mods)], timeout=30, cwd=str(base))
            if rc == 0:
                try:
                    report["not_installed_in_venv"] = json.loads(out.strip() or "[]")
                    report["venv"] = str(venv)
                except ValueError:
                    pass
        else:
            report["venv"] = None
        return report

    async def syntax_check(self, root: str, files: list[str] | None = None) -> dict[str, Any]:
        base = Path(root)

        def run() -> dict[str, Any]:
            errors = []
            checked = 0
            targets: list[Path] = []
            if files:
                targets = [base / f if not os.path.isabs(f) else Path(f) for f in files]
            else:
                for dirpath, dirnames, filenames in os.walk(base):
                    dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")]
                    for fn in filenames:
                        if fn.endswith((".py", ".json", ".yml", ".yaml", ".toml")):
                            targets.append(Path(dirpath) / fn)
            for fp in targets[:5000]:
                try:
                    text = fp.read_text("utf-8", errors="replace")
                except OSError as exc:
                    errors.append({"file": str(fp), "error": str(exc)})
                    continue
                checked += 1
                rel = str(fp.relative_to(base)) if fp.is_relative_to(base) else str(fp)
                if fp.suffix == ".py":
                    try:
                        compile(text, str(fp), "exec")
                    except SyntaxError as exc:
                        errors.append({"file": rel, "line": exc.lineno, "error": f"SyntaxError: {exc.msg}",
                                       "text": (exc.text or "").strip()[:200]})
                elif fp.suffix == ".json":
                    try:
                        json.loads(text)
                    except ValueError as exc:
                        errors.append({"file": rel, "error": f"JSON: {exc}"})
                elif fp.suffix == ".toml":
                    try:
                        import tomllib

                        tomllib.loads(text)
                    except Exception as exc:
                        errors.append({"file": rel, "error": f"TOML: {exc}"})
                elif fp.suffix in (".yml", ".yaml"):
                    try:
                        import yaml  # type: ignore

                        yaml.safe_load(text)
                    except ImportError:
                        pass
                    except Exception as exc:
                        errors.append({"file": rel, "error": f"YAML: {str(exc)[:200]}"})
            return {"checked": checked, "errors": errors, "ok": not errors}

        result = await asyncio.to_thread(run)
        js = [f for f in (files or []) if f.endswith((".js", ".mjs", ".cjs"))]
        if js and shutil.which("node"):
            for f in js:
                rc, out, err = await run_exec(["node", "--check", str(base / f)], timeout=20)
                if rc != 0:
                    result["errors"].append({"file": f, "error": err.strip()[:300]})
            result["ok"] = not result["errors"]
        return result

    async def static_analysis(self, root: str, files: list[str] | None = None) -> dict[str, Any]:
        base = Path(root)
        targets = files or ["."]
        venv = find_venv(base)
        tools = []
        if shutil.which("ruff") or (venv and (venv / "bin" / "ruff").exists()):
            exe = str(venv / "bin" / "ruff") if venv and (venv / "bin" / "ruff").exists() else "ruff"
            rc, out, err = await run_exec([exe, "check", "--output-format", "json", "--exit-zero", *targets],
                                          timeout=120, cwd=str(base))
            try:
                issues = json.loads(out or "[]")
                return {"tool": "ruff", "issues": [{"file": os.path.relpath(i["filename"], base), "line": i["location"]["row"],
                                                    "code": i["code"], "message": i["message"]} for i in issues[:300]],
                        "count": len(issues)}
            except (ValueError, KeyError):
                tools.append(f"ruff failed: {err[:200]}")
        for mod in ("pyflakes", "flake8"):
            py = str(venv / "bin" / "python") if venv else sys.executable
            rc, out, err = await run_exec([py, "-m", mod, *targets], timeout=120, cwd=str(base))
            if rc is not None and "No module named" not in err:
                issues = []
                for line in out.splitlines()[:300]:
                    m = re.match(r"(.+?):(\d+):(?:\d+:)?\s*(.*)", line)
                    if m:
                        issues.append({"file": m.group(1), "line": int(m.group(2)), "message": m.group(3)})
                return {"tool": mod, "issues": issues, "count": len(issues)}
        # built-in fallback: unused imports & undefined-ish names via AST
        def run() -> dict[str, Any]:
            issues = []
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS and not x.startswith(".")]
                for fn in filenames:
                    if not fn.endswith(".py"):
                        continue
                    fp = Path(dirpath) / fn
                    try:
                        tree = ast.parse(fp.read_text("utf-8", errors="replace"))
                    except (SyntaxError, OSError, ValueError) as exc:
                        issues.append({"file": str(fp.relative_to(base)), "line": getattr(exc, "lineno", 0), "message": str(exc)})
                        continue
                    imported: dict[str, int] = {}
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            for a in node.names:
                                imported[(a.asname or a.name).split(".")[0]] = node.lineno
                        elif isinstance(node, ast.ImportFrom):
                            for a in node.names:
                                if a.name != "*":
                                    imported[a.asname or a.name] = node.lineno
                    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
                            {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
                    src = fp.read_text("utf-8", errors="replace")
                    for name, line in imported.items():
                        if name not in names and f"'{name}'" not in src and f'"{name}"' not in src and fn != "__init__.py":
                            issues.append({"file": str(fp.relative_to(base)), "line": line, "message": f"'{name}' imported but unused"})
                    for node in ast.walk(tree):
                        if isinstance(node, ast.ExceptHandler) and node.type is None:
                            issues.append({"file": str(fp.relative_to(base)), "line": node.lineno, "message": "bare 'except:' hides errors"})
            return {"tool": "builtin-ast", "issues": issues[:300], "count": len(issues),
                    "note": "Install ruff (pipx install ruff) for deeper analysis."}

        return await asyncio.to_thread(run)

    def detect_test_command(self, root: str) -> str | None:
        import importlib.util

        base = Path(root)
        venv = find_venv(base)
        # Pick an interpreter that actually has pytest: project venv > `pytest` on PATH > JARVIS' own > python3
        if venv:
            pytest_cmd = f"{venv}/bin/python -m pytest"
        elif shutil.which("pytest"):
            pytest_cmd = "pytest"
        elif importlib.util.find_spec("pytest") is not None:
            pytest_cmd = f"{sys.executable} -m pytest"
        else:
            pytest_cmd = "python3 -m pytest"
        uses_pytest = ((base / "pytest.ini").exists() or (base / "tests").is_dir() or (base / "conftest.py").exists()
                       or ((base / "pyproject.toml").exists() and "pytest" in (base / "pyproject.toml").read_text(errors="replace"))
                       or bool(list(base.glob("test_*.py"))))
        if uses_pytest:
            return f"{pytest_cmd} -q -x --no-header -p no:cacheprovider"
        pj = base / "package.json"
        if pj.exists():
            try:
                if json.loads(pj.read_text()).get("scripts", {}).get("test"):
                    return "npm test --silent"
            except ValueError:
                pass
        return None

    # ---------------------------------------------------------------- git
    async def git(self, root: str, *args: str, timeout: float = 30) -> tuple[int | None, str, str]:
        return await run_exec(["git", "-C", root, *args], timeout=timeout,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"})

    async def git_status(self, root: str) -> dict[str, Any]:
        if not (Path(root) / ".git").exists():
            return {"git": False}
        rc, branch, _ = await self.git(root, "rev-parse", "--abbrev-ref", "HEAD")
        rc2, status, _ = await self.git(root, "status", "--porcelain=v1", "-b")
        rc3, log, _ = await self.git(root, "log", "-n", "8", "--pretty=format:%h %ad %s", "--date=short")
        changes = [line for line in status.splitlines() if not line.startswith("##")]
        return {"git": True, "branch": branch.strip(), "changes": changes[:100], "dirty": bool(changes),
                "recent_commits": log.splitlines(), "tracking": next((line for line in status.splitlines() if line.startswith("##")), "")}

    async def git_checkpoint(self, root: str, label: str) -> dict[str, Any]:
        """Create a recoverable snapshot of the working tree without touching it."""
        if not (Path(root) / ".git").exists():
            return {"ok": False, "error": "not a git repository"}
        rc, sha, err = await self.git(root, "stash", "create", f"jarvis checkpoint: {label}")
        sha = sha.strip()
        if rc != 0:
            return {"ok": False, "error": err.strip()}
        if not sha:
            rc, sha, _ = await self.git(root, "rev-parse", "HEAD")
            sha = sha.strip()
        ref = f"refs/jarvis/checkpoints/{int(time.time())}-{re.sub(r'[^A-Za-z0-9_-]+', '-', label)[:40]}"
        rc, _, err = await self.git(root, "update-ref", ref, sha)
        if rc != 0:
            return {"ok": False, "error": err.strip()}
        return {"ok": True, "ref": ref, "commit": sha}

    async def list_checkpoints(self, root: str) -> list[dict[str, str]]:
        rc, out, _ = await self.git(root, "for-each-ref", "--sort=-refname", "--format=%(refname) %(objectname:short)",
                                    "refs/jarvis/checkpoints")
        return [{"ref": a, "commit": b} for a, b in (line.split() for line in out.splitlines() if " " in line)]

    async def changelog(self, root: str, since: str = "", limit: int = 50) -> dict[str, Any]:
        args = ["log", f"-n{limit}", "--pretty=format:%h|%ad|%an|%s", "--date=short"]
        if since:
            args.append(f"{since}..HEAD")
        rc, out, err = await self.git(root, *args)
        if rc != 0:
            return {"ok": False, "error": err.strip()}
        groups: dict[str, list[str]] = {"Features": [], "Fixes": [], "Other": []}
        for line in out.splitlines():
            parts = line.split("|", 3)
            if len(parts) != 4:
                continue
            h, date, author, subject = parts
            low = subject.lower()
            key = "Features" if re.match(r"(feat|add|new|implement)", low) else ("Fixes" if re.match(r"(fix|bug|patch|repair|resolve)", low) else "Other")
            groups[key].append(f"- {subject} ({h}, {date})")
        md = "\n".join(f"### {k}\n" + "\n".join(v) for k, v in groups.items() if v)
        return {"ok": True, "markdown": md, "commits": sum(len(v) for v in groups.values())}

    # --------------------------------------------------------- file edits
    def backup_file(self, path: Path, reason: str = "", task_id: str | None = None) -> dict[str, Any] | None:
        if not path.exists() or not path.is_file():
            return None
        ts = time.strftime("%Y%m%d-%H%M%S")
        dest = self.backup_dir / ts / str(path).lstrip("/")
        n = 1
        while dest.exists():
            dest = self.backup_dir / f"{ts}-{n}" / str(path).lstrip("/")
            n += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        cur = self.db.execute("INSERT INTO file_backups(ts, original_path, backup_path, sha256, task_id, reason) VALUES(?,?,?,?,?,?)",
                              (time.time(), str(path), str(dest), digest, task_id, reason))
        return {"backup_id": cur.lastrowid, "backup_path": str(dest)}

    def list_file_backups(self, path: str = "", limit: int = 50) -> list[dict[str, Any]]:
        if path:
            return self.db.query("SELECT * FROM file_backups WHERE original_path=? ORDER BY ts DESC LIMIT ?", (path, limit))
        return self.db.query("SELECT * FROM file_backups ORDER BY ts DESC LIMIT ?", (limit,))

    def restore_file_backup(self, backup_id: int) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM file_backups WHERE id=?", (backup_id,))
        if not row:
            raise KeyError(f"backup {backup_id} not found")
        src = Path(row["backup_path"])
        if not src.exists():
            raise FileNotFoundError(f"backup file missing: {src}")
        target = Path(row["original_path"])
        if target.exists():
            self.backup_file(target, reason=f"pre-restore of backup {backup_id}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        self.db.execute("UPDATE file_backups SET restored_at=? WHERE id=?", (time.time(), backup_id))
        ok = hashlib.sha256(target.read_bytes()).hexdigest() == row["sha256"]
        return {"restored": str(target), "verified": ok}

    def prune_file_backups(self, days: int) -> int:
        cutoff = time.time() - days * 86400
        rows = self.db.query("SELECT id, backup_path FROM file_backups WHERE ts < ?", (cutoff,))
        for r in rows:
            try:
                Path(r["backup_path"]).unlink()
            except OSError:
                pass
        self.db.execute("DELETE FROM file_backups WHERE ts < ?", (cutoff,))
        # remove empty dirs
        for d in sorted(self.backup_dir.glob("**/*"), key=lambda p: -len(p.parts)):
            if d.is_dir():
                try:
                    d.rmdir()
                except OSError:
                    pass
        return len(rows)


def unified_diff(old: str, new: str, path: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), fromfile=f"a/{path}", tofile=f"b/{path}"))


def _py_symbols(text: str) -> tuple[list[str], list[str]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [], []
    symbols, imports = [], set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(f"def {node.name}")
        elif isinstance(node, ast.ClassDef):
            symbols.append(f"class {node.name}")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append(f"{node.name}.{sub.name}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
    return symbols, sorted(imports)


def _declared_requirements(base: Path) -> set[str]:
    out: set[str] = set()
    req = base / "requirements.txt"
    if req.exists():
        for line in req.read_text(errors="replace").splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith(("-", "git+", "http")):
                continue
            name = re.split(r"[<>=!~;\[ @]", line, 1)[0].strip()
            if name:
                out.add(name)
    pp = base / "pyproject.toml"
    if pp.exists():
        try:
            import tomllib

            data = tomllib.loads(pp.read_text(errors="replace"))
            deps = data.get("project", {}).get("dependencies", []) or []
            for d in deps:
                name = re.split(r"[<>=!~;\[ @]", d, 1)[0].strip()
                if name:
                    out.add(name)
            poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {}) or {}
            out.update(k for k in poetry if k.lower() != "python")
        except Exception:
            pass
    return out


def _tree(root: Path, max_entries: int = 150, max_depth: int = 3) -> list[str]:
    lines: list[str] = []

    def walk(d: Path, prefix: str, depth: int) -> None:
        if len(lines) >= max_entries or depth > max_depth:
            return
        try:
            entries = sorted([e for e in d.iterdir() if e.name not in SKIP_DIRS and not e.name.startswith(".")],
                             key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return
        for e in entries:
            if len(lines) >= max_entries:
                lines.append(prefix + "…")
                return
            lines.append(f"{prefix}{e.name}{'/' if e.is_dir() else ''}")
            if e.is_dir():
                walk(e, prefix + "  ", depth + 1)

    walk(root, "", 1)
    return lines
