"""FastAPI application factory and server runner."""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import logging
import os
import signal
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from jarvis.app_context import AppContext
from jarvis.core.paths import FRONTEND_DIR

log = logging.getLogger("jarvis.server")

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob: data:; connect-src 'self' ws: wss:; font-src 'self' data:; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'self'; object-src 'none'")


def make_host_checker(ctx: AppContext):
    def allowed(host_header: str) -> bool:
        host = (host_header or "").strip().lower()
        if host.startswith("["):
            name = host.split("]")[0] + "]"
        else:
            name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if name in LOCAL_HOSTS:
            return True
        r = ctx.settings.current.remote
        if not r.enabled:
            return False
        allowed_hosts = {h.lower() for h in r.allowed_hosts}
        if r.bind_host:
            allowed_hosts.add(r.bind_host.lower())
        if name in allowed_hosts or name.endswith(".ts.net"):
            return True
        return False
    return allowed


def create_app(ctx: AppContext, manage_lifecycle: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if manage_lifecycle:
            await ctx.startup()
        try:
            yield
        finally:
            if manage_lifecycle:
                await ctx.shutdown()

    app = FastAPI(title="JARVIS", version=ctx.version, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    app.state.ctx = ctx
    app.state.host_allowed = make_host_checker(ctx)
    remote_port = ctx.settings.current.remote.port if ctx.settings.current.remote.enabled else None

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        host = request.headers.get("host", "")
        if not app.state.host_allowed(host):
            return JSONResponse({"detail": "host not allowed"}, status_code=400)
        server = request.scope.get("server")
        request.state.remote_listener = bool(remote_port and server and server[1] == remote_port and request.scope.get("jarvis_remote"))
        try:
            response: Response = await call_next(request)
        except Exception:
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse({"detail": "internal error"}, status_code=500)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
        if not request.url.path.startswith("/api/"):
            response.headers["Content-Security-Policy"] = CSP
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    from jarvis.api.routes import router as api_router
    from jarvis.api.ws import router as ws_router

    app.include_router(api_router)
    app.include_router(ws_router)

    if FRONTEND_DIR.exists():
        @app.get("/sw.js", include_in_schema=False)
        async def sw() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "sw.js", media_type="application/javascript",
                                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})

        app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
    return app


class _RemoteMarker:
    """ASGI wrapper that marks scopes arriving on the remote listener."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope["jarvis_remote"] = True
        await self.app(scope, receive, send)


def ensure_tls_cert(tls_dir: Path, hosts: list[str]) -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    tls_dir.mkdir(parents=True, exist_ok=True)
    cert, key = tls_dir / "cert.pem", tls_dir / "key.pem"
    if cert.exists() and key.exists():
        return cert, key
    pk = ec.generate_private_key(ec.SECP256R1())
    sans: list[x509.GeneralName] = [x509.DNSName("localhost")]
    for h in hosts:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(h)))
        except ValueError:
            if h:
                sans.append(x509.DNSName(h))
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS")])
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(pk.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
         .not_valid_after(now + datetime.timedelta(days=825)).add_extension(x509.SubjectAlternativeName(sans), critical=False)
         .sign(pk, hashes.SHA256()))
    key.write_bytes(pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    os.chmod(key, 0o600)
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    return cert, key


def port_free(host: str, port: int) -> bool:
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(fam, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


class ServerController:
    def __init__(self) -> None:
        self.servers: list[Any] = []

    def request_stop(self) -> None:
        for s in self.servers:
            s.should_exit = True


async def serve(ctx: AppContext, host: str | None = None, port: int | None = None, on_ready=None) -> None:
    import uvicorn

    s = ctx.settings.current
    host = host or s.server.host
    port = port or s.server.port
    if host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("binding the main listener to %s — the HUD is reachable from other machines (token auth still applies)", host)
    if not port_free(host, port):
        raise SystemExit(f"Port {port} on {host} is already in use. Is JARVIS already running? (jarvis status) "
                         f"Or choose another port: jarvis serve --port {port + 1}")
    app = create_app(ctx)
    controller = ServerController()
    app.state.server_controller = controller
    cfg = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False, lifespan="on",
                         ws_ping_interval=20, ws_ping_timeout=20, timeout_graceful_shutdown=5)
    main_server = uvicorn.Server(cfg)
    controller.servers.append(main_server)
    servers = [main_server.serve()]
    r = s.remote
    if r.enabled and r.bind_host:
        if r.bind_host in ("0.0.0.0", "::"):
            log.error("refusing remote bind to all interfaces; set remote.bind_host to your Tailscale/LAN IP")
        else:
            kwargs: dict[str, Any] = {}
            if r.tls:
                cert, key = ensure_tls_cert(ctx.paths.tls, [r.bind_host] + list(r.allowed_hosts))
                kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
            rcfg = uvicorn.Config(_RemoteMarker(app), host=r.bind_host, port=r.port, log_level="warning", access_log=False,
                                  lifespan="off", ws_ping_interval=20, ws_ping_timeout=20, **kwargs)
            rserver = uvicorn.Server(rcfg)
            controller.servers.append(rserver)
            servers.append(rserver.serve())
            log.info("remote listener on %s://%s:%d", "https" if r.tls else "http", r.bind_host, r.port)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, controller.request_stop)
        except (NotImplementedError, RuntimeError):
            pass

    async def ready_watch() -> None:
        while not main_server.started:
            await asyncio.sleep(0.1)
        log.info("HUD available at http://%s:%d/", "127.0.0.1" if host in ("127.0.0.1", "0.0.0.0") else host, port)
        if on_ready:
            on_ready(host, port)

    watcher = asyncio.create_task(ready_watch())
    try:
        await asyncio.gather(*servers)
    finally:
        watcher.cancel()
