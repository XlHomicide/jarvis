"""Website Monitor – uptime and latency checks for public websites."""
from jarvis_ext import PermissionDenied


def _normalise(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise ValueError("url is required")
    return url if url.startswith(("http://", "https://")) else "https://" + url


def register(api):
    def check(url):
        url = _normalise(url)
        try:
            r = api.http_get(url, timeout=15)
        except PermissionDenied:
            raise
        except Exception as exc:  # DNS failure, timeout, blocked address
            return {"url": url, "up": False, "error": str(exc)}
        status = int(r.get("status", 0))
        return {"url": url, "up": 200 <= status < 400, "status": status, "ms": r.get("elapsed_ms")}

    @api.tool("website_check", "Check whether a website is up and how fast it responds.",
              {"properties": {"url": {"type": "string"}}, "required": ["url"]})
    def website_check(args):
        return check(args.get("url"))

    @api.tool("website_watch", "Add or remove a website on the monitoring watch list, or list it.",
              {"properties": {"url": {"type": "string"}, "action": {"type": "string", "enum": ["add", "remove", "list"]}}})
    def website_watch(args):
        watch = api.storage_get("watch", {})
        action = args.get("action", "add" if args.get("url") else "list")
        if action == "list":
            return watch
        url = _normalise(args.get("url"))
        if action == "add":
            watch[url] = watch.get(url, {"up": None})
        elif action == "remove":
            if url not in watch:
                raise ValueError(f"{url} is not being watched")
            del watch[url]
        api.storage_set("watch", watch)
        return {"watching": sorted(watch)}

    @api.tool("website_check_all", "Check every watched website; notify when one goes down or recovers.")
    def website_check_all(args):
        watch = api.storage_get("watch", {})
        results = []
        for url, state in watch.items():
            r = check(url)
            if state.get("up") is not None and state["up"] != r["up"]:
                api.notify(f"Website {'recovered' if r['up'] else 'DOWN'}", f"{url} – {r.get('status') or r.get('error')}",
                           level="info" if r["up"] else "warning")
                r["changed"] = True
            watch[url] = {"up": r["up"], "status": r.get("status")}
            results.append(r)
        api.storage_set("watch", watch)
        return {"checked": len(results), "down": [r["url"] for r in results if not r["up"]], "results": results}
