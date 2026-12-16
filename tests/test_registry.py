from core.orchestration.registry import Registry, registry


def make():
    r = Registry()
    r.agent("t", "Test", "test agent")
    calls = []

    @r.tool("t", "safe_tool", "safe")
    def safe_tool(a):
        calls.append("safe")
        return {"x": 1}

    @r.tool("t", "risky", "dangerous", risk="dangerous")
    def risky(a):
        calls.append("risky")
        return "done"

    @r.tool("t", "mod", "moderate", risk="moderate")
    def mod(a):
        calls.append("mod")
        return "m"

    @r.tool("t", "percall", "per-call", {"properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
            risk=lambda a: ("forbidden", "no") if a["cmd"] == "bad" else ("safe", "ok"))
    def percall(a):
        return a["cmd"]

    @r.tool("t", "localonly", "local approval for protected", risk="dangerous",
            local_approval_only=lambda a: a.get("protected", False))
    def localonly(a):
        return "ran"
    return r, calls


def test_safe_runs(remote):
    r, calls = make()
    assert r.execute("safe_tool", {}, remote) == {"ok": True, "result": {"x": 1}}


def test_missing_args_and_unknown(remote):
    r, _ = make()
    assert "Missing" in r.execute("percall", {}, remote)["error"]
    assert "Unknown" in r.execute("nope", {}, remote)["error"]


def test_forbidden_refused(remote, desktop):
    r, _ = make()
    assert r.execute("percall", {"cmd": "bad"}, desktop)["refused"]


def test_moderate_local_vs_remote(remote, desktop):
    r, calls = make()
    assert r.execute("mod", {}, desktop)["ok"]
    res = r.execute("mod", {}, remote)
    assert res["pending_approval"] and calls == ["mod"]


def test_dangerous_needs_approval_then_runs(remote, desktop):
    r, calls = make()
    res = r.execute("risky", {}, desktop)
    assert res["pending_approval"] and "risky" not in calls
    out = r.decide(res["approval_id"], True, desktop)
    assert out["result"]["ok"] and calls == ["risky"]


def test_reject(remote, desktop):
    r, calls = make()
    res = r.execute("risky", {}, remote)
    out = r.decide(res["approval_id"], False, remote)
    assert out["result"]["rejected"] and calls == []


def test_per_call_local_approval_only(remote, desktop):
    r, _ = make()
    a = r.execute("localonly", {"protected": True}, remote)
    import pytest
    with pytest.raises(PermissionError):
        r.decide(a["approval_id"], True, remote)
    assert r.decide(a["approval_id"], True, desktop)["result"]["ok"]
    b = r.execute("localonly", {"protected": False}, remote)
    assert r.decide(b["approval_id"], True, remote)["result"]["ok"]


def test_core_catalogue():
    assert {"system", "files", "research", "developer", "personal", "market", "evolution"} <= set(registry.agents)
    assert registry.tools["execute_trade"].assess({})[0] == "forbidden"
    for name in ("install_extension", "deploy_upgrade", "remove_extension"):
        assert name in registry.tools
    # no AI tool may change autonomy or approve proposals
    assert not any(n in registry.tools for n in ("set_autonomy_mode", "approve_proposal", "decide_proposal"))


def test_root_and_sensitive_installs_are_desktop_approval_only():
    rc = registry.tools["run_command"]
    for cmd in ("sudo apt update", "ls && sudo rm x", "echo hi | su -c id", "pkexec id", "doas id"):
        assert rc.requires_local({"command": cmd}), cmd
    for cmd in ("ls -la", "pseudo-tool", "echo sudoku"):
        assert not rc.requires_local({"command": cmd}), cmd


def test_moderate_remote_auto_approved_and_surfaced_at_full_autonomy(remote, monkeypatch):
    from security.policy import set_general_autonomy_level
    import backend.services.notifications as notifications
    calls = []
    monkeypatch.setattr(notifications, "notify", lambda *a, **k: calls.append((a, k)))
    set_general_autonomy_level("full_autonomy")
    try:
        r, tool_calls = make()
        res = r.execute("mod", {}, remote)
        assert res["ok"] and tool_calls == ["mod"]
        assert any(k.get("category") == "autonomy" for _, k in calls)
    finally:
        set_general_autonomy_level("supervised")
    inst = registry.tools["install_extension"]
    assert inst.requires_local({"extension_id": "website-monitor", "source": "library"})   # network permission
    assert not inst.requires_local({"extension_id": "system-uptime", "source": "library"})  # read-only
    assert inst.requires_local({"extension_id": "x", "source": "https://example.com/index.json"})  # external
    assert inst.requires_local({"extension_id": "does-not-exist", "source": "library"})     # fails closed


def test_remote_cannot_approve_sudo(remote, desktop):
    import pytest
    res = registry.execute("run_command", {"command": "sudo -n true"}, remote)
    assert res["pending_approval"]
    with pytest.raises(PermissionError):
        registry.decide(res["approval_id"], True, remote)
    registry.decide(res["approval_id"], False, desktop)   # reject; never actually run sudo in tests
