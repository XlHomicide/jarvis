"""Central AI-provider credential manager. The ONLY place API keys are written, read for display, tested or removed.

* Keys live in the encrypted secret store (Fernet; key file is owner-only) – never in source, logs, API responses or agent tools.
* The API/UI only ever see ``key_set`` and a hint made of the last four characters; the full key cannot be read back.
* Every provider (built-in or added by the owner) uses its key through ``Provider.key()``, so no agent stores its own copy.
* Test results (status, time, error text with keys redacted) are persisted so the dashboard can show the last test.
"""
from __future__ import annotations

import re
import time

from backend.services import kv
from core import config
from security.secrets import secret_store

BUILTIN_KEYS = {"openai": "openai_api_key", "anthropic": "anthropic_api_key", "gemini": "gemini_api_key", "custom": "custom_ai_api_key",
                "openrouter": "openrouter_api_key", "deepseek": "deepseek_api_key", "groq": "groq_api_key", "mistral": "mistral_api_key"}
KEY_RE = re.compile(r"^[A-Za-z0-9_\-\.:=+/~]{8,400}$")


class CredentialError(ValueError):
    pass


def key_name(pid: str) -> str | None:
    if pid in BUILTIN_KEYS:
        return BUILTIN_KEYS[pid]
    if pid in {c["id"] for c in custom_providers()}:
        return f"{config.PROVIDER_KEY_PREFIX}{pid}"
    return None


def custom_providers() -> list[dict]:
    return list(kv.get("custom_providers", []) or [])


def has_key(pid: str) -> bool:
    kn = key_name(pid)
    return bool(kn and secret_store.get(kn))


def key_hint(pid: str) -> str | None:
    """'••••abcd' – never more than the last four characters of a saved key."""
    kn = key_name(pid)
    v = secret_store.get(kn) if kn else ""
    return ("••••" + v[-4:]) if len(v) >= 8 else ("••••" if v else None)


def set_key(pid: str, key: str) -> dict:
    kn = key_name(pid)
    if not kn:
        raise CredentialError(f"Unknown provider '{pid}'.")
    key = (key or "").strip()
    if not key:
        raise CredentialError("The API key is empty.")
    if not KEY_RE.match(key):
        raise CredentialError("That does not look like an API key (8–400 letters, digits and - _ . : = + / ~ only, no spaces or line breaks).")
    secret_store.set(kn, key)
    _reset(pid)
    return status(pid)


def remove_key(pid: str) -> dict:
    kn = key_name(pid)
    if not kn:
        raise CredentialError(f"Unknown provider '{pid}'.")
    secret_store.set(kn, "")                 # empty value deletes the secret
    _reset(pid)
    return status(pid)


def _reset(pid: str) -> None:
    """A changed key invalidates the cached client, the cached model list and the previous test result."""
    from core.intelligence import providers
    p = providers.PROVIDERS.get(pid)
    if p is not None:
        p._models = None
        if hasattr(p, "_client"):
            p._client = None
    tests = dict(kv.get("provider_tests", {}) or {})
    tests.pop(pid, None)
    kv.set("provider_tests", tests)


def all_secret_values() -> list[str]:
    """Every saved provider key – used only to scrub them out of messages before they are shown or logged."""
    out = []
    for pid in list(BUILTIN_KEYS) + [c["id"] for c in custom_providers()]:
        kn = key_name(pid)
        v = secret_store.get(kn) if kn else ""
        if v and len(v) >= 8:
            out.append(v)
    return out


# ------------------------------------------------------------------ connection test results
def record_test(pid: str, result: dict) -> dict:
    from core.intelligence.providers import redact
    clean = {k: (redact(v) if isinstance(v, str) else v) for k, v in result.items()}
    clean["at"] = time.time()
    tests = dict(kv.get("provider_tests", {}) or {})
    tests[pid] = clean
    kv.set("provider_tests", tests)
    return clean


def last_test(pid: str) -> dict | None:
    return (kv.get("provider_tests", {}) or {}).get(pid)


def status(pid: str) -> dict:
    return {"provider": pid, "key_set": has_key(pid), "key_hint": key_hint(pid), "last_test": last_test(pid)}
