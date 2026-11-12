"""Open searches/sites in the user's browser."""

from urllib.parse import quote_plus


def setup(api):
    @api.tool("search", "Open a web search for a query in the default browser.")
    async def search(ctx, query: str):
        url = api.config("search_engine").replace("{q}", quote_plus(query))
        res = await api.app.desktop.open_path(url)
        return api.ToolResult(bool(res.get("ok")), res.get("summary") or f"searching for {query}", res,
                              error=res.get("error", ""), verified=res.get("verified"))
