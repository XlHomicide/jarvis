"""/api/discord – Discord Bot Creator. Tokens, running, dependency installs and file edits are desktop-only."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core import discord_bots as bots
from core import discord_templates as T
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/discord")
Auth = Depends(principal)
Local = Depends(local_only)


def _run(fn, *a):
    try:
        return fn(*a)
    except bots.BotError as exc:
        raise HTTPException(400, str(exc))


@router.get("/features")
def features(p: Principal = Auth):
    return T.FEATURES


@router.get("/bots")
def list_bots(p: Principal = Auth):
    return bots.list_bots()


class CreateIn(BaseModel):
    name: str
    language: str
    features: list[str] = []
    description: str = ""
    prefix: str = "!"


@router.post("/bots")
def create(body: CreateIn, p: Principal = Local):
    r = _run(bots.create, body.name, body.language, body.features, body.description, body.prefix)
    audit(p, "discord.create", {"name": body.name, "language": body.language}, "ok", None, "discord", "moderate")
    return r


@router.delete("/bots/{slug}")
def delete(slug: str, p: Principal = Local):
    r = _run(bots.delete, slug)
    audit(p, "discord.delete", {"slug": slug}, "ok", None, "discord", "dangerous")
    return r


class TokenIn(BaseModel):
    token: str


@router.put("/bots/{slug}/token")
def set_token(slug: str, body: TokenIn, p: Principal = Local):
    r = _run(bots.set_token, slug, body.token)
    audit(p, "discord.token_set", {"slug": slug}, "ok", None, "discord", "dangerous")      # never logs the value
    return r


@router.delete("/bots/{slug}/token")
def clear_token(slug: str, p: Principal = Local):
    audit(p, "discord.token_clear", {"slug": slug}, "ok", None, "discord", "dangerous")
    return _run(bots.clear_token, slug)


@router.get("/bots/{slug}/tree")
def tree(slug: str, p: Principal = Auth):
    return _run(bots.tree, slug)


@router.get("/bots/{slug}/file")
def read_file(slug: str, path: str, p: Principal = Auth):
    return {"path": path, "content": _run(bots.read_file, slug, path)}


class FileIn(BaseModel):
    path: str
    content: str


@router.put("/bots/{slug}/file")
def write_file(slug: str, body: FileIn, p: Principal = Local):
    r = _run(bots.write_file, slug, body.path, body.content)
    audit(p, "discord.file_write", {"slug": slug, "path": body.path}, "ok", None, "discord", "moderate")
    return r


@router.post("/bots/{slug}/check")
def check(slug: str, p: Principal = Auth):
    return _run(bots.check, slug)


@router.post("/bots/{slug}/deps")
def deps(slug: str, p: Principal = Local):
    r = _run(bots.install_deps, slug)
    audit(p, "discord.install_deps", {"slug": slug}, "ok", None, "discord", "dangerous")
    return r


@router.get("/bots/{slug}/deps")
def deps_log(slug: str, p: Principal = Auth):
    return _run(bots.deps_log, slug)


@router.post("/bots/{slug}/start")
def start(slug: str, p: Principal = Local):
    try:
        r = bots.start(slug)
    except bots.BotError as exc:
        audit(p, "discord.start", {"slug": slug}, "error", str(exc), "discord", "moderate")
        raise HTTPException(400, str(exc))
    audit(p, "discord.start", {"slug": slug}, "ok", None, "discord", "moderate")
    return r


@router.post("/bots/{slug}/stop")
def stop(slug: str, p: Principal = Local):
    r = _run(bots.stop, slug)
    audit(p, "discord.stop", {"slug": slug}, "ok", None, "discord", "moderate")
    return r


@router.get("/bots/{slug}/logs")
def logs(slug: str, lines: int = 200, p: Principal = Auth):
    return _run(bots.logs, slug, min(lines, 1000))


@router.get("/bots/{slug}/export")
def export(slug: str, p: Principal = Auth):
    data = _run(bots.export_zip, slug)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'})
