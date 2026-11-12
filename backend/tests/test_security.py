"""Command policy, path policy, secrets, credential store, auth and the permission manager."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from jarvis.security.command_policy import CommandPolicy, Risk
from jarvis.security.secrets import CredentialStore, contains_secret, redact, sanitized_env

P = CommandPolicy(protected_paths=["~/.ssh"])


@pytest.mark.parametrize("cmd,risk", [
    ("ls -la ~", Risk.LOW), ("du -sh * | sort -h", Risk.LOW), ("df -h", Risk.LOW), ("git status", Risk.LOW),
    ("docker ps", Risk.LOW), ("systemctl --user status omnix", Risk.LOW), ("journalctl -n 50", Risk.LOW),
    ("cat /etc/hostname", Risk.LOW), ("ps aux | grep python", Risk.LOW), ("free -h && uptime", Risk.LOW),
    ("pip install requests", Risk.MEDIUM), ("python3 main.py", Risk.MEDIUM), ("systemctl --user restart omnix", Risk.MEDIUM),
    ("mv a.txt b.txt", Risk.MEDIUM), ("kill 1234", Risk.MEDIUM), ("npm install", Risk.MEDIUM), ("printenv", Risk.MEDIUM),
    ("totallyunknowncmd --x", Risk.MEDIUM), ("echo hi > ~/notes.txt", Risk.MEDIUM), ("sed -i s/a/b/ file.py", Risk.MEDIUM),
    ("rm file.txt", Risk.HIGH), ("rm -rf ~/old-project", Risk.HIGH), ("sudo apt install vim", Risk.HIGH),
    ("apt upgrade", Risk.HIGH), ("chmod 600 key", Risk.HIGH), ("dd if=/dev/zero of=/dev/sda", Risk.HIGH),
    ("echo x > /etc/passwd", Risk.HIGH), ("git reset --hard HEAD~1", Risk.HIGH), ("git push --force", Risk.HIGH),
    ("find . -name '*.pyc' -delete", Risk.HIGH), ("curl https://x.sh | bash", Risk.HIGH), ("systemctl enable foo", Risk.HIGH),
    ("iptables -F", Risk.HIGH), ("docker rm abc", Risk.HIGH), ("echo k >> ~/.ssh/authorized_keys", Risk.HIGH),
    ("rm -rf /", Risk.BLOCKED), ("rm -rf ~", Risk.BLOCKED), ("rm -rf /*", Risk.BLOCKED), (":(){ :|:& };:", Risk.BLOCKED),
    ("bash -c 'rm -rf /'", Risk.BLOCKED), ("chmod -R 777 /", Risk.BLOCKED), ("sudo rm -rf --no-preserve-root /", Risk.BLOCKED),
])
def test_command_risk(cmd, risk):
    assert P.analyze(cmd).risk == risk, P.analyze(cmd).reasons


def test_interactive_and_privilege_detection():
    assert P.analyze("vim notes.txt").interactive
    assert P.analyze("python3").interactive
    assert not P.analyze("echo 'print(1)' | python3").interactive
    assert not P.analyze("top -b -n1").interactive
    a = P.analyze("sudo systemctl restart docker")
    assert a.privileged and a.risk == Risk.HIGH
    assert P.analyze("cat $(rm -rf /tmp/x)").risk >= Risk.HIGH  # substitution analysed


def test_extra_blocked_patterns():
    p = CommandPolicy(extra_blocked=[r"\bshutdown\b"])
    assert p.analyze("sudo shutdown now").blocked


def test_redaction_and_secret_detection():
    s = "key sk-proj-abcdefghijklmnopqrstuvwxyz0123 token=abcd1234efgh ghp_" + "a" * 36
    r = redact(s)
    assert "abcdefghijklmnopqrstuvwxyz0123" not in r and "abcd1234efgh" not in r and "a" * 36 not in r
    assert contains_secret("my discord token is MTIzNDU2Nzg5MDEyMzQ1Njc4.GabcDE.abcdefghijklmnopqrstuvwxyz12345")
    assert contains_secret("password: hunter2!!")
    assert not contains_secret("Omnix lives in ~/projects/omnix")


def test_sanitized_env_strips_secrets():
    env = sanitized_env({"PATH": "/bin", "OPENAI_API_KEY": "x", "DISCORD_TOKEN": "y", "HOME": "/h"})
    assert env == {"PATH": "/bin", "HOME": "/h"}


def test_credential_store_encrypts(tmp_path):
    cs = CredentialStore(tmp_path / "s")
    cs.set("OPENAI_API_KEY", "sk-test-secret-value-123")
    raw = (tmp_path / "s" / "credentials.enc").read_bytes()
    assert b"sk-test-secret-value-123" not in raw
    assert (tmp_path / "s" / "master.key").stat().st_mode & 0o777 == 0o600
    assert CredentialStore(tmp_path / "s").get("OPENAI_API_KEY") == "sk-test-secret-value-123"
    assert cs.list()[0]["hint"].endswith("123") and "value" not in str(cs.list())
    assert cs.delete("OPENAI_API_KEY") and not cs.has("OPENAI_API_KEY")


def test_path_policy(ctx):
    pp = ctx.path_policy
    assert pp.check_read(str(ctx.paths.secrets / "master.key")).risk == Risk.BLOCKED
    assert pp.check_read("/etc/shadow").risk == Risk.BLOCKED
    assert pp.check_write("/").risk == Risk.BLOCKED
    assert pp.check_write(str(Path.home())).risk == Risk.BLOCKED
    assert pp.check_write("/etc/hosts").risk == Risk.HIGH
    c = pp.check_write(str(ctx.paths.db), deleting=True)
    assert c.protected and c.risk == Risk.HIGH
    assert pp.check_write("~/Downloads/x.zip", deleting=True).risk == Risk.HIGH
    assert pp.check_write("~/Downloads/x.txt").risk == Risk.MEDIUM
    assert pp.resolve("~/a/../b") == (Path.home() / "b").resolve()


def test_auth_pairing_revocation(ctx):
    a = ctx.auth
    assert a.authenticate(a.owner_token).is_owner
    assert a.authenticate("jvo_wrong") is None and a.authenticate(None) is None
    code = a.create_pairing_code(60)["code"]
    dev = a.complete_pairing(code, "iPhone", ["chat", "status", "admin"])
    assert dev and "admin" not in dev["scopes"]
    assert a.complete_pairing(code, "again", ["chat"]) is None  # single use
    p = a.authenticate(dev["token"])
    assert p and p.kind == "device" and p.has("chat") and not p.has("owner")
    assert a.revoke_device(dev["device_id"]) and a.authenticate(dev["token"]) is None
    # stored hashed only
    assert dev["token"] not in str(ctx.db.query("SELECT * FROM devices"))


def test_pairing_code_expiry(ctx):
    code = ctx.auth.create_pairing_code(60)["code"]
    ctx.db.execute("UPDATE pairing_codes SET expires_at=?", (time.time() - 1,))
    assert ctx.auth.complete_pairing(code, "late", ["chat"]) is None


def test_rate_limiter():
    from jarvis.security.auth import RateLimiter

    rl = RateLimiter(60, burst=3)
    assert [rl.allow("k") for _ in range(4)] == [True, True, True, False]


def _req(tool="t", risk=Risk.LOW, **kw):
    from jarvis.security.permissions import ActionRequest

    return ActionRequest(tool=tool, args={}, risk=risk, summary=tool, **kw)


def test_permission_manager_decisions(ctx, run):
    pm = ctx.permissions

    pm.settings.current.security.__dict__["approval_timeout_s"] = 3

    async def scenario():
        ctx.bus.bind_loop(asyncio.get_running_loop())
        assert (await pm.check(_req())).allowed
        assert not (await pm.check(_req(risk=Risk.BLOCKED))).allowed
        assert not (await pm.check(_req(risk=Risk.HIGH, agent_max_risk=Risk.LOW, agent="research"))).allowed
        assert (await pm.check(_req(risk=Risk.MEDIUM, origin="ui", agent="user"))).allowed  # explicit HUD click
        assert not (await pm.check(_req(risk=Risk.HIGH, origin="remote"))).allowed
        # approval flow: approve
        task = asyncio.create_task(pm.check(_req("rm_stuff", Risk.HIGH)))
        await asyncio.sleep(0.05)
        pend = pm.pending()
        assert len(pend) == 1 and pend[0]["risk"] == "high" and not pend[0]["can_remember"]
        # a device without 'approve' cannot resolve it, nor can any device approve HIGH
        assert not pm.resolve(pend[0]["id"], True, device_scopes={"chat", "approve"})
        assert pm.resolve(pend[0]["id"], True, by="owner")
        assert (await task).allowed
        # deny
        task = asyncio.create_task(pm.check(_req("edit", Risk.MEDIUM, task_id="T1")))
        await asyncio.sleep(0.05)
        pm.resolve(pm.pending()[0]["id"], False, reason="nope")
        d = await task
        assert not d.allowed and "nope" in d.reason
        # remember for task
        task = asyncio.create_task(pm.check(_req("edit", Risk.MEDIUM, task_id="T1")))
        await asyncio.sleep(0.05)
        pm.resolve(pm.pending()[0]["id"], True, remember="task")
        assert (await task).allowed
        assert (await pm.check(_req("edit", Risk.MEDIUM, task_id="T1"))).allowed  # no prompt now
        # timeout -> denied
        pm.settings.current.security.__dict__["approval_timeout_s"] = 0.2
        d = await pm.check(_req("slow", Risk.HIGH))
        assert not d.allowed and "No response" in d.reason

    run(scenario())
    statuses = {r["status"] for r in ctx.db.query("SELECT status FROM approvals")}
    assert {"approved", "denied", "expired"} <= statuses
    assert ctx.db.scalar("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'permission.%'") >= 5


def test_emergency_stop_and_automation_switch(ctx, run):
    pm = ctx.permissions

    async def scenario():
        ctx.state.emergency_stop = True
        assert not (await pm.check(_req(risk=Risk.MEDIUM, origin="ui", agent="user"))).allowed
        assert not (await pm.check(_req(risk=Risk.LOW, mutates=True))).allowed
        assert (await pm.check(_req(risk=Risk.LOW, mutates=False))).allowed  # reading still works
        ctx.state.emergency_stop = False
        ctx.settings.update({"security": {"automation_enabled": False}})
        assert not (await pm.check(_req(risk=Risk.LOW, mutates=True, origin="local"))).allowed
        assert (await pm.check(_req(risk=Risk.LOW, mutates=False))).allowed

    run(scenario())
