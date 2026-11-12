"""Forward JARVIS notifications to ntfy (phone push)."""

from jarvis.core.http import httpx

LEVELS = {"info": 0, "success": 0, "warning": 1, "error": 2, "critical": 3}
PRIORITY = {0: "default", 1: "high", 2: "high", 3: "urgent"}


def setup(api):
    async def push(title: str, message: str, level: str = "info") -> tuple[bool, str]:
        topic = api.config("topic")
        if not topic:
            return False, "ntfy topic is not configured"
        headers = {"Title": title[:200].encode("utf-8", "replace").decode("latin-1", "replace"),
                   "Priority": PRIORITY[LEVELS.get(level, 0)], "Tags": "robot"}
        token = api.secret("access_token")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{api.config('server').rstrip('/')}/{topic}", content=message[:3000].encode(), headers=headers)
            return r.status_code < 300, f"HTTP {r.status_code}"
        except httpx.HTTPError as exc:
            return False, str(exc)

    async def forward(item):
        if LEVELS.get(item["level"], 0) >= LEVELS.get(api.config("min_level"), 1):
            await push(f"JARVIS: {item['title']}", item.get("body") or item["title"], item["level"])

    api.on_notification(forward)

    @api.tool("send", "Send a push notification to the user's phone via ntfy.")
    async def send(ctx, title: str, message: str):
        ok, detail = await push(title, message)
        return api.ToolResult(ok, "push sent" if ok else "", {"detail": detail}, error="" if ok else detail, verified=ok)


async def health(api):
    if not api.config("topic"):
        return {"status": "unconfigured", "detail": "set a private topic name in Configure"}
    return {"status": "ok", "detail": f"forwarding {api.config('min_level')}+ alerts to {api.config('server')}"}
