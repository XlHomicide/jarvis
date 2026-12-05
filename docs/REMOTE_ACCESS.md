# Remote access (iPhone and other devices)

The core listens on **127.0.0.1 only**. It is never exposed directly. Remote devices reach it through
**Tailscale** (encrypted WireGuard network, only your devices):

```bash
sudo tailscale up                         # log this computer into your tailnet (currently logged out)
tailscale serve --bg 8777                 # HTTPS inside the tailnet → http://127.0.0.1:8777
tailscale serve status                    # shows https://<machine>.<tailnet>.ts.net
```

On the iPhone: install Tailscale, sign in with the same account, open the `https://…ts.net` URL in
Safari → Share → **Add to Home Screen** (installs the JARVIS PWA).

## How remote requests are treated

* Any request carrying proxy headers (Tailscale adds them) is **remote**, even though it arrives from loopback.
  The desktop token is refused for remote requests, so a remote client must log in with the owner password.
* Create the owner password from the desktop app (setup is loopback-only). Minimum 10 characters, Argon2 hashed;
  5 failures in 15 minutes locks the account for that address. Tokens are JWTs that can be revoked (logout).
* Remote clients can chat, view everything, manage tasks, decide improvement proposals and approve most actions,
  each logged in the audit log with `source=remote`.
* **Desktop-only**: changing API keys, allowed folders, extension repositories, raising autonomy, switching to a
  less-tested update channel or automatic updates, approving privileged actions (sudo, installs, updates) and
  deploying code changes that touch protected paths.

## Do not

* Do not use `tailscale funnel` (public internet) for the UI. Funnel is only for Twilio webhooks
  if you want two-way phone calls (`JARVIS_PUBLIC_URL`); webhook requests are verified with Twilio signatures.
* Do not change `JARVIS_HOST` to `0.0.0.0`.
