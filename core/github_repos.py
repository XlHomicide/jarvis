"""GitHub Repository Manager – discover, inspect and assess open-source repositories before integrating them.

This is a **read-only** GitHub REST client (standard library only, no new dependencies). It searches repositories,
reads the README, project structure, dependency manifests, licence, maintenance signals, releases and published
security advisories, and compiles a structured assessment scorecard so JARVIS (and the owner) can decide whether a
project is worth integrating. Assessments are cached in ``github_assessments``.

It never clones, downloads or executes anything, and it never runs a repository's install script. Actually integrating a
repository is a separate, deliberate, approval-gated action through the module system (the way HexStrike was added) –
this manager only informs that decision. The brief's rule "never automatically execute unknown repository installation
scripts without inspecting them" is honoured by construction: there is no code path here that executes repo code.

An optional GitHub token (kv ``github_token`` or env ``GITHUB_TOKEN``) raises the API rate limit; it is used only in the
Authorization header and is never returned, logged or stored in an assessment."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from database.db import db, now

API = "https://api.github.com"
UA = "JARVIS-RepoManager"                 # generic client name – never leak the owner's identity to GitHub
TIMEOUT = 20
README_CAP = 8000
_FULLNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,38})/[A-Za-z0-9._-]{1,100}$")

# permissive / well-understood SPDX licences we treat as integration-friendly
PERMISSIVE = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0", "Unlicense", "0BSD"}
COPYLEFT = {"GPL-2.0", "GPL-3.0", "AGPL-3.0", "LGPL-2.1", "LGPL-3.0", "GPL-2.0-only", "GPL-3.0-only",
            "GPL-3.0-or-later", "AGPL-3.0-only", "AGPL-3.0-or-later"}
MANIFESTS = ("requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "package.json",
             "go.mod", "Cargo.toml", "Gemfile", "pom.xml", "composer.json")


class GithubError(Exception):
    """A bad request, rate limit, or a repository that could not be read."""


# ----------------------------------------------------------------------------- HTTP (read-only)
def _token() -> str | None:
    try:
        from backend.services import kv
        t = kv.get("github_token")
        if t:
            return str(t)
    except Exception:
        pass
    return os.environ.get("GITHUB_TOKEN") or None


def _headers(raw: bool = False) -> dict:
    h = {"User-Agent": UA, "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    tok = _token()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


def _request(url: str, raw: bool = False) -> tuple[int, bytes, dict]:
    req = urllib.request.Request(url, headers=_headers(raw))
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:   # noqa: S310 - fixed https host
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read() if hasattr(e, "read") else b"", dict(getattr(e, "headers", {}) or {})
    except (urllib.error.URLError, TimeoutError) as e:
        raise GithubError(f"GitHub is unreachable: {e}")


def _get_json(path: str, params: dict | None = None):
    url = f"{API}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    status, body, hdrs = _request(url)
    if status == 403 and hdrs.get("X-RateLimit-Remaining") == "0":
        reset = hdrs.get("X-RateLimit-Reset")
        when = time.strftime("%H:%M UTC", time.gmtime(int(reset))) if reset and reset.isdigit() else "soon"
        raise GithubError(f"GitHub API rate limit reached (resets ~{when}). Add a github_token to raise the limit.")
    if status == 404:
        raise GithubError("Not found on GitHub.")
    if status >= 400:
        raise GithubError(f"GitHub API error {status}.")
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise GithubError("GitHub returned an unexpected response.")


def _get_text(path: str) -> str | None:
    status, body, _ = _request(f"{API}{path}", raw=True)
    if status != 200:
        return None
    return body.decode("utf-8", "replace")


# ----------------------------------------------------------------------------- validation
def _valid(full_name: str) -> str:
    fn = (full_name or "").strip().strip("/")
    if fn.startswith(("http://", "https://")):
        fn = re.sub(r"^https?://github\.com/", "", fn).rstrip("/")
    if not _FULLNAME_RE.match(fn):
        raise GithubError("Give a repository as 'owner/name' (or a github.com URL).")
    return fn


# ----------------------------------------------------------------------------- search & read
def search(query: str, limit: int = 10) -> list[dict]:
    q = (query or "").strip()
    if not q:
        raise GithubError("A search query is required.")
    limit = max(1, min(int(limit or 10), 25))
    data = _get_json("/search/repositories", {"q": q, "sort": "stars", "order": "desc", "per_page": limit})
    return [_brief(it) for it in data.get("items", [])]


def _brief(r: dict) -> dict:
    lic = (r.get("license") or {}).get("spdx_id") if isinstance(r.get("license"), dict) else None
    return {"full_name": r.get("full_name"), "description": (r.get("description") or "")[:300],
            "stars": r.get("stargazers_count"), "forks": r.get("forks_count"), "language": r.get("language"),
            "license": None if lic in (None, "NOASSERTION") else lic, "archived": bool(r.get("archived")),
            "pushed_at": r.get("pushed_at"), "open_issues": r.get("open_issues_count"),
            "url": r.get("html_url"), "topics": (r.get("topics") or [])[:12]}


def repo(full_name: str) -> dict:
    return _get_json(f"/repos/{_valid(full_name)}")


def readme(full_name: str) -> str:
    txt = _get_text(f"/repos/{_valid(full_name)}/readme")
    if txt is None:
        return ""
    return txt[:README_CAP] + ("\n…[truncated]" if len(txt) > README_CAP else "")


def structure(full_name: str) -> dict:
    fn = _valid(full_name)
    meta = _get_json(f"/repos/{fn}")
    branch = meta.get("default_branch", "main")
    try:
        tree = _get_json(f"/repos/{fn}/git/trees/{urllib.parse.quote(branch)}")
    except GithubError:
        return {"top_level": [], "manifests": [], "truncated": False}
    top = [n["path"] for n in tree.get("tree", []) if "/" not in n["path"]]
    manifests = [p for p in top if p in MANIFESTS]
    return {"top_level": sorted(top)[:200], "manifests": manifests, "truncated": bool(tree.get("truncated"))}


def dependencies(full_name: str) -> dict:
    """Best-effort dependency list from top-level manifests (names only, bounded)."""
    fn = _valid(full_name)
    out: dict[str, list[str]] = {}
    for m in ("requirements.txt", "package.json", "pyproject.toml", "go.mod"):
        txt = _get_text(f"/repos/{fn}/contents/{m}")
        if not txt:
            continue
        if m == "requirements.txt":
            names = [re.split(r"[<>=!~;\s]", ln.split("#", 1)[0].strip(), maxsplit=1)[0]
                     for ln in txt.splitlines() if ln.split("#", 1)[0].strip()]
            out[m] = [n for n in names if n][:100]
        elif m == "package.json":
            try:
                j = json.loads(txt)
                out[m] = sorted({**j.get("dependencies", {}), **j.get("devDependencies", {})})[:100]
            except json.JSONDecodeError:
                pass
        elif m == "pyproject.toml":
            out[m] = re.findall(r'"([A-Za-z0-9._-]+)\s*[<>=!~]', txt)[:100] or \
                re.findall(r'^\s*([A-Za-z0-9._-]+)\s*=\s*["\^~<>=]', txt, re.M)[:100]
        elif m == "go.mod":
            out[m] = re.findall(r"^\s+([\w./-]+)\s+v", txt, re.M)[:100]
    return out


def releases(full_name: str) -> list[dict]:
    try:
        rel = _get_json(f"/repos/{_valid(full_name)}/releases", {"per_page": 5})
    except GithubError:
        return []
    return [{"tag": r.get("tag_name"), "name": r.get("name"), "published_at": r.get("published_at"),
             "prerelease": bool(r.get("prerelease"))} for r in rel][:5]


def advisories(full_name: str) -> list[dict]:
    try:
        adv = _get_json(f"/repos/{_valid(full_name)}/security-advisories", {"per_page": 10})
    except GithubError:
        return []                                   # endpoint 404s when advisories are disabled – not an error
    if not isinstance(adv, list):
        return []
    return [{"ghsa_id": a.get("ghsa_id"), "severity": a.get("severity"), "summary": (a.get("summary") or "")[:200],
             "published_at": a.get("published_at")} for a in adv][:10]


# ----------------------------------------------------------------------------- assessment
def _days_since(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        t = time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")
        return int((time.time() - time.mktime(t) + time.timezone) / 86400)
    except (ValueError, OverflowError):
        return None


def assess(full_name: str, save: bool = True) -> dict:
    """Compile an integration scorecard against the brief's criteria: activity, licence, dependencies, security
    history, install requirements, Kali/JARVIS compatibility and usefulness. Read-only; clones nothing."""
    fn = _valid(full_name)
    meta = repo(fn)
    struct = structure(fn)
    deps = dependencies(fn)
    rel = releases(fn)
    adv = advisories(fn)
    lic = (meta.get("license") or {}).get("spdx_id")
    lic = None if lic in (None, "NOASSERTION") else lic
    age = _days_since(meta.get("pushed_at"))
    langs_py = (meta.get("language") == "Python") or any("py" in m for m in struct["manifests"])

    signals, flags = [], []
    # 1 activity
    if age is None:
        activity = "unknown"
    elif age <= 90:
        activity, _s = "active", signals.append("Updated within 90 days")
    elif age <= 365:
        activity = "moderate"
    else:
        activity = "stale"; flags.append(f"No push in ~{age} days")
    if meta.get("archived"):
        flags.append("Repository is archived (read-only upstream)")
    # 2 licence
    if lic in PERMISSIVE:
        signals.append(f"Permissive licence ({lic})")
    elif lic in COPYLEFT:
        flags.append(f"Copyleft licence ({lic}) – review distribution terms")
    elif not lic:
        flags.append("No clear licence (treat as all-rights-reserved)")
    # 3 dependencies / 5 install requirements
    dep_count = sum(len(v) for v in deps.values())
    size_mb = round((meta.get("size") or 0) / 1024, 1)
    if size_mb > 300:
        flags.append(f"Large repository (~{size_mb} MB) – disk is constrained on this box")
    if dep_count > 60:
        flags.append(f"Many dependencies ({dep_count}) – heavier install")
    # 4 security history
    if adv:
        flags.append(f"{len(adv)} published security advisor{'y' if len(adv) == 1 else 'ies'}")
    # 6 Kali / 7 JARVIS compatibility (heuristic)
    kali_ok = langs_py or bool(struct["manifests"])
    jarvis_fit = "good" if langs_py else ("workable" if struct["manifests"] else "unclear")
    if langs_py:
        signals.append("Python project – fits JARVIS's module/venv model")
    # 8 usefulness (popularity as a weak proxy, plus description present)
    stars = meta.get("stargazers_count") or 0
    if stars >= 500:
        signals.append(f"Widely used ({stars} stars)")

    score = 0
    score += {"active": 3, "moderate": 1, "stale": -2, "unknown": 0}[activity]
    score += 2 if lic in PERMISSIVE else (-2 if not lic else 0)
    score += 2 if langs_py else (1 if struct["manifests"] else 0)
    score += 1 if stars >= 500 else 0
    score += -2 if meta.get("archived") else 0
    score += -1 if size_mb > 300 else 0
    score += -len(adv)
    recommendation = ("recommended" if score >= 4 else "consider" if score >= 1 else "caution")

    card = {
        "full_name": meta.get("full_name"), "url": meta.get("html_url"),
        "description": (meta.get("description") or "")[:300], "language": meta.get("language"),
        "license": lic, "stars": stars, "forks": meta.get("forks_count"),
        "open_issues": meta.get("open_issues_count"), "archived": bool(meta.get("archived")),
        "pushed_at": meta.get("pushed_at"), "days_since_push": age, "activity": activity,
        "size_mb": size_mb, "default_branch": meta.get("default_branch"),
        "manifests": struct["manifests"], "dependency_count": dep_count, "dependencies": deps,
        "releases": rel, "advisory_count": len(adv), "advisories": adv,
        "kali_compatible": kali_ok, "jarvis_fit": jarvis_fit,
        "signals": signals, "flags": flags, "score": score, "recommendation": recommendation,
        "note": "Assessment only. Integrating a repository is a separate, approval-gated action; this never clones or "
                "runs anything.",
    }
    if save:
        db.insert("github_assessments", full_name=card["full_name"], recommendation=recommendation, score=score,
                  license=lic or "", stars=stars, activity=activity, data=json.dumps(card), created_at=now())
    return card


def compare(full_names: list[str]) -> dict:
    names = [_valid(n) for n in (full_names or [])][:6]
    if len(names) < 2:
        raise GithubError("Give at least two repositories to compare.")
    rows = []
    for n in names:
        try:
            c = assess(n, save=False)
            rows.append({k: c[k] for k in ("full_name", "stars", "license", "activity", "days_since_push",
                                           "dependency_count", "size_mb", "archived", "jarvis_fit",
                                           "recommendation", "score")})
        except GithubError as exc:
            rows.append({"full_name": n, "error": str(exc)})
    rows.sort(key=lambda r: r.get("score", -99), reverse=True)
    return {"repositories": rows, "best": rows[0]["full_name"] if rows and "score" in rows[0] else None}


def saved(limit: int = 30) -> list[dict]:
    return db.query("SELECT id, full_name, recommendation, score, license, stars, activity, created_at "
                    "FROM github_assessments ORDER BY id DESC LIMIT ?", (limit,))


def saved_detail(aid: int) -> dict | None:
    row = db.one("SELECT * FROM github_assessments WHERE id=?", (aid,))
    if not row:
        return None
    try:
        row["card"] = json.loads(row.get("data") or "{}")
    except json.JSONDecodeError:
        row["card"] = {}
    return row


def rate_limit() -> dict:
    try:
        d = _get_json("/rate_limit")
        core = (d.get("resources") or {}).get("core") or d.get("rate") or {}
        return {"remaining": core.get("remaining"), "limit": core.get("limit"),
                "authenticated": bool(_token())}
    except GithubError as exc:
        return {"error": str(exc), "authenticated": bool(_token())}


__all__ = ["GithubError", "search", "repo", "readme", "structure", "dependencies", "releases", "advisories",
           "assess", "compare", "saved", "saved_detail", "rate_limit", "db"]
