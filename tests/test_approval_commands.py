"""Approve/deny by typing or speaking – same approval system as the buttons, never guessed, never twice."""
import threading

import pytest

import core.orchestration.registry as regmod
from core.intelligence import approval_commands as ac
from core.orchestration.registry import Registry
from database.db import db
from security.auth import Principal


@pytest.fixture
def reg(monkeypatch):
    db.execute("UPDATE approvals SET status='rejected' WHERE status='pending'")
    r = Registry()
    r.agent("t", "Test", "test")
    ran = []

    @r.tool("t", "risky", "dangerous", risk="dangerous")
    def risky(a):
        ran.append(a.get("n"))
        return "done"
    monkeypatch.setattr(regmod, "registry", r)
    return r, ran


def ask(r, remote, n=1):
    return r.execute("risky", {"n": n}, remote)["approval_id"]


def test_parser_is_strict():
    assert ac.parse("JARVIS, approve.") == (True, None)
    assert ac.parse("DENY") == (False, None)
    assert ac.parse("approve number forty one") == (True, 41)
    assert ac.parse("hey jarvis reject #40") == (False, 40)
    for t in ("yes", "ok", "sure", "approve the plan and then deploy it", "approve 4 and 5", "I don't approve of that"):
        assert ac.parse(t) is None, t


def test_text_approval_runs_action_and_records_method(reg, remote, desktop):
    r, ran = reg
    aid = ask(r, remote)
    reply = ac.handle("APPROVE", desktop, "desktop", voice=False)
    assert f"Approved #{aid}" in reply and "done" in reply and ran == [1]
    ap = r.get_approval(aid)
    assert ap["status"] == "completed" and ap["decided_via"] == "text"


def test_voice_denial(reg, remote, desktop):
    r, ran = reg
    aid = ask(r, remote)
    reply = ac.handle("Jarvis, deny.", desktop, "desktop", voice=True)
    assert reply.startswith(f"Denied #{aid}") and ran == []
    assert r.get_approval(aid)["decided_via"] == "voice" and r.get_approval(aid)["status"] == "rejected"


def test_ambiguous_when_several_waiting(reg, remote, desktop):
    r, ran = reg
    a1, a2 = ask(r, remote, 1), ask(r, remote, 2)
    reply = ac.handle("approve", desktop, "desktop", voice=True)
    assert "won't guess" in reply and ran == []
    assert ac.handle(f"approve {a1}", desktop, "desktop", voice=True).startswith(f"Approved #{a1}")
    assert ran == [1] and r.get_approval(a2)["status"] == "pending"


def test_no_duplicate_approval(reg, remote, desktop):
    r, ran = reg
    aid = ask(r, remote)
    r.decide(aid, True, desktop, via="button")
    assert "not waiting" in ac.handle(f"approve {aid}", desktop, "desktop", voice=False) or \
        "nothing waiting" in ac.handle(f"approve {aid}", desktop, "desktop", voice=False)
    with pytest.raises(ValueError):
        r.decide(aid, True, desktop)
    assert ran == [1]


def test_simultaneous_decisions_run_once(reg, remote, desktop):
    r, ran = reg
    aid = ask(r, remote)
    errs = []

    def go():
        try:
            r.decide(aid, True, desktop, via="button")
        except ValueError as e:
            errs.append(e)
    ts = [threading.Thread(target=go) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert ran == [1] and len(errs) == 4


def test_blocked_channels_and_ai_cannot_approve(reg, remote, desktop):
    r, ran = reg
    ask(r, remote)
    assert ac.handle("approve", Principal(username="owner", client="remote"), "phone", voice=True) is None
    assert ac.handle("approve", Principal(username="jarvis", client="system"), None, voice=False) is None
    assert ran == []


def test_nothing_pending(reg, desktop):
    assert "nothing waiting" in ac.handle("approve", desktop, "desktop", voice=False)


def test_chat_short_circuits_without_ai(reg, remote, desktop):
    from core.intelligence import engine
    r, ran = reg
    aid = ask(r, remote)
    out = engine.chat("JARVIS, approve.", desktop, voice=False)        # no API key in tests: AI is never called
    assert out["model"] == "jarvis:approvals" and f"#{aid}" in out["reply"] and ran == [1]
