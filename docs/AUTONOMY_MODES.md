# Autonomy modes

| Mode | Analyse & propose | Develop in isolated workspaces | Auto-install low-risk validated extensions | Scheduled maintenance |
|---|:-:|:-:|:-:|:-:|
| **1 Suggest** | ✔ | – | – | – |
| **2 Develop** (default) | ✔ | ✔ | – | – |
| **3 Approved autonomy** | ✔ | ✔ | ✔ (no sensitive permissions, local only) | ✔ |
| **4 Maintenance autonomy** | ✔ | – | – | ✔ |

Maintenance = diagnostics, dependency check, regression suite, capability discovery, update checks (and validated
stable updates if the update policy is `auto` in mode 3).

## Rules that no mode can change

* Changing the mode is an owner action in the Evolution Centre (audited). **There is no AI tool for it.** Raising
  autonomy is desktop-only; lowering it works from the phone.
* Always require explicit approval: privilege escalation, security-policy changes, destructive operations, external
  communications, financial operations (trading is forbidden outright), authentication changes, update-system changes,
  major architectural changes, extensions with sensitive permissions, and deploying code changes.
* Protected paths (`security/`, `updater/`, `evolution/{autonomy,sandbox,testing,extensions}.py`, `backend/api/app.py`,
  `core/orchestration/registry.py`, `database/db.py`, `systemd/`, `scripts/install.sh`): deployments touching them can
  only be approved at the computer.
* Generated code always runs in the sandbox first and never receives root.
