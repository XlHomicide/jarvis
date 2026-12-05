from fastapi.testclient import TestClient

from backend.api.app import app
from core.config import settings

H = {"Authorization": f"Bearer {settings.desktop_token}"}


def client():
    return TestClient(app, client=("127.0.0.1", 5000))


def test_health_public():
    with client() as c:
        assert c.get("/api/health").json()["status"] == "ok"


def test_auth_required_and_proxy_rejected():
    with client() as c:
        assert c.get("/api/status").status_code == 401
        assert c.get("/api/me", headers=H).status_code == 200
        assert c.get("/api/me", headers={**H, "X-Forwarded-For": "1.2.3.4"}).status_code == 401


def test_evolution_endpoints():
    with client() as c:
        o = c.get("/api/evolution/overview", headers=H).json()
        assert o["autonomy"]["mode"] in (1, 2, 3, 4) and "capabilities" in o
        assert c.get("/api/evolution/capabilities?kind=agent", headers=H).status_code == 200
        m = c.get("/api/evolution/marketplace", headers=H).json()
        assert {"system-uptime", "website-monitor"} <= {e["id"] for e in m["extensions"]}
        assert c.get("/api/evolution/security", headers=H).json()["sandbox"]["backend"] in ("bwrap", "unshare", "none")
        assert c.put("/api/evolution/autonomy", json={"mode": 9}, headers=H).status_code == 400


def test_remote_cannot_escalate():
    from security import auth
    if not auth.db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
        auth.create_user("remoteowner", "remote-password-123")
    tok = auth.issue_token("remoteowner", "owner", "remote")
    R = {"Authorization": f"Bearer {tok}"}
    with TestClient(app, client=("100.64.0.9", 5000)) as c:
        assert c.put("/api/evolution/autonomy", json={"mode": 1}, headers=H).status_code == 401  # desktop token off-host
    with client() as c:
        assert c.put("/api/evolution/autonomy", json={"mode": 1}, headers=H).status_code == 200
    with TestClient(app, client=("100.64.0.9", 5000)) as c:
        assert c.get("/api/evolution/overview", headers=R).status_code == 200
        assert c.put("/api/evolution/autonomy", json={"mode": 3}, headers=R).status_code == 403
        assert c.put("/api/evolution/repositories", json={"repositories": []}, headers=R).status_code == 403
        assert c.put("/api/evolution/updates/settings", json={"policy": "auto"}, headers=R).status_code == 403
        assert c.put("/api/settings/secrets", json={"secrets": {}}, headers=R).status_code == 403
    with client() as c:
        assert c.put("/api/evolution/autonomy", json={"mode": 2}, headers=H).status_code == 200
