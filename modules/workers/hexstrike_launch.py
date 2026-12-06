"""Loopback launcher for the HexStrike AI server.

HexStrike's own __main__ binds to 0.0.0.0 (all interfaces) with no authentication. JARVIS must never expose it, so we
never run its __main__: we import the Flask app it defines at module load and serve it on 127.0.0.1 only. The server is
reachable solely from this machine; remote access to JARVIS stays Tailscale-only and proxied, as before.

Run by the jarvis-hexstrike user service:  python hexstrike_launch.py   with HEXSTRIKE_SRC and HEXSTRIKE_PORT set.
"""
import os
import sys

src = os.environ.get("HEXSTRIKE_SRC")
if not src or not os.path.isdir(src):
    sys.exit("HEXSTRIKE_SRC is not set to the HexStrike source directory")
sys.path.insert(0, src)
os.chdir(src)
port = int(os.environ.get("HEXSTRIKE_PORT", "8888"))
os.environ["HEXSTRIKE_PORT"] = str(port)
os.environ.setdefault("HEXSTRIKE_HOST", "127.0.0.1")

import hexstrike_server as hs   # noqa: E402  (importing defines the Flask app and routes, but not __main__)

app = getattr(hs, "app", None)
if app is None:
    sys.exit("hexstrike_server defines no Flask 'app'")
# Loopback only. Never 0.0.0.0.
app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
