"""Pre-start guard (systemd ExecStartPre / start.sh): roll back an update that keeps the core from starting.

Deliberately imports nothing from JARVIS so it works even when the new code is broken.
Each start attempt after an update increments a counter; the core clears the marker once
it verifies itself healthy. After 3 failed starts the previous commit and DB backup are restored.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("JARVIS_DATA_DIR", Path.home() / ".local/share/jarvis-core"))
MARKER = DATA / "pending_verification.json"


def main() -> int:
    if not MARKER.exists():
        return 0
    m = json.loads(MARKER.read_text())
    m["starts"] = m.get("starts", 0) + 1
    if m["starts"] <= 3:
        MARKER.write_text(json.dumps(m))
        print(f"jarvis-verify: update pending verification (start attempt {m['starts']})")
        return 0
    print(f"jarvis-verify: core failed to start 3 times after update; rolling back to {m['prev']}", file=sys.stderr)
    subprocess.run(["git", "reset", "--hard", m["prev"]], cwd=ROOT, check=False)
    if m.get("backup") and Path(m["backup"]).exists():
        db = DATA / "jarvis.db"
        for suffix in ("-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
        shutil.copy2(m["backup"], db)
    (DATA / "last_auto_rollback.json").write_text(json.dumps({**m, "reason": "core failed to start"}))
    MARKER.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
