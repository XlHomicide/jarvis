"""Media control through MPRIS (playerctl) — works with Spotify, browsers, VLC, etc."""

from jarvis.services.terminal import run_exec


def setup(api):
    async def pctl(*args):
        player = api.config("preferred_player")
        argv = ["playerctl"] + (["-p", player] if player else []) + list(args)
        rc, out, err = await run_exec(argv, timeout=8)
        if rc != 0 and player and "No players found" in (err + out):
            rc, out, err = await run_exec(["playerctl"] + list(args), timeout=8)
        return rc, out.strip(), err.strip()

    @api.tool("control", "Play, pause, toggle, next, previous or stop media playback (Spotify or any MPRIS player).",
              params={"action": "play | pause | play-pause | next | previous | stop"})
    async def control(ctx, action: str):
        if action not in ("play", "pause", "play-pause", "next", "previous", "stop"):
            return api.ToolResult.fail("unknown action")
        rc, out, err = await pctl(action)
        if rc != 0:
            return api.ToolResult.fail(err or "no media player is running")
        rc2, status, _ = await pctl("status")
        return api.ToolResult(True, f"{action} → player is {status or 'unknown'}", {"status": status}, verified=rc2 == 0)

    @api.tool("now_playing", "What is currently playing.")
    async def now_playing(ctx):
        rc, out, err = await pctl("metadata", "--format", "{{status}}|{{artist}}|{{title}}|{{album}}|{{playerName}}")
        if rc != 0:
            return api.ToolResult.fail(err or "no media player is running")
        status, artist, title, album, player = (out.split("|") + [""] * 5)[:5]
        return api.ToolResult(True, f"{status}: {artist} — {title}", {"status": status, "artist": artist, "title": title,
                                                                      "album": album, "player": player})

    @api.tool("volume", "Set media player volume (0-100).")
    async def volume(ctx, percent: int):
        rc, out, err = await pctl("volume", f"{max(0, min(100, percent)) / 100:.2f}")
        return api.ToolResult(rc == 0, f"volume {percent}%", error=err if rc else "")


async def health(api):
    rc, out, err = await run_exec(["playerctl", "-l"], timeout=5)
    players = [p for p in out.split() if p]
    return {"status": "ok", "detail": f"players: {', '.join(players)}" if players else "playerctl ready (no player running)"}
