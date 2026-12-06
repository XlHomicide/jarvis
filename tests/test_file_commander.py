"""File Commander: properties, places, archives that can never write outside their folder, safe inline previews,
undo for archive operations, voice navigation to a folder, and the same risk rules as every other file change."""
import io
import tarfile
import zipfile
from pathlib import Path

import pytest

import agents  # noqa: F401
from core.computer_control import files
from core.orchestration.registry import registry
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


def _tree(tmp_path):
    d = tmp_path / "proj"
    (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_text("hello")
    (d / "sub" / "b.txt").write_text("world" * 100)
    return d


def test_info_folder_and_file(tmp_path):
    d = _tree(tmp_path)
    i = files.info(str(d))
    assert i["dir"] and i["files"] == 2 and i["folders"] == 1 and i["size"] == 5 + 500 and i["complete"]
    f = files.info(str(d / "a.txt"))
    assert f["mime"] == "text/plain" and f["permissions"].startswith("-rw") and f["owner"]


def test_places_have_home_root_and_recycle():
    names = [p["name"] for p in files.places()]
    assert names[0] == "Home" and "Computer (/)" in names and "JARVIS recycle bin" in names


@pytest.mark.parametrize("fmt,suffix", [("zip", ".zip"), ("tar.gz", ".tar.gz")])
def test_compress_extract_roundtrip_and_undo(tmp_path, fmt, suffix):
    d = _tree(tmp_path)
    r = files.compress([str(d)], str(tmp_path), fmt)
    arc = Path(r["archive"])
    assert arc.name == "proj" + suffix and arc.exists()
    again = files.compress([str(d)], str(tmp_path), fmt)            # never overwrites
    assert Path(again["archive"]).name == f"proj (1){suffix}"
    out = tmp_path / "out"
    out.mkdir()
    x = files.extract(str(arc), str(out))
    root = Path(x["extracted_to"])
    assert (root / "proj" / "sub" / "b.txt").read_text() == "world" * 100
    op = files.history(1)[0]
    assert op["op"] == "copy" and op["dst"] == str(root)
    files.undo(op["id"])                                             # undo = extracted folder to the recycle bin
    assert not root.exists()


def test_zip_slip_refused(tmp_path):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../../escaped.txt", "pwned")
    with pytest.raises(PermissionError, match="outside"):
        files.extract(str(evil))
    assert not (tmp_path.parent / "escaped.txt").exists() and not (tmp_path / "evil").exists()


def test_tar_traversal_and_links_refused(tmp_path):
    dots = tmp_path / "dots.tar"
    with tarfile.open(dots, "w") as t:
        m = tarfile.TarInfo("../pwned"); m.size = 2
        t.addfile(m, io.BytesIO(b"hi"))
    with pytest.raises(PermissionError):
        files.extract(str(dots))
    ab = tmp_path / "abs.tar"                     # an absolute name is made relative: it lands INSIDE the new folder
    with tarfile.open(ab, "w") as t:
        m = tarfile.TarInfo("/etc/jarvis-pwned"); m.size = 2
        t.addfile(m, io.BytesIO(b"hi"))
    out = Path(files.extract(str(ab))["extracted_to"])
    assert (out / "etc" / "jarvis-pwned").exists()
    link = tmp_path / "link.tar"
    with tarfile.open(link, "w") as t:
        li = tarfile.TarInfo("x")
        li.type, li.linkname = tarfile.SYMTYPE, "/etc/passwd"
        t.addfile(li)
    with pytest.raises(PermissionError):
        files.extract(str(link))
    assert not Path("/etc/jarvis-pwned").exists() and not (tmp_path / "pwned").exists()


def test_not_an_archive(tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("x")
    with pytest.raises(ValueError):
        files.extract(str(f))


def test_risk_rules_match_other_file_changes():
    t = registry.tools["extract_archive"]
    assert t.risk({"archive": "~/Downloads/a.zip"})[0] == "moderate"
    assert t.risk({"archive": "~/a.zip", "dest": "/etc"})[0] == "dangerous" and t.local_approval_only({"archive": "~/a.zip", "dest": "/etc"})
    assert registry.tools["compress_files"].risk({"paths": ["~/x"], "dest": "/usr/local"})[0] == "dangerous"
    r = registry.execute("compress_files", {"paths": ["~/x"], "dest": "~/x.zip"}, PHONE)   # moderate from the phone → approval
    assert r.get("pending_approval")
    from database.db import db
    db.execute("UPDATE approvals SET status='denied' WHERE id=?", (r["approval_id"],))


def test_open_in_commander_targets_requesting_device(monkeypatch, tmp_path):
    from core.events import bus
    sent = []
    monkeypatch.setattr(bus, "publish", lambda ev, data: sent.append((ev, data)))
    d = _tree(tmp_path)
    r = registry.execute("open_in_file_commander", {"path": str(d / "a.txt"), "panel": "right"}, PHONE)
    ui = [x for e, x in sent if e == "ui.command"][-1]
    assert r["ok"] and ui["client"] == "remote" and ui["route"].startswith("files?right=") and "proj" in ui["route"]


def test_raw_preview_never_renders_html(tmp_path):
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    page = tmp_path / "x.html"
    page.write_text("<script>alert(1)</script>")
    png = tmp_path / "x.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        r = c.get("/api/files/raw", params={"path": str(page)}, headers=h)
        assert r.headers["content-type"].startswith("text/plain") and "sandbox" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"
        assert c.get("/api/files/raw", params={"path": str(png)}, headers=h).headers["content-type"] == "image/png"
        assert c.get("/api/files/raw", params={"path": str(page)}).status_code == 401
        assert c.get("/api/files/places", headers=h).status_code == 200
        assert c.get("/api/files/info", params={"path": str(tmp_path)}, headers=h).json()["dir"]
