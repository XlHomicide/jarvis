"""HTTP client compatibility: newer OpenAI SDKs ship ``httpx2``, older ones ``httpx``.

Reusing whichever the SDK already installed avoids a duplicate dependency.
"""

from __future__ import annotations

try:  # pragma: no cover - depends on installed SDK
    import httpx2 as httpx  # type: ignore
except ImportError:  # pragma: no cover
    import httpx  # type: ignore

HTTPError = httpx.HTTPError
AsyncClient = httpx.AsyncClient

__all__ = ["httpx", "AsyncClient", "HTTPError"]
