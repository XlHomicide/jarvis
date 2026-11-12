"""Filesystem path validation (traversal protection, protected locations)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from jarvis.security.command_policy import Risk

SYSTEM_PREFIXES = ("/etc", "/boot", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/opt", "/var/lib",
                   "/sys", "/proc", "/dev", "/root", "/srv", "/snap")
SENSITIVE_NAMES = re.compile(
    r"(^\.env(\..*)?$|\.pem$|\.key$|id_rsa|id_ed25519|id_ecdsa|\.kdbx$|credentials|secrets?\.(json|ya?ml|toml)$|"
    r"\.netrc$|\.pgpass$|token(s)?\.(txt|json)$|cookies(\.sqlite)?$|\.sqlite3?$|\.db$)",
    re.I,
)
DATABASE_EXT = (".db", ".sqlite", ".sqlite3", ".db3")
CONFIG_NAMES = re.compile(r"(^\.env(\..*)?$|config\.(json|ya?ml|toml|ini|py)$|settings\.(json|ya?ml|py)$|\.service$)", re.I)


class PathError(ValueError):
    pass


@dataclass
class PathCheck:
    path: Path
    risk: Risk = Risk.LOW
    reasons: list[str] = field(default_factory=list)
    protected: bool = False
    sensitive: bool = False

    def bump(self, risk: Risk, reason: str) -> None:
        if risk > self.risk:
            self.risk = risk
        if reason not in self.reasons:
            self.reasons.append(reason)


class PathPolicy:
    def __init__(self, protected: list[str], jarvis_home: Path, install_root: Path):
        self.jarvis_home = jarvis_home.resolve()
        self.install_root = install_root.resolve()
        home = Path.home().resolve()
        # ignore protected entries that contain the user's home (e.g. /root when running as root)
        self.protected = [r for r in (Path(os.path.expanduser(p)).resolve() for p in protected)
                          if not (home == r or self._within(home, r))]
        self.extra_protected: list[Path] = []  # e.g. registered active projects (for deletion)

    def resolve(self, raw: str | os.PathLike, base: Path | None = None) -> Path:
        if raw is None or str(raw).strip() == "":
            raise PathError("empty path")
        s = str(raw)
        if "\x00" in s:
            raise PathError("NUL byte in path")
        s = os.path.expandvars(os.path.expanduser(s))
        p = Path(s)
        if not p.is_absolute():
            p = (base or Path.home()) / p
        # resolve symlinks of existing parents; strict=False tolerates new files
        return p.resolve(strict=False)

    @staticmethod
    def _within(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    def is_within(self, path: Path, root: Path) -> bool:
        return self._within(path.resolve(strict=False), root.resolve(strict=False))

    def check_read(self, raw: str, base: Path | None = None) -> PathCheck:
        p = self.resolve(raw, base)
        c = PathCheck(path=p)
        if self._within(p, self.jarvis_home / "secrets"):
            c.bump(Risk.BLOCKED, "JARVIS secret store is never readable by agents")
        if SENSITIVE_NAMES.search(p.name) and not p.name.endswith((".db", ".sqlite", ".sqlite3")):
            c.sensitive = True
            c.bump(Risk.MEDIUM, "file may contain credentials; content will be redacted")
        for prefix in ("/proc/kcore", "/dev/mem", "/etc/shadow", "/etc/gshadow"):
            if str(p).startswith(prefix):
                c.bump(Risk.BLOCKED, f"reading {prefix} is not permitted")
        if p.name in ("id_rsa", "id_ed25519", "id_ecdsa") or self._within(p, Path.home() / ".ssh") and p.name.startswith("id_"):
            c.bump(Risk.BLOCKED, "private SSH keys are never read")
        return c

    def check_write(self, raw: str, base: Path | None = None, deleting: bool = False) -> PathCheck:
        p = self.resolve(raw, base)
        c = PathCheck(path=p)
        sp = str(p)
        if sp == "/" or p == Path.home().resolve():
            c.bump(Risk.BLOCKED, "refusing to modify the filesystem root or home directory itself")
            return c
        if self._within(p, self.jarvis_home / "secrets"):
            c.bump(Risk.BLOCKED, "JARVIS secret store can only be changed through the credential API")
            return c
        if sp.startswith(SYSTEM_PREFIXES) and not self._within(p, Path.home().resolve()):
            c.protected = True
            c.bump(Risk.HIGH, f"system location {sp}")
        for prot in self.protected:
            if p == prot or self._within(p, prot):
                c.protected = True
                c.bump(Risk.HIGH, f"protected path ({prot})")
        if deleting:
            c.bump(Risk.HIGH, "deletion")
            if p.suffix.lower() in DATABASE_EXT:
                c.protected = True
                c.reasons.append("database file")
            if CONFIG_NAMES.search(p.name):
                c.protected = True
                c.reasons.append("configuration file")
            if p == self.jarvis_home or self._within(self.jarvis_home, p) or self._within(p, self.jarvis_home):
                c.protected = True
                c.reasons.append("JARVIS data directory")
            if p == self.install_root or self._within(self.install_root, p):
                c.protected = True
                c.reasons.append("active JARVIS installation")
            for prot in self.extra_protected:
                if p == prot or self._within(prot, p):
                    c.protected = True
                    c.reasons.append(f"active registered project ({prot})")
            if Path(sp).name in (".git",):
                c.protected = True
                c.reasons.append("git repository metadata")
        else:
            if c.risk < Risk.MEDIUM:
                c.bump(Risk.MEDIUM, "modifies files")
            if SENSITIVE_NAMES.search(p.name) or p.suffix.lower() in DATABASE_EXT:
                c.sensitive = True
                c.bump(Risk.HIGH, "credential, environment or database file")
        return c
