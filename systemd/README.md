`jarvis-core.service` is a **user** unit. `scripts/install.sh` copies it to `~/.config/systemd/user/`
(with the real install path) and enables it. To start at boot without logging in:

    sudo loginctl enable-linger "$USER"

`NoNewPrivileges` is left off on purpose: JARVIS asks the owner before using `sudo` and needs it to work
when approved. All privilege escalation goes through the approval system (desktop-only approval).
