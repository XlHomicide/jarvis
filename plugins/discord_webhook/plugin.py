"""Forward JARVIS alerts to a Discord channel webhook."""

from jarvis.core.http import httpx

LEVELS = {"info": 0, "success": 0, "warning": 1, "error": 2, "critical": 3}
COLOURS = {0: 0x19E6FF, 1: 0xFFB547, 2: 0xFF4D61, 3: 0xFF0033}


def setup(api):
    async def post(title: str, body: str, level: str = "info") -> tuple[bool, str]:
        url = api.secret("webhook_url")
        if not url or not url.startswith("https://discord.com/api/webhooks/"):
            return False, "webhook URL not configured"
        payload = {"username": "JARVIS", "embeds": [{"title": title[:250], "description": body[:3500],
                                                     "color": COLOURS[LEVELS.get(level, 0)]}]}
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(url, json=payload)
            return r.status_code < 300, f"HTTP {r.status_code}"
        except httpx.HTTPError as exc:
            return False, str(exc)

    async def forward(item):
        if LEVELS.get(item["level"], 0) >= LEVELS.get(api.config("min_level"), 2):
            await post(item["title"], item.get("body", ""), item["level"])

    api.on_notification(forward)

    @api.tool("post", "Post a message to the configured Discord alert channel.")
    async def post_tool(ctx, title: str, message: str):
        ok, detail = await post(title, message)
        return api.ToolResult(ok, "posted" if ok else "", {"detail": detail}, error="" if ok else detail, verified=ok)


async def health(api):
    if not api.secret("webhook_url"):
        return {"status": "unconfigured", "detail": "add the webhook URL secret in Configure"}
    return {"status": "ok", "detail": f"forwarding {api.config('min_level')}+ alerts"}
