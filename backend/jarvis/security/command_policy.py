"""Static analysis and risk classification of shell commands.

Every command JARVIS runs (from an agent, the UI console, a bot action or a
plugin) is analysed here first. The analyser tokenises the command line,
splits it into simple commands (pipelines, ``;``, ``&&``, ``||``, subshells,
``$(...)``), unwraps wrappers (``sudo``, ``env``, ``nohup``, ``xargs``,
``bash -c``...) and classifies each executable.

Result levels:
    LOW      read-only / informational
    MEDIUM   modifies user data or state (installs, edits, restarts)
    HIGH     destructive, privileged, security or boot related
    BLOCKED  catastrophic patterns that are never executed
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from enum import IntEnum


class Risk(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    BLOCKED = 4

    @property
    def label(self) -> str:
        return self.name.lower()

    @classmethod
    def parse(cls, value: "str | int | Risk") -> "Risk":
        if isinstance(value, Risk):
            return value
        if isinstance(value, int):
            return cls(value)
        return cls[str(value).upper()]


@dataclass
class CommandAnalysis:
    command: str
    risk: Risk = Risk.LOW
    reasons: list[str] = field(default_factory=list)
    executables: list[str] = field(default_factory=list)
    privileged: bool = False
    interactive: bool = False
    writes_paths: list[str] = field(default_factory=list)
    network: bool = False
    parse_error: str = ""

    @property
    def blocked(self) -> bool:
        return self.risk >= Risk.BLOCKED

    def bump(self, risk: Risk, reason: str) -> None:
        if risk > self.risk:
            self.risk = risk
        if reason and reason not in self.reasons:
            self.reasons.append(reason)

    def to_dict(self) -> dict:
        return {
            "command": self.command,
            "risk": self.risk.label,
            "reasons": self.reasons,
            "executables": self.executables,
            "privileged": self.privileged,
            "interactive": self.interactive,
            "writes_paths": self.writes_paths,
            "network": self.network,
            "parse_error": self.parse_error,
        }


# ----------------------------------------------------------------- tables
LOW_COMMANDS = {
    "ls", "ll", "la", "dir", "cat", "tac", "head", "tail", "grep", "egrep", "fgrep", "rg", "ag", "ack",
    "du", "df", "free", "ps", "pgrep", "pidof", "uptime", "uname", "whoami", "id", "groups", "pwd", "echo",
    "printf", "which", "whereis", "type", "command", "file", "stat", "wc", "sort", "uniq", "cut", "tr",
    "date", "cal", "lsblk", "lsusb", "lspci", "lscpu", "lsmod", "lsof", "ss", "netstat", "journalctl",
    "hostname", "hostnamectl", "realpath", "readlink", "basename", "dirname", "tree", "md5sum",
    "sha1sum", "sha256sum", "b2sum", "cmp", "diff", "comm", "column", "nl", "fold", "fmt", "jq", "yq",
    "ping", "dig", "nslookup", "host", "traceroute", "tracepath", "nproc", "arch", "sensors",
    "nvidia-smi", "vmstat", "iostat", "mpstat", "w", "who", "last", "locale", "getent", "test", "[",
    "true", "false", "seq", "sleep", "xdg-mime", "xdpyinfo", "xprop", "xwininfo", "wmctrl", "xrandr",
    "pactl", "pacmd", "arecord", "aplay", "amixer", "lsb_release", "neofetch", "fastfetch", "inxi",
    "findmnt", "blkid", "free", "top", "env", "printenv", "dpkg-query", "apt-cache", "man", "info",
    "whatis", "apropos", "tldr", "base64", "xxd", "hexdump", "od", "strings", "nm", "ldd", "objdump",
    "timedatectl", "loginctl", "busctl", "upower", "acpi", "iwconfig", "nmcli", "ip", "ifconfig",
    "iw", "rfkill", "bluetoothctl", "gio", "xdg-open", "exo-open", "notify-send", "tput", "clear",
    "awk", "gawk", "mawk", "sed", "find", "fd", "fdfind", "locate", "less", "more", "zcat", "zgrep",
    "bzcat", "xzcat", "tar", "unzip", "zipinfo", "7z", "git", "docker", "podman", "systemctl", "pip",
    "pip3", "npm", "node", "python", "python3", "pnpm", "yarn", "npx", "apt", "apt-get", "dpkg", "snap",
    "flatpak", "curl", "wget", "pytest", "ruff", "pyflakes", "flake8", "mypy", "black", "eslint", "tsc",
    "go", "cargo", "make", "cmake", "gcc", "g++", "javac", "java", "code", "uv", "poetry", "pipx",
    "tailscale", "ufw", "kill", "pkill", "killall", "crontab", "smartctl", "dmesg", "nmap", "gh",
}

# Commands that always modify state.
MEDIUM_COMMANDS = {
    "mv", "cp", "mkdir", "touch", "ln", "rmdir", "rename", "install", "patch", "tee", "zip", "gzip",
    "gunzip", "bzip2", "xz", "unxz", "rsync", "scp", "sftp", "ssh", "kill", "pkill", "killall",
    "xdotool", "ydotool", "renice", "nice", "make", "cmake", "ninja", "meson", "gcc", "g++", "cc",
    "clang", "javac", "go", "cargo", "rustc", "uv", "poetry", "pipx", "virtualenv", "conda", "pyenv",
    "nvm", "bun", "deno", "pnpm", "yarn", "npx", "screen", "tmux", "nohup", "setsid", "at", "batch",
    "xclip", "xsel", "convert", "magick", "ffmpeg", "yt-dlp", "sqlite3", "psql", "mysql", "redis-cli",
    "mongosh", "gh", "bash", "sh", "zsh", "dash", "ksh", "fish",
}

HIGH_COMMANDS = {
    "rm": "deletes files",
    "shred": "irreversibly destroys file contents",
    "dd": "raw disk/block writes",
    "mkfs": "formats a filesystem",
    "mke2fs": "formats a filesystem",
    "mkswap": "formats swap",
    "fdisk": "edits partition tables",
    "sfdisk": "edits partition tables",
    "cfdisk": "edits partition tables",
    "gdisk": "edits partition tables",
    "sgdisk": "edits partition tables",
    "parted": "edits partition tables",
    "wipefs": "wipes filesystem signatures",
    "cryptsetup": "changes disk encryption",
    "mount": "mounts filesystems",
    "umount": "unmounts filesystems",
    "swapoff": "changes swap",
    "swapon": "changes swap",
    "chmod": "changes file permissions",
    "chown": "changes file ownership",
    "chgrp": "changes file group",
    "setfacl": "changes ACLs",
    "chattr": "changes file attributes",
    "iptables": "changes firewall rules",
    "ip6tables": "changes firewall rules",
    "nft": "changes firewall rules",
    "firewall-cmd": "changes firewall rules",
    "sudo": "runs with root privileges",
    "doas": "runs with root privileges",
    "pkexec": "runs with root privileges",
    "su": "switches user",
    "passwd": "changes passwords",
    "chpasswd": "changes passwords",
    "useradd": "modifies user accounts",
    "userdel": "modifies user accounts",
    "usermod": "modifies user accounts",
    "groupadd": "modifies groups",
    "groupdel": "modifies groups",
    "visudo": "modifies sudo configuration",
    "update-grub": "modifies boot configuration",
    "grub-install": "modifies boot configuration",
    "grub-mkconfig": "modifies boot configuration",
    "efibootmgr": "modifies boot configuration",
    "update-initramfs": "modifies boot configuration",
    "mkinitcpio": "modifies boot configuration",
    "bootctl": "modifies boot configuration",
    "reboot": "reboots the machine",
    "shutdown": "powers off the machine",
    "poweroff": "powers off the machine",
    "halt": "halts the machine",
    "init": "changes runlevel",
    "telinit": "changes runlevel",
    "truncate": "truncates files",
    "modprobe": "loads/unloads kernel modules",
    "rmmod": "unloads kernel modules",
    "insmod": "loads kernel modules",
    "sysctl": "changes kernel parameters",
    "setenforce": "changes security policy",
    "aa-disable": "changes security policy",
    "auditctl": "changes audit configuration",
    "chroot": "changes root directory",
    "losetup": "manages loop devices",
    "debugfs": "low-level filesystem editing",
    "tune2fs": "changes filesystem parameters",
    "e2fsck": "repairs filesystems",
    "fsck": "repairs filesystems",
    "hdparm": "changes disk parameters",
    "flashrom": "writes firmware",
    "macchanger": "changes network identity",
}

INTERACTIVE_COMMANDS = {
    "vim", "vi", "nvim", "nano", "emacs", "pico", "micro", "joe", "less", "more", "most", "top", "htop",
    "btop", "atop", "iotop", "nmtui", "man", "info", "mc", "ranger", "nnn", "tmux", "screen", "watch",
    "ftp", "telnet", "irb", "ghci", "msfconsole", "mysql", "psql", "sqlite3", "mongosh", "redis-cli",
    "bluetoothctl", "alsamixer", "cfdisk", "visudo", "passwd", "su", "ssh", "sftp",
}

REPL_IF_NO_ARGS = {"python", "python3", "ipython", "node", "bash", "sh", "zsh", "fish", "lua", "php", "R"}

WRAPPERS_WITH_COMMAND = {"nohup", "time", "nice", "ionice", "setsid", "stdbuf", "unbuffer", "chronic",
                         "env", "command", "builtin", "exec", "timeout", "xargs", "watch", "flock",
                         "torsocks", "proxychains", "proxychains4", "firejail"}

PRIVILEGE_WRAPPERS = {"sudo", "doas", "pkexec", "su", "run0"}

SYSTEM_PATH_PREFIXES = ("/etc", "/boot", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/opt",
                        "/var/lib", "/sys", "/proc", "/root", "/srv")
BLOCK_DEVICE_RE = re.compile(r"^/dev/(sd[a-z]+\d*|nvme\d+n\d+(p\d+)?|mmcblk\d+(p\d+)?|vd[a-z]+\d*|hd[a-z]+\d*|md\d+|dm-\d+|mapper/.+)$")

SEPARATORS = {";", "&&", "||", "|", "&", "|&", "(", ")", ";;", "\n"}
REDIRECTS = {">", ">>", "<", "<<", "<<<", "&>", "&>>", ">&", "2>", "2>>", ">|", "1>", "1>>"}

FORK_BOMB_RE = re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;?\s*:")
PIPE_TO_SHELL_RE = re.compile(r"(curl|wget|fetch)\b[^|]*\|\s*(sudo\s+)?((ba|z|da|k)?sh|python3?|perl|ruby|node)\b")


def _home() -> str:
    return os.path.expanduser("~")


def _expand(path: str) -> str:
    if path.startswith("~"):
        path = os.path.expanduser(path)
    path = path.replace("$HOME", _home()).replace("${HOME}", _home())
    return path


def _is_root_like(path: str) -> bool:
    p = _expand(path).rstrip("/") or "/"
    if p in ("/", "/*", "/.", "/.."):
        return True
    home = _home().rstrip("/")
    if p in (home, home + "/*", home + "/.", "~"):
        return True
    top = [d for d in SYSTEM_PATH_PREFIXES] + ["/home", "/var", "/dev", "/mnt", "/media", "/run", "/tmp"]
    return p in top or p.rstrip("/*") in top and p.endswith("*")


def _tokenize(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def _split_simple(tokens: list[str]) -> list[tuple[list[str], list[tuple[str, str]]]]:
    """Split token stream into simple commands with their redirections.

    A command whose stdin comes from a pipe gets a ("<", "|pipe") redirection
    marker so REPL detection can ignore it.
    """
    out: list[tuple[list[str], list[tuple[str, str]]]] = []
    cur: list[str] = []
    redirs: list[tuple[str, str]] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in SEPARATORS or (set(tok) <= set(";&|()") and tok):
            if cur or redirs:
                out.append((cur, redirs))
            cur, redirs = [], []
            if tok in ("|", "|&"):
                redirs.append(("<", "|pipe"))
            i += 1
            continue
        if tok in REDIRECTS or (set(tok) <= set("<>&|") and tok):
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            # descriptor duplication like 2>&1 -> target is a number
            redirs.append((tok, target))
            i += 2
            continue
        m = re.fullmatch(r"(\d*)(>>?|<)(.*)", tok)
        if m and m.group(3) and not m.group(3).startswith("&"):
            redirs.append((m.group(2), m.group(3)))
            i += 1
            continue
        cur.append(tok)
        i += 1
    if cur or redirs:
        out.append((cur, redirs))
    return out


def _strip_env_assignments(argv: list[str]) -> list[str]:
    i = 0
    while i < len(argv) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", argv[i]):
        i += 1
    return argv[i:]


class CommandPolicy:
    def __init__(self, extra_blocked: list[str] | None = None, protected_paths: list[str] | None = None):
        self.extra_blocked = [re.compile(p) for p in (extra_blocked or [])]
        home = os.path.realpath(_home())
        # a protected entry that contains the user's home (e.g. /root when running as root) would protect everything
        self.protected = [r for r in (os.path.realpath(_expand(p)) for p in (protected_paths or []))
                          if not (home == r or home.startswith(r.rstrip("/") + "/"))]

    # -------------------------------------------------------------- public
    def analyze(self, command: str, _depth: int = 0) -> CommandAnalysis:
        a = CommandAnalysis(command=command)
        cmd = command.strip()
        if not cmd:
            a.bump(Risk.BLOCKED, "empty command")
            return a
        if len(cmd) > 20000:
            a.bump(Risk.BLOCKED, "command too long")
            return a
        if "\x00" in cmd:
            a.bump(Risk.BLOCKED, "NUL byte in command")
            return a
        if FORK_BOMB_RE.search(cmd):
            a.bump(Risk.BLOCKED, "fork bomb pattern")
            return a
        for pat in self.extra_blocked:
            if pat.search(cmd):
                a.bump(Risk.BLOCKED, f"matches blocked pattern {pat.pattern!r}")
                return a
        if PIPE_TO_SHELL_RE.search(cmd):
            a.bump(Risk.HIGH, "pipes downloaded content into an interpreter (remote code execution)")
            a.network = True

        # command substitution / process substitution: analyse inner text too
        for inner in re.findall(r"\$\(([^()]*)\)|`([^`]*)`|<\(([^()]*)\)", cmd):
            text = next((x for x in inner if x), "")
            if text and _depth < 3:
                sub = self.analyze(text, _depth + 1)
                self._merge(a, sub, prefix="in substitution: ")
                a.bump(Risk.MEDIUM, "uses command substitution")

        try:
            tokens = _tokenize(cmd)
        except ValueError as exc:
            a.parse_error = str(exc)
            a.bump(Risk.HIGH, f"could not parse command safely ({exc})")
            return a

        for argv, redirs in _split_simple(tokens):
            self._analyze_simple(a, argv, redirs, _depth)
        return a

    # ------------------------------------------------------------ internals
    def _merge(self, a: CommandAnalysis, sub: CommandAnalysis, prefix: str = "") -> None:
        for r in sub.reasons:
            a.bump(sub.risk, prefix + r)
        if sub.risk > a.risk:
            a.risk = sub.risk
        a.executables.extend(x for x in sub.executables if x not in a.executables)
        a.privileged |= sub.privileged
        a.interactive |= sub.interactive
        a.network |= sub.network
        a.writes_paths.extend(sub.writes_paths)

    def _check_write_target(self, a: CommandAnalysis, target: str, what: str) -> None:
        if not target or target.startswith("&") or target.isdigit():
            return
        if target in ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"):
            return
        path = _expand(target)
        a.writes_paths.append(path)
        if BLOCK_DEVICE_RE.match(path):
            a.bump(Risk.HIGH, f"{what} writes directly to block device {path}")
            return
        real = os.path.realpath(path) if path.startswith("/") else os.path.realpath(os.path.join(os.getcwd(), path))
        home = os.path.realpath(_home())
        in_home = real == home or real.startswith(home.rstrip("/") + "/")
        if real.startswith(SYSTEM_PATH_PREFIXES) and not in_home:
            a.bump(Risk.HIGH, f"{what} writes to system path {real}")
            return
        for p in self.protected:
            if real == p or real.startswith(p.rstrip("/") + "/"):
                a.bump(Risk.HIGH, f"{what} writes to protected path {real}")
                return
        a.bump(Risk.MEDIUM, f"{what} writes to {path}")

    def _analyze_simple(self, a: CommandAnalysis, argv: list[str], redirs: list[tuple[str, str]], depth: int) -> None:
        for op, target in redirs:
            if ">" in op:
                self._check_write_target(a, target, "redirection")
        argv = _strip_env_assignments(argv)
        if not argv:
            return
        # unwrap wrappers
        privileged = False
        guard = 0
        while argv and guard < 8:
            guard += 1
            exe = os.path.basename(argv[0])
            if exe in PRIVILEGE_WRAPPERS:
                privileged = True
                a.privileged = True
                a.bump(Risk.HIGH, f"runs as root via {exe}")
                if exe == "su":
                    if "-c" in argv:
                        idx = argv.index("-c")
                        if idx + 1 < len(argv) and depth < 3:
                            self._merge(a, self.analyze(argv[idx + 1], depth + 1))
                    else:
                        a.interactive = True
                    return
                rest = argv[1:]
                # skip sudo options
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U") and rest:
                        rest.pop(0)
                argv = _strip_env_assignments(rest)
                continue
            if exe in WRAPPERS_WITH_COMMAND:
                rest = argv[1:]
                if exe == "timeout":
                    while rest and rest[0].startswith("-"):
                        opt = rest.pop(0)
                        if opt in ("-s", "-k", "--signal", "--kill-after") and rest:
                            rest.pop(0)
                    if rest:
                        rest.pop(0)  # duration
                elif exe == "watch":
                    a.interactive = True
                    while rest and rest[0].startswith("-"):
                        opt = rest.pop(0)
                        if opt in ("-n", "-d") and rest and opt == "-n":
                            rest.pop(0)
                elif exe in ("nice", "ionice", "stdbuf"):
                    while rest and rest[0].startswith("-"):
                        opt = rest.pop(0)
                        if opt in ("-n", "-c", "-p") and rest:
                            rest.pop(0)
                elif exe == "xargs":
                    while rest and rest[0].startswith("-"):
                        opt = rest.pop(0)
                        if opt in ("-n", "-P", "-I", "-L", "-d", "-s", "-a", "-E") and rest:
                            rest.pop(0)
                    if not rest:
                        rest = ["echo"]
                elif exe == "flock":
                    rest = rest[1:] if rest else rest
                else:
                    while rest and rest[0].startswith("-"):
                        rest.pop(0)
                argv = _strip_env_assignments(rest)
                if not argv:
                    return
                continue
            break
        if not argv:
            return
        exe = os.path.basename(argv[0])
        args = argv[1:]
        if exe not in a.executables:
            a.executables.append(exe)

        # nested shells
        if exe in ("bash", "sh", "zsh", "dash", "ksh", "fish") and "-c" in args:
            idx = args.index("-c")
            if idx + 1 < len(args) and depth < 3:
                self._merge(a, self.analyze(args[idx + 1], depth + 1), prefix=f"{exe} -c: ")
                return
        stdin_redirected = any(op.startswith("<") for op, _ in redirs)
        if exe in REPL_IF_NO_ARGS and not stdin_redirected and not [x for x in args if not x.startswith("-")] and not ({"-c", "-m", "-e", "--version", "-V", "--help"} & set(args)):
            a.interactive = True
            a.bump(Risk.MEDIUM, f"{exe} without arguments starts an interactive session")
            return
        if exe in INTERACTIVE_COMMANDS:
            if not (exe in ("ssh",) and len([x for x in args if not x.startswith("-")]) >= 2) and not (
                exe in ("sqlite3", "psql", "mysql", "redis-cli", "mongosh") and ("-c" in args or "-e" in args or len(args) >= 2)
            ) and not (exe == "top" and "-b" in args) and not (exe in ("man",) and False):
                a.interactive = True

        handler = getattr(self, f"_cmd_{exe.replace('-', '_').replace('.', '_')}", None)
        if handler:
            handler(a, args, privileged)
        elif exe in HIGH_COMMANDS or any(exe.startswith(p) for p in ("mkfs.", "fsck.")):
            reason = HIGH_COMMANDS.get(exe, "formats or repairs a filesystem")
            a.bump(Risk.HIGH, f"{exe}: {reason}")
        elif exe in MEDIUM_COMMANDS:
            a.bump(Risk.MEDIUM, f"{exe} modifies files or state")
            if exe in ("mv", "cp", "ln", "rsync", "install"):
                targets = [x for x in args if not x.startswith("-")]
                if targets:
                    self._check_write_target(a, targets[-1], exe)
            elif exe in ("tee", "touch", "mkdir"):
                for t in [x for x in args if not x.startswith("-")]:
                    self._check_write_target(a, t, exe)
        elif exe in LOW_COMMANDS:
            pass
        elif exe in INTERACTIVE_COMMANDS:
            a.bump(Risk.MEDIUM, f"{exe} is an interactive program (runs in a terminal window)")
        elif argv[0].startswith(("./", "/", "~")) or exe.endswith((".sh", ".py")):
            a.bump(Risk.MEDIUM, f"executes script/program {argv[0]}")
        else:
            a.bump(Risk.MEDIUM, f"unrecognised command '{exe}'")
        if privileged and a.risk < Risk.HIGH:
            a.bump(Risk.HIGH, "privileged execution")

    # ---------------------------------------------------- command handlers
    def _cmd_rm(self, a: CommandAnalysis, args: list[str], priv: bool) -> None:
        flags = "".join(x.lstrip("-") for x in args if x.startswith("-") and not x.startswith("--"))
        long_flags = {x for x in args if x.startswith("--")}
        recursive = "r" in flags or "R" in flags or "--recursive" in long_flags
        targets = [x for x in args if not x.startswith("-")]
        for t in targets:
            if _is_root_like(t) and (recursive or t.endswith("*")):
                a.bump(Risk.BLOCKED, f"recursive deletion of critical path {t}")
                return
            if "--no-preserve-root" in long_flags:
                a.bump(Risk.BLOCKED, "rm --no-preserve-root")
                return
        desc = "recursively deletes" if recursive else "deletes"
        a.bump(Risk.HIGH, f"rm {desc} {', '.join(targets[:5]) or 'files'}")
        a.writes_paths.extend(_expand(t) for t in targets)

    def _cmd_rmdir(self, a, args, priv):
        a.bump(Risk.MEDIUM, "removes empty directories")

    def _cmd_dd(self, a, args, priv):
        for x in args:
            if x.startswith("of="):
                target = x[3:]
                if BLOCK_DEVICE_RE.match(target):
                    a.bump(Risk.HIGH, f"dd writes raw data to disk {target} (destroys its contents)")
                else:
                    self._check_write_target(a, target, "dd")
        a.bump(Risk.HIGH, "dd performs raw block copies")

    def _cmd_chmod(self, a, args, priv):
        targets = [x for x in args if not x.startswith("-") and not re.fullmatch(r"[0-7]{3,4}|[ugoa]*[+\-=][rwxXst]*", x)]
        rec = any(x in ("-R", "--recursive") for x in args)
        for t in targets:
            if rec and _is_root_like(t):
                a.bump(Risk.BLOCKED, f"recursive permission change on {t}")
                return
        a.bump(Risk.HIGH, "changes file permissions")

    _cmd_chown = _cmd_chmod
    _cmd_chgrp = _cmd_chmod

    def _cmd_mv(self, a, args, priv):
        targets = [x for x in args if not x.startswith("-")]
        for t in targets[:-1]:
            if _is_root_like(t):
                a.bump(Risk.BLOCKED, f"moves critical path {t}")
                return
        a.bump(Risk.MEDIUM, "moves/renames files (may overwrite)")
        if targets:
            self._check_write_target(a, targets[-1], "mv")
        for t in targets[:-1]:
            if os.path.realpath(_expand(t)).startswith(SYSTEM_PATH_PREFIXES):
                a.bump(Risk.HIGH, f"moves system path {t}")

    def _cmd_find(self, a, args, priv):
        if "-delete" in args:
            a.bump(Risk.HIGH, "find -delete removes files")
        if "-exec" in args or "-execdir" in args or "-ok" in args:
            idx = args.index("-exec") if "-exec" in args else (args.index("-execdir") if "-execdir" in args else args.index("-ok"))
            inner = []
            for tok in args[idx + 1:]:
                if tok in (";", "+", "\\;"):
                    break
                inner.append(tok)
            if inner:
                sub = CommandAnalysis(command=" ".join(inner))
                self._analyze_simple(sub, inner, [], 1)
                self._merge(a, sub, prefix="find -exec: ")
        if "-fprint" in args or "-fprintf" in args or "-fls" in args:
            a.bump(Risk.MEDIUM, "find writes output files")

    def _cmd_sed(self, a, args, priv):
        if any(x == "-i" or x.startswith("-i") or x == "--in-place" or x.startswith("--in-place") for x in args):
            a.bump(Risk.MEDIUM, "sed -i edits files in place")
            files = [x for x in args[1:] if not x.startswith("-")]
            for f in files[1:]:
                self._check_write_target(a, f, "sed -i")

    def _cmd_awk(self, a, args, priv):
        prog = " ".join(args)
        if "system(" in prog or re.search(r"print[^;]*>\s*\"", prog) or "| getline" in prog:
            a.bump(Risk.MEDIUM, "awk program executes commands or writes files")

    _cmd_gawk = _cmd_awk
    _cmd_mawk = _cmd_awk

    def _cmd_tar(self, a, args, priv):
        flags = "".join(x.lstrip("-") for x in args[:2])
        if any(c in flags for c in "xcru") or any(x in args for x in ("--extract", "--create", "--append", "--delete")):
            a.bump(Risk.MEDIUM, "tar creates or extracts archives")
        if "--remove-files" in args:
            a.bump(Risk.HIGH, "tar --remove-files deletes the originals")

    def _cmd_unzip(self, a, args, priv):
        if not ({"-l", "-v", "-t", "-Z"} & set(args)):
            a.bump(Risk.MEDIUM, "unzip extracts files")

    def _cmd_7z(self, a, args, priv):
        if args and args[0] in ("x", "e", "a", "d", "u"):
            a.bump(Risk.MEDIUM, "7z modifies archives or extracts files")

    def _cmd_git(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        read_only = {"status", "log", "diff", "show", "branch", "remote", "describe", "rev-parse", "ls-files",
                     "blame", "shortlog", "tag", "config", "grep", "reflog", "stash", "fetch", "ls-remote",
                     "cat-file", "rev-list", "whatchanged", "help", "version"}
        if sub in ("reset",) and "--hard" in args:
            a.bump(Risk.HIGH, "git reset --hard discards uncommitted work")
        elif sub == "clean" and any("f" in x for x in args if x.startswith("-")):
            a.bump(Risk.HIGH, "git clean deletes untracked files")
        elif sub == "push" and any(x in ("-f", "--force", "--force-with-lease", "--mirror", "--delete") or x.startswith("+") for x in args):
            a.bump(Risk.HIGH, "force-push / remote deletion rewrites remote history")
        elif sub == "checkout" and ("--" in args or "." in args or "-f" in args):
            a.bump(Risk.HIGH, "git checkout of paths discards local modifications")
        elif sub == "restore":
            a.bump(Risk.HIGH, "git restore discards local modifications")
        elif sub == "branch" and any(x in ("-D", "--delete", "-d") for x in args):
            a.bump(Risk.MEDIUM, "deletes a git branch")
        elif sub == "stash" and any(x in ("drop", "clear") for x in args):
            a.bump(Risk.HIGH, "drops stashed work")
        elif sub == "config" and len([x for x in args if not x.startswith("-")]) >= 3:
            a.bump(Risk.MEDIUM, "changes git configuration")
        elif sub in read_only or sub == "":
            pass
        else:
            a.bump(Risk.MEDIUM, f"git {sub} modifies the repository")
        if sub in ("push", "pull", "fetch", "clone"):
            a.network = True

    def _cmd_docker(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        rest = args[args.index(sub) + 1:] if sub in args else []
        ro = {"ps", "logs", "inspect", "images", "stats", "version", "info", "top", "port", "events", "history", "search", "diff"}
        if sub in ("compose",):
            csub = next((x for x in rest if not x.startswith("-")), "")
            if csub in ("ps", "logs", "config", "ls", "top", "images", "version"):
                return
            if csub == "down" and any(x in ("-v", "--volumes", "--rmi") for x in rest):
                a.bump(Risk.HIGH, "docker compose down removes volumes/images")
            else:
                a.bump(Risk.MEDIUM, f"docker compose {csub} changes containers")
            return
        if sub in ("container", "image", "volume", "network", "system", "builder"):
            csub = next((x for x in rest if not x.startswith("-")), "")
            if csub in ("ls", "inspect", "logs", "df", "stats", "top", "history", "port"):
                return
            if csub in ("rm", "prune", "remove"):
                a.bump(Risk.HIGH, f"docker {sub} {csub} deletes data")
            else:
                a.bump(Risk.MEDIUM, f"docker {sub} {csub} changes docker state")
            return
        if sub in ro:
            return
        if sub in ("rm", "rmi"):
            a.bump(Risk.HIGH, f"docker {sub} deletes containers/images")
        elif sub == "run" and ("--privileged" in args or any(x.startswith("-v=/:") or x == "/:/host" for x in args)):
            a.bump(Risk.HIGH, "privileged container / host filesystem mount")
        else:
            a.bump(Risk.MEDIUM, f"docker {sub} changes container state")

    _cmd_podman = _cmd_docker

    def _cmd_systemctl(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        ro = {"status", "show", "list-units", "list-unit-files", "list-timers", "is-active", "is-enabled",
              "is-failed", "cat", "list-dependencies", "list-sockets", "help", "get-default", ""}
        if sub in ro:
            return
        if sub in ("start", "stop", "restart", "reload", "try-restart", "reload-or-restart", "kill", "reset-failed", "daemon-reload"):
            a.bump(Risk.MEDIUM, f"systemctl {sub} changes service state")
            if "--user" not in args and not priv:
                a.bump(Risk.MEDIUM, "system service (will need privileges)")
        elif sub in ("enable", "disable", "mask", "unmask", "set-default", "isolate", "edit", "set-property", "preset"):
            a.bump(Risk.HIGH, f"systemctl {sub} changes boot/startup configuration")
        elif sub in ("poweroff", "reboot", "halt", "suspend", "hibernate", "kexec", "rescue", "emergency"):
            a.bump(Risk.HIGH, f"systemctl {sub} changes power state")
        else:
            a.bump(Risk.MEDIUM, f"systemctl {sub}")

    def _cmd_apt(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("list", "search", "show", "policy", "depends", "rdepends", "changelog", "showsrc", "madison", ""):
            return
        if sub in ("install", "reinstall", "update", "download", "source", "build-dep"):
            a.bump(Risk.MEDIUM, f"apt {sub} installs/updates package data")
        elif sub in ("upgrade", "full-upgrade", "dist-upgrade", "remove", "purge", "autoremove", "autopurge"):
            a.bump(Risk.HIGH, f"apt {sub} changes or removes system packages")
        else:
            a.bump(Risk.MEDIUM, f"apt {sub}")
        a.network = True

    _cmd_apt_get = _cmd_apt
    _cmd_aptitude = _cmd_apt

    def _cmd_apt_cache(self, a, args, priv):
        return

    def _cmd_dpkg(self, a, args, priv):
        if any(x in ("-i", "--install", "-r", "--remove", "-P", "--purge", "--configure", "--force-all") for x in args):
            a.bump(Risk.HIGH, "dpkg installs/removes system packages")

    def _cmd_snap(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("list", "info", "find", "version", "changes", ""):
            return
        a.bump(Risk.HIGH if sub in ("remove", "disable", "revert") else Risk.MEDIUM, f"snap {sub}")

    def _cmd_flatpak(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("list", "info", "search", "ps", "remotes", "history", ""):
            return
        if sub == "run":
            return
        a.bump(Risk.HIGH if sub in ("uninstall", "remove") else Risk.MEDIUM, f"flatpak {sub}")

    def _cmd_pip(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("list", "show", "freeze", "check", "search", "index", "inspect", "debug", "help", "--version", ""):
            return
        if "--break-system-packages" in args:
            a.bump(Risk.HIGH, "pip --break-system-packages modifies the system Python")
        a.bump(Risk.MEDIUM, f"pip {sub} changes installed packages")
        a.network = sub in ("install", "download")

    _cmd_pip3 = _cmd_pip
    _cmd_pipx = _cmd_pip

    def _cmd_npm(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("ls", "list", "view", "info", "outdated", "audit", "search", "help", "config", "root", "prefix", ""):
            if sub == "audit" and "fix" in args:
                a.bump(Risk.MEDIUM, "npm audit fix changes dependencies")
            return
        if sub in ("test", "t", "run", "run-script", "start"):
            a.bump(Risk.MEDIUM, f"npm {sub} executes project scripts")
            return
        if "-g" in args or "--global" in args:
            a.bump(Risk.MEDIUM, "global npm package change")
        a.bump(Risk.MEDIUM, f"npm {sub} changes dependencies")
        a.network = True

    def _cmd_python(self, a, args, priv):
        if args and args[0] in ("--version", "-V", "--help"):
            return
        if args and args[0] == "-m" and len(args) > 1:
            mod = args[1]
            if mod in ("pip",):
                self._cmd_pip(a, args[2:], priv)
                return
            if mod in ("py_compile", "compileall", "json.tool", "pydoc", "site", "platform", "this", "tabnanny", "pyflakes", "ruff", "mypy", "flake8", "unittest", "pytest"):
                if mod in ("unittest", "pytest"):
                    a.bump(Risk.MEDIUM, "runs project tests (executes project code)")
                return
            if mod == "http.server":
                a.bump(Risk.MEDIUM, "starts a web server")
                return
            if mod == "venv":
                a.bump(Risk.MEDIUM, "creates a virtual environment")
                return
        a.bump(Risk.MEDIUM, "executes Python code")

    _cmd_python3 = _cmd_python

    def _cmd_node(self, a, args, priv):
        if args and args[0] in ("--version", "-v", "--check", "-c"):
            return
        a.bump(Risk.MEDIUM, "executes JavaScript code")

    def _cmd_pytest(self, a, args, priv):
        a.bump(Risk.MEDIUM, "runs project tests (executes project code)")

    def _cmd_curl(self, a, args, priv):
        a.network = True
        if any(x in ("-o", "-O", "--output", "--remote-name", "-T", "--upload-file") or x.startswith("--output=") for x in args):
            a.bump(Risk.MEDIUM, "curl writes or uploads files")
            if "-o" in args:
                i = args.index("-o")
                if i + 1 < len(args):
                    self._check_write_target(a, args[i + 1], "curl -o")
        if any(x in ("-X", "--request") for x in args):
            i = next(i for i, x in enumerate(args) if x in ("-X", "--request"))
            method = args[i + 1].upper() if i + 1 < len(args) else ""
            if method in ("POST", "PUT", "DELETE", "PATCH"):
                a.bump(Risk.MEDIUM, f"curl sends {method} request")
        if any(x in ("-d", "--data", "--data-raw", "--data-binary", "-F", "--form") for x in args):
            a.bump(Risk.MEDIUM, "curl sends data to a remote server")

    def _cmd_wget(self, a, args, priv):
        a.network = True
        if not any(x in ("-O-", "-qO-", "--spider") for x in args) and not ("-O" in args and args[args.index("-O") + 1:args.index("-O") + 2] == ["-"]):
            a.bump(Risk.MEDIUM, "wget downloads files to disk")

    def _cmd_kill(self, a, args, priv):
        targets = [x for x in args if not x.startswith("-")]
        if "1" in targets or "-1" in args:
            a.bump(Risk.HIGH, "kills init or all processes")
        else:
            a.bump(Risk.MEDIUM, "terminates processes")

    def _cmd_pkill(self, a, args, priv):
        a.bump(Risk.MEDIUM, "terminates processes by name")
        if any(x in ("-u", "--euid") for x in args) or not [x for x in args if not x.startswith("-")]:
            a.bump(Risk.HIGH, "broad process termination")

    _cmd_killall = _cmd_pkill

    def _cmd_crontab(self, a, args, priv):
        if "-r" in args:
            a.bump(Risk.HIGH, "removes all scheduled cron jobs")
        elif "-l" not in args:
            a.bump(Risk.MEDIUM, "edits scheduled jobs")

    def _cmd_ufw(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("status", "show", "app", ""):
            return
        a.bump(Risk.HIGH, "changes firewall rules")

    def _cmd_ip(self, a, args, priv):
        if any(x in ("add", "del", "delete", "set", "flush", "change", "replace") for x in args):
            a.bump(Risk.HIGH, "changes network configuration")

    def _cmd_ifconfig(self, a, args, priv):
        if len(args) >= 2:
            a.bump(Risk.HIGH, "changes network interface configuration")

    def _cmd_nmcli(self, a, args, priv):
        if any(x in ("up", "down", "delete", "modify", "add", "connect", "disconnect", "off", "on") for x in args):
            a.bump(Risk.MEDIUM, "changes network connections")

    def _cmd_tailscale(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        if sub in ("status", "ip", "version", "netcheck", "ping", "whois", ""):
            return
        a.bump(Risk.HIGH if sub in ("serve", "funnel", "up", "down", "set", "logout") else Risk.MEDIUM, f"tailscale {sub} changes remote access")

    def _cmd_printenv(self, a, args, priv):
        a.bump(Risk.MEDIUM, "may expose secrets from the environment")

    def _cmd_env(self, a, args, priv):
        if not args:
            a.bump(Risk.MEDIUM, "may expose secrets from the environment")

    def _cmd_smartctl(self, a, args, priv):
        if any(x in ("-s", "--smart", "-t", "--test", "-o", "-S") for x in args):
            a.bump(Risk.HIGH, "changes disk SMART settings")

    def _cmd_nmap(self, a, args, priv):
        a.network = True
        a.bump(Risk.MEDIUM, "network scanning (only scan networks you own or are authorised to test)")

    def _cmd_journalctl(self, a, args, priv):
        if any(x.startswith("--vacuum") or x in ("--rotate", "--flush") for x in args):
            a.bump(Risk.HIGH, "deletes or rotates system journals")

    def _cmd_gio(self, a, args, priv):
        sub = args[0] if args else ""
        if sub in ("trash", "remove", "move", "copy", "rename", "mkdir", "set", "save"):
            a.bump(Risk.HIGH if sub in ("remove",) else Risk.MEDIUM, f"gio {sub} modifies files")

    def _cmd_gh(self, a, args, priv):
        sub = next((x for x in args if not x.startswith("-")), "")
        a.network = True
        rest = [x for x in args if not x.startswith("-")]
        if sub in ("repo", "pr", "issue", "release", "gist") and len(rest) > 1 and rest[1] in ("delete",):
            a.bump(Risk.HIGH, f"gh {sub} delete")
        elif sub in ("status", "auth", "api", "search", "browse", "help", "") or (len(rest) > 1 and rest[1] in ("list", "view", "status", "diff", "checks")):
            if sub == "api" and any(x in ("-X", "--method") for x in args):
                a.bump(Risk.MEDIUM, "gh api write request")
            return
        else:
            a.bump(Risk.MEDIUM, f"gh {sub} changes GitHub state")

    def _cmd_xdg_open(self, a, args, priv):
        return

    def _cmd_top(self, a, args, priv):
        if "-b" not in args:
            a.interactive = True

    def _cmd_tee(self, a, args, priv):
        a.bump(Risk.MEDIUM, "tee writes files")
        for t in [x for x in args if not x.startswith("-")]:
            self._check_write_target(a, t, "tee")

    def _cmd_ln(self, a, args, priv):
        a.bump(Risk.MEDIUM, "creates links")
        targets = [x for x in args if not x.startswith("-")]
        if targets:
            self._check_write_target(a, targets[-1], "ln")
        if any("f" in x for x in args if x.startswith("-") and not x.startswith("--")):
            a.bump(Risk.MEDIUM, "ln -f replaces existing files")

    def _cmd_cp(self, a, args, priv):
        a.bump(Risk.MEDIUM, "copies files (may overwrite)")
        targets = [x for x in args if not x.startswith("-")]
        if targets:
            self._check_write_target(a, targets[-1], "cp")


def is_privileged_command(command: str) -> bool:
    try:
        toks = _tokenize(command)
    except ValueError:
        return False
    return any(os.path.basename(t) in PRIVILEGE_WRAPPERS for t in toks[:3])


def quote(value: str) -> str:
    return shlex.quote(value)
