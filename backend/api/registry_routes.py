"""/api/registry – JARVIS Tool Intelligence (read-only).

A single catalogue over every capability JARVIS can draw on: AI tools (the orchestrator registry), integrated modules
(the module manager) and installed tool binaries (OSINT and cybersecurity catalogues). Read-only; composes existing
systems and runs nothing. Actions (installing/configuring a module, running a tool) go through their own approval-gated
paths elsewhere."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.app import principal
from core import tool_registry
from security.auth import Principal

router = APIRouter(prefix="/api/registry")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return tool_registry.catalogue()
