"""GitHub read access via the REST API (token) or the authenticated gh CLI."""

import json
import shutil

from jarvis.core.http import httpx
from jarvis.services.terminal import run_exec

API = "https://api.github.com"


def setup(api):
    async def gh_get(path: str):
        token = api.secret("token")
        if token:
            async with httpx.AsyncClient(timeout=15, headers={"Authorization": f"Bearer {token}",
                                                              "Accept": "application/vnd.github+json"}) as c:
                r = await c.get(API + path)
            if r.status_code >= 400:
                raise RuntimeError(f"GitHub API HTTP {r.status_code}: {r.text[:200]}")
            return r.json()
        if shutil.which("gh"):
            rc, out, err = await run_exec(["gh", "api", path], timeout=20)
            if rc != 0:
                raise RuntimeError(err.strip() or "gh api failed (run `gh auth login`)")
            return json.loads(out)
        raise RuntimeError("GitHub is not configured: store a token or log in with `gh auth login`.")

    @api.tool("repos", "List your GitHub repositories (most recently pushed first).")
    async def repos(ctx, limit: int = 20):
        try:
            data = await gh_get(f"/user/repos?sort=pushed&per_page={max(1, min(limit, 100))}")
        except Exception as exc:
            return api.ToolResult.fail(str(exc))
        rows = [{"name": r["full_name"], "private": r["private"], "pushed": r["pushed_at"], "open_issues": r["open_issues_count"]} for r in data]
        return api.ToolResult(True, f"{len(rows)} repositories", rows)

    @api.tool("issues", "List open issues and pull requests of a repository (owner/name).")
    async def issues(ctx, repo: str, limit: int = 20):
        try:
            data = await gh_get(f"/repos/{repo}/issues?state=open&per_page={max(1, min(limit, 100))}")
        except Exception as exc:
            return api.ToolResult.fail(str(exc))
        rows = [{"number": i["number"], "title": i["title"], "type": "pr" if "pull_request" in i else "issue",
                 "author": i["user"]["login"], "updated": i["updated_at"]} for i in data]
        return api.ToolResult(True, f"{len(rows)} open items in {repo}", rows)

    @api.tool("notifications", "Unread GitHub notifications.")
    async def notifications(ctx):
        try:
            data = await gh_get("/notifications?per_page=30")
        except Exception as exc:
            return api.ToolResult.fail(str(exc))
        rows = [{"repo": n["repository"]["full_name"], "title": n["subject"]["title"], "type": n["subject"]["type"],
                 "reason": n["reason"]} for n in data]
        return api.ToolResult(True, f"{len(rows)} unread notifications", rows)


async def health(api):
    if api.secret("token"):
        return {"status": "ok", "detail": "using stored token"}
    if shutil.which("gh"):
        rc, out, err = await run_exec(["gh", "auth", "status"], timeout=10)
        return {"status": "ok", "detail": "using gh CLI login"} if rc == 0 else {"status": "unconfigured", "detail": "run `gh auth login` or store a token"}
    return {"status": "unconfigured", "detail": "store a GitHub token (read-only scopes are enough)"}
