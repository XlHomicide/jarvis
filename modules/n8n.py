"""n8n – workflow automation via its public REST API (X-N8N-API-KEY) and webhook triggers.

Local install (no sudo): ``npm install n8n`` into <data>/modules/n8n, user unit ``jarvis-mod-n8n.service`` on
127.0.0.1:5678. JARVIS creates the owner account (random password, stored encrypted) and an API key.
Or connect an existing n8n with URL + API key (Settings → n8n API).

Security: workflows can send email, call external services, etc. Running a workflow the owner has not marked
as approved needs approval; creating/changing/deleting workflows needs approval.
"""
from __future__ import annotations

import secrets as pysecrets
import subprocess
import time

import httpx

from modules.base import MODULES_DIR, Field, Module, ModuleError, run_logged, write_unit
from modules.manager import manager

HOME = MODULES_DIR / "n8n"
BIN = HOME / "node_modules" / ".bin" / "n8n"
LOCAL_URL = "http://127.0.0.1:5678"
OWNER_EMAIL = "jarvis@jarvis.local"


class N8n(Module):
    id = "n8n"
    name = "n8n"
    description = "Workflow automation: list, create, activate and run workflows that connect external services."
    homepage = "https://n8n.io/"
    kind = "hybrid"
    service_unit = "jarvis-mod-n8n.service"
    memory_max = "1500M"
    agent = "automation"
    update_source = ("npm", "n8n")
    requirements = "Node.js ≥ 24 (present). Local install ≈ 700 MB, ~300 MB RAM. Or an existing n8n + API key."
    fields = [
        Field("url", "n8n URL", default=LOCAL_URL, kind="url"),
        Field("api_key", "n8n API key", secret=True, help="n8n → Settings → n8n API. Created automatically for a local install."),
        Field("approved_workflows", "Approved workflow IDs", kind="list", desktop_only=True, default=[],
              help="Workflows JARVIS may run without asking each time."),
    ]

    def url(self):
        return str(self.cfg("url")).rstrip("/")

    def local(self):
        return self.url() == LOCAL_URL

    def api(self, method, path, body=None, params=None, timeout=30):
        r = httpx.request(method, f"{self.url()}/api/v1/{path.lstrip('/')}", json=body, params=params, timeout=timeout,
                          headers={"X-N8N-API-KEY": self.cfg("api_key"), "Accept": "application/json"})
        if r.status_code == 401:
            raise ModuleError("n8n rejected the API key (401)")
        if r.status_code >= 400:
            raise ModuleError(f"n8n {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def check_installed(self):
        if not self.local():
            return True, "external instance"
        return (True, f"n8n at {BIN}") if BIN.exists() else (False, "local n8n not installed")

    def check_running(self):
        return super().check_running() if self.local() else (None, "external instance")

    def check_connection(self):
        httpx.get(f"{self.url()}/healthz", timeout=5).raise_for_status()
        wf = self.api("GET", "workflows", params={"limit": 250}).get("data", [])
        return True, f"API authenticated – {len(wf)} workflow(s), {sum(1 for w in wf if w.get('active'))} active"

    def version(self):
        import json
        pkg = HOME / "node_modules/n8n/package.json"
        return json.loads(pkg.read_text())["version"] if pkg.exists() else None

    # ------------------------------------------------------------- operations
    def workflows(self):
        return [{"id": w["id"], "name": w["name"], "active": w.get("active"), "updated": w.get("updatedAt"),
                 "nodes": [n["type"].split(".")[-1] for n in w.get("nodes", [])],
                 "approved": w["id"] in (self.cfg("approved_workflows") or []),
                 "webhooks": self._webhooks(w)} for w in self.api("GET", "workflows", params={"limit": 250}).get("data", [])]

    @staticmethod
    def _webhooks(w):
        return [{"path": n["parameters"].get("path"), "method": n["parameters"].get("httpMethod", "GET")}
                for n in w.get("nodes", []) if n.get("type") == "n8n-nodes-base.webhook" and n.get("parameters", {}).get("path")]

    def run(self, workflow_id: str, payload: dict | None = None) -> dict:
        w = self.api("GET", f"workflows/{workflow_id}")
        hooks = self._webhooks(w)
        if not hooks:
            raise ModuleError(f"Workflow '{w['name']}' has no Webhook trigger, so it cannot be started by JARVIS. "
                              "Add a Webhook node (or run it from n8n's editor).")
        if not w.get("active"):
            self.api("POST", f"workflows/{workflow_id}/activate")
            time.sleep(1)
        h = hooks[0]
        method = (h["method"] or "GET").upper()
        r = httpx.request(method, f"{self.url()}/webhook/{h['path']}", timeout=120,
                          **({"params": payload} if method == "GET" else {"json": payload or {}}))
        try:
            body = r.json()
        except Exception:
            body = r.text[:4000]
        if r.status_code >= 400:
            raise ModuleError(f"Workflow '{w['name']}' failed ({r.status_code}): {str(body)[:400]}")
        ex = self.api("GET", "executions", params={"workflowId": workflow_id, "limit": 1}).get("data", [])
        return {"workflow": w["name"], "status_code": r.status_code, "response": body,
                "execution": ex[0] if ex else None}

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 700,
                "steps": [f"npm install n8n into {HOME}", f"Create and start user service {self.service_unit} (127.0.0.1:5678, telemetry off)",
                          "Create owner account (random password, stored encrypted) and an API key"],
                "notes": "Or connect an existing n8n: set URL and API key."}

    def install(self, progress):
        HOME.mkdir(parents=True, exist_ok=True)
        if not (HOME / "package.json").exists():
            (HOME / "package.json").write_text('{"name": "jarvis-n8n", "private": true}\n')
        run_logged(["npm", "install", "--no-audit", "--no-fund", "--omit=dev", "n8n@latest"], progress, cwd=HOME, timeout=5400)
        self._unit()
        run_logged(["systemctl", "--user", "enable", "--now", self.service_unit], progress)
        self.set_cfg({"url": LOCAL_URL})
        self._wait(progress)
        if not self.cfg("api_key"):
            self.setup_owner(progress)
        return {"installed": self.version()}

    def update(self, progress):
        before = self.version()
        run_logged(["npm", "install", "--no-audit", "--no-fund", "--omit=dev", "n8n@latest"], progress, cwd=HOME, timeout=5400)
        self.restart()
        self._wait(progress)
        return {"from": before, "to": self.version()}

    def _unit(self):
        write_unit(self.service_unit, "n8n workflow automation (managed by JARVIS)", f"{BIN} start", workdir=HOME, env={
            "N8N_LISTEN_ADDRESS": "127.0.0.1", "N8N_HOST": "127.0.0.1", "N8N_PORT": "5678", "N8N_PROTOCOL": "http",
            "N8N_USER_FOLDER": str(HOME / "data"), "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
            "N8N_PERSONALIZATION_ENABLED": "false", "N8N_SECURE_COOKIE": "false", "N8N_PUBLIC_API_SWAGGERUI_DISABLED": "true",
            "WEBHOOK_URL": LOCAL_URL + "/", "NODE_OPTIONS": "--max-old-space-size=768"}, memory_max=self.memory_max)

    def _wait(self, progress, secs=300):
        t0 = time.time()
        while time.time() - t0 < secs:
            try:
                if httpx.get(f"{LOCAL_URL}/healthz", timeout=3).status_code == 200:
                    progress(f"n8n is up after {int(time.time() - t0)}s")
                    return
            except Exception:
                pass
            time.sleep(2)
        raise ModuleError("n8n did not start – journalctl --user -u " + self.service_unit)

    def setup_owner(self, progress):
        from security.secrets import secret_store
        password = "J" + pysecrets.token_urlsafe(16) + "9a"   # n8n: ≥8 chars, a number and a capital letter
        with httpx.Client(base_url=LOCAL_URL, timeout=30) as c:
            r = c.post("/rest/owner/setup", json={"email": OWNER_EMAIL, "firstName": "JARVIS", "lastName": "Owner",
                                                   "password": password})
            if r.status_code >= 400:
                raise ModuleError(f"n8n owner setup failed ({r.status_code}): {r.text[:300]} – if n8n already has an owner, "
                                  "create an API key in n8n Settings → n8n API and paste it here")
            secret_store.set(f"module.{self.id}.owner_password", password)
            scopes = c.get("/rest/api-keys/scopes")
            body = {"label": "JARVIS", "expiresAt": None}
            if scopes.status_code == 200:
                body["scopes"] = scopes.json().get("data", [])
            k = c.post("/rest/api-keys", json=body)
            if k.status_code >= 400:
                raise ModuleError(f"API key creation failed ({k.status_code}): {k.text[:300]}")
            d = k.json().get("data", {})
            self.set_cfg({"api_key": d.get("rawApiKey") or d.get("apiKey")})
        progress(f"Owner {OWNER_EMAIL} created (password stored encrypted) and API key saved")

    def instructions(self):
        return ("Install for a local n8n (no sudo), or set URL + API key of an existing instance. Editor: "
                f"{LOCAL_URL} – login {OWNER_EMAIL}, password via Reveal owner password (desktop). JARVIS starts workflows "
                "through their Webhook trigger; add workflow IDs to 'Approved workflow IDs' to let JARVIS run them without asking.")

    def selftest(self):
        """Create a webhook workflow, run it, check the response, delete it."""
        path = "jarvis-selftest-" + pysecrets.token_hex(4)
        wf = self.api("POST", "workflows", {
            "name": "JARVIS self-test (temporary)", "settings": {"executionOrder": "v1"}, "connections": {
                "Webhook": {"main": [[{"node": "Respond", "type": "main", "index": 0}]]}},
            "nodes": [
                {"name": "Webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2, "position": [0, 0],
                 "webhookId": path, "parameters": {"path": path, "httpMethod": "POST", "responseMode": "responseNode"}},
                {"name": "Respond", "type": "n8n-nodes-base.respondToWebhook", "typeVersion": 1.1, "position": [300, 0],
                 "parameters": {"respondWith": "json", "responseBody": "={{ { \"echo\": $json.body.ping, \"ok\": true } }}"}}]})
        try:
            out = self.run(wf["id"], {"ping": "pong"})
            ok = isinstance(out["response"], dict) and out["response"].get("echo") == "pong"
            return {"ok": ok, "detail": f"workflow {wf['id']} ran via webhook → {out['response']}"}
        finally:
            self.api("DELETE", f"workflows/{wf['id']}")


mod = manager.register(N8n())


def _run_risk(a):
    if str(a.get("workflow_id")) in [str(x) for x in (mod.cfg("approved_workflows") or [])]:
        return "safe", "Workflow is on the owner's approved list."
    return "dangerous", "Runs an n8n workflow that is not on the approved list (it may contact external services)."


@manager.tool("n8n", "n8n_list_workflows", "List n8n automation workflows (id, name, active, nodes, webhook triggers, approved).")
def n8n_list_workflows(a):
    return mod.workflows()


@manager.tool("n8n", "n8n_run_workflow", "Run an n8n workflow by id (through its Webhook trigger), optionally with a JSON payload. Returns the workflow's response and execution status.",
              {"properties": {"workflow_id": {"type": "string"}, "payload": {"type": "object"}}, "required": ["workflow_id"]}, risk=_run_risk)
def n8n_run_workflow(a):
    return mod.run(str(a["workflow_id"]), a.get("payload"))


@manager.tool("n8n", "n8n_executions", "Recent n8n workflow executions (status, start/stop time), optionally for one workflow.",
              {"properties": {"workflow_id": {"type": "string"}, "limit": {"type": "integer"}}})
def n8n_executions(a):
    p = {"limit": int(a.get("limit", 20))}
    if a.get("workflow_id"):
        p["workflowId"] = a["workflow_id"]
    return [{"id": e["id"], "workflow_id": e.get("workflowId"), "status": e.get("status"), "mode": e.get("mode"),
             "started": e.get("startedAt"), "stopped": e.get("stoppedAt")} for e in mod.api("GET", "executions", params=p).get("data", [])]


@manager.tool("n8n", "n8n_create_workflow", "Create an n8n workflow from nodes and connections (n8n workflow JSON). Use a Webhook trigger node so JARVIS can start it.",
              {"properties": {"name": {"type": "string"}, "nodes": {"type": "array", "items": {"type": "object"}},
                              "connections": {"type": "object"}}, "required": ["name", "nodes", "connections"]}, risk="dangerous")
def n8n_create_workflow(a):
    w = mod.api("POST", "workflows", {"name": a["name"], "nodes": a["nodes"], "connections": a["connections"],
                                       "settings": {"executionOrder": "v1"}})
    return {"created": w["id"], "name": w["name"]}


@manager.tool("n8n", "n8n_set_active", "Activate or deactivate an n8n workflow.",
              {"properties": {"workflow_id": {"type": "string"}, "active": {"type": "boolean"}}, "required": ["workflow_id", "active"]}, risk="moderate")
def n8n_set_active(a):
    mod.api("POST", f"workflows/{a['workflow_id']}/{'activate' if a['active'] else 'deactivate'}")
    return {"workflow_id": a["workflow_id"], "active": a["active"]}


@manager.tool("n8n", "n8n_delete_workflow", "Delete an n8n workflow.",
              {"properties": {"workflow_id": {"type": "string"}}, "required": ["workflow_id"]}, risk="dangerous")
def n8n_delete_workflow(a):
    mod.api("DELETE", f"workflows/{a['workflow_id']}")
    return {"deleted": a["workflow_id"]}
