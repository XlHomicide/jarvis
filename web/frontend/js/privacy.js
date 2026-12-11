// NordVPN and Tor panels. Everything displayed is read from the official NordVPN client / JARVIS's Tor process through
// /api/nordvpn and /api/tor – nothing is simulated, and failures show the real error.
import { get, isDesktop, post, put } from "./api.js";
import { card, duration, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const stat = (label, value, cls = "") => h("div", { class: `stat ${cls}` }, h("small", {}, label), h("b", {}, value ?? "–"));

export async function call(fn, ok) {
  try {
    const r = await fn();
    if (r && r.pending_approval) { toast({ title: "Approval requested", body: `Request #${r.approval_id} – approve it in Approvals.`, level: "warning" }, 9000); return null; }
    if (r && r.ok === false) { toast({ title: "Action failed", body: r.error || "See details", level: "error" }, 14000); return null; }
    if (ok) toast({ title: ok });
    return r;
  } catch (e) { toast({ title: "Action failed", body: e.message, level: "error" }, 14000); return null; }
}
const checks = (d) => card(`Diagnostics – ${d.summary}`, h("div", { class: "col" }, d.checks.map((c) => h("div", { class: "row wrap" },
  pill(c.ok ? "ok" : "problem", c.ok ? "ok" : "err"), h("b", {}, c.check), h("span", { class: "muted" }, c.detail), c.fix ? h("span", {}, "→ ", c.fix) : null))));
const history = async (provider) => {
  const rows = await get(`/api/privacy/history?provider=${provider}`).catch(() => []);
  return card("History", rows.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["When", "Action", "Result", "Detail", "IP before → after"].map((x) => h("th", {}, x))),
    rows.slice(0, 20).map((r) => h("tr", {}, h("td", { class: "muted" }, new Date(r.at * 1000).toLocaleString()), h("td", {}, r.action), h("td", {}, pill(r.ok ? "ok" : "failed", r.ok ? "ok" : "err")),
      h("td", { class: "mono" }, (r.detail || "").slice(0, 160)), h("td", { class: "mono muted" }, r.ip_before ? `${r.ip_before} → ${r.ip_after || "?"}` : "–"))))) : empty("Nothing yet."));
};

// ====================================================================== NordVPN
export async function nordPanel(root, refreshOverview) {
  const top = h("div"), controls = h("div"), extra = h("div"), hist = h("div");
  let cat = null, st = null;
  async function load() {
    st = await get("/api/nordvpn/status");
    drawTop();
    if (st.installed && !cat) { cat = await get("/api/nordvpn/catalogue").catch(() => null); }
    drawControls();
  }
  function drawTop() {
    if (!st.installed) {
      return set(top, card("NordVPN is not installed", h("div", { class: "col" },
        h("div", { class: "banner warn" }, "The official NordVPN Linux app was not found on this computer. JARVIS controls NordVPN only through that official client."),
        isDesktop ? h("div", { class: "row wrap" }, btn("Show the official installer", showInstaller, "primary"), h("span", { class: "muted" }, "You read it first; JARVIS never runs it for you.")) : h("div", { class: "muted" }, "Install it from the desktop app."),
        h("div", { class: "muted" }, "After installing: run `nordvpn login`, make sure your user is in the `nordvpn` group (log out and in), then press Refresh."),
        btn("Run diagnostics", diagnose, "sm"))));
    }
    const on = st.connected;
    set(top, card("NordVPN", h("div", { class: "col" },
      st.needs_login ? h("div", { class: "banner warn" }, "Not logged in to NordVPN. ", isDesktop ? btn("Log in (opens a Kali terminal)", () => terminal("login"), "sm primary") : null,
        h("div", { class: "muted" }, "The login is completed by you in the terminal/browser – JARVIS never sees your account password or token.")) : null,
      st.error ? h("div", { class: "banner err" }, st.error) : null,
      h("div", { class: `banner ${on ? "ok" : ""}` }, h("b", {}, on ? `Connected to ${st.server || "NordVPN"}` : "Disconnected")),
      h("div", { class: "statbox" }, stat("Status", on ? "CONNECTED" : "DISCONNECTED", on ? "ok" : "err"), stat("Server", st.server), stat("Country", st.country), stat("City", st.city), stat("Technology", st.technology ? `${st.technology} ${st.protocol || ""}` : "–"),
        stat("Connected for", st.uptime), stat("Transfer", st.transfer), stat("Daemon", st.daemon?.active ? "running" : `not running (${st.daemon?.state})`, st.daemon?.active ? "ok" : "err"),
        stat("In 'nordvpn' group", st.in_nordvpn_group === false ? "NO" : st.in_nordvpn_group ? "yes" : "unknown", st.in_nordvpn_group === false ? "err" : "")),
      h("div", { class: "row wrap" }, btn("Refresh", load, "sm"), btn("Diagnose", diagnose, "sm")))));
  }
  async function drawControls() {
    if (!st.installed) return set(controls);
    const country = h("select", { class: "input" }, h("option", { value: "" }, "Fastest (any country)"), (cat?.countries || []).map((c) => h("option", { value: c }, c.replaceAll("_", " "))));
    const city = h("select", { class: "input" }, h("option", { value: "" }, "Any city"));
    const group = h("select", { class: "input" }, h("option", { value: "" }, "Standard servers"), (cat?.groups || []).map((g) => h("option", { value: g }, g.replaceAll("_", " "))));
    country.onchange = async () => { set(city, h("option", { value: "" }, "Any city")); if (!country.value) return; const cs = await get(`/api/nordvpn/cities?country=${encodeURIComponent(country.value)}`).catch(() => []); cs.forEach((c) => city.append(h("option", { value: c }, c.replaceAll("_", " ")))); };
    const settingsBox = h("div", { class: "col" });
    set(controls, card("Connect", h("div", { class: "col" }, h("div", { class: "grid g3" }, h("label", { class: "field" }, "Country", country), h("label", { class: "field" }, "City", city), h("label", { class: "field" }, "Specialty servers", group)),
      h("div", { class: "row wrap" },
        btn(st.connected ? "Switch server" : "Connect", () => connect({ country: country.value || undefined, city: city.value || undefined, group: group.value || undefined }), "primary"),
        st.connected ? btn("Disconnect", () => act("disconnect"), "danger") : null, st.connected ? btn("Reconnect", () => act("reconnect")) : null),
      cat ? null : h("div", { class: "muted" }, "Server lists are unavailable (log in first, then Refresh)."))),
      card("Client settings", settingsBox));
    drawSettings(settingsBox);
  }
  async function drawSettings(box) {
    const s = await get("/api/nordvpn/settings").catch(() => ({ error: "unavailable" }));
    const ks = /enabled|on/i.test(s.kill_switch || s.killswitch || ""), ac = /enabled|on/i.test(s.auto_connect || s.autoconnect || "");
    set(box, s.error ? h("div", { class: "banner warn" }, s.error) : h("div", { class: "statbox" }, stat("Kill switch", ks ? "ON" : "off", ks ? "warn" : ""), stat("Auto-connect", ac ? "ON" : "off"), stat("Technology", s.technology || "–")),
      isDesktop ? h("div", { class: "row wrap" },
        btn(ks ? "Turn kill switch off" : "Turn kill switch on…", async () => {
          if (!ks && !(await modal("Enable NordVPN kill switch?", h("div", { class: "col" }, h("div", { class: "banner warn" }, "With the kill switch on, ALL internet traffic is blocked whenever NordVPN is not connected – including JARVIS's own access to AI services."),
            h("div", { class: "muted" }, "It is implemented by NordVPN's official client (its own firewall rules). JARVIS changes no firewall rules itself. You can turn it off here at any time.")), [{ label: "Enable kill switch", class: "danger" }]))) return;
          await act("set", { name: "killswitch", value: ks ? "off" : "on", confirm: true }); drawSettings(box); }, "sm"),
        btn(ac ? "Turn auto-connect off" : "Turn auto-connect on", async () => { await act("set", { name: "autoconnect", value: ac ? "off" : "on" }); drawSettings(box); }, "sm")) : h("div", { class: "muted" }, "Change these from the desktop app."));
  }
  async function connect(body) {
    const r = await call(() => post("/api/nordvpn/connect", body));
    if (r?.ok) { const x = r.result; toast({ title: x.protected ? "NordVPN connected – verified" : "NordVPN connected – protection NOT verified", body: `${x.server || ""} ${x.country || ""} · IP ${x.ip_before} → ${x.ip_after}`, level: x.protected ? "info" : "warning" }, 9000); }
    else if (r === null) { /* call() already showed the real error */ }
    await load(); refresh();
  }
  async function act(what, body) {
    const r = await call(() => post(`/api/nordvpn/${what}`, body));
    if (r && what !== "set" && r.ok) toast({ title: `NordVPN ${what}ed` });
    await load(); refresh(); return r;
  }
  async function showInstaller() {
    let d; try { d = await get("/api/nordvpn/installer"); } catch (e) { return toast({ title: "Could not fetch the official installer", body: e.message, level: "error" }, 12000); }
    const ok = await modal("Official NordVPN installer – read before running", h("div", { class: "col" },
      h("div", { class: "muted" }, `${d.url} · ${d.bytes} bytes · SHA-256 ${d.sha256}`), h("pre", { class: "out", style: { maxHeight: "50vh", overflow: "auto" } }, d.script),
      h("div", { class: "banner warn" }, "JARVIS does not run this. The button below opens a Kali terminal and TYPES the install command; nothing happens until you press Enter there.")),
      [{ label: "Type command in a terminal" }]);
    if (ok) { await call(() => post("/api/nordvpn/terminal", { what: "install" }), "Command typed – press Enter in the terminal to run it"); location.hash = "#/terminal"; }
  }
  async function terminal(what) { if (await call(() => post("/api/nordvpn/terminal", { what }))) location.hash = "#/terminal"; }
  async function diagnose() { const d = await get("/api/nordvpn/diagnose"); set(extra, checks(d)); }

  root.append(h("div", { class: "col" }, top, controls, extra, hist));
  await load(); set(hist, await history("nordvpn"));
  const poll = poller(() => load().catch(() => {}), 10000);
  setTimeout(() => poll.start(), 10000);
  return { poll, destroy: () => poll.stop() };
}

// ====================================================================== Tor
export async function torPanel(root, refreshOverview) {
  const top = h("div"), usage = h("div"), cfgBox = h("div"), extra = h("div"), hist = h("div");
  let st = null, bootstrapping = false, verifyNext = false;
  async function load(verify = false) {
    st = await get(`/api/tor/status?verify=${verify}`);
    bootstrapping = !!st.running && !st.bootstrapped;
    draw();
  }
  const bar = (n) => h("div", { class: "bar", style: { height: "10px" } }, h("i", { style: { width: `${n}%` } }));
  function draw() {
    if (!st.installed) return set(top, card("Tor is not installed", h("div", { class: "col" }, h("div", { class: "banner warn" }, "The `tor` package was not found."),
      isDesktop ? btn("Install 'tor' via apt (needs approval)", () => call(() => post("/api/tools/execute", { tool: "manage_package", args: { manager: "apt", action: "install", name: "tor" } }), "Requested – approve it in Approvals"), "primary") : null)));
    const b = st.bootstrap || { progress: 0 };
    const state = !st.running ? "STOPPED" : st.connected ? "CONNECTED (verified)" : st.bootstrapped ? "BOOTSTRAPPED – verifying" : `STARTING ${b.progress}%`;
    set(top, card("Tor", h("div", { class: "col" },
      h("div", { class: `banner ${st.connected ? "ok" : st.running ? "warn" : ""}` }, h("b", {}, state), st.running && !st.connected ? " – not a working Tor connection until bootstrap reaches 100% and the exit check passes." : ""),
      st.running ? h("div", { class: "col" }, h("div", { class: "row wrap" }, h("b", {}, `Bootstrap ${b.progress}%`), h("span", { class: "muted" }, b.summary || "")), bar(b.progress)) : null,
      h("div", { class: "statbox" }, stat("Process", st.running ? `running (pid ${st.pid})` : "stopped", st.running ? "ok" : ""), stat("SOCKS proxy", st.socks), stat("Verified exit IP", st.exit_ip || "–", st.connected ? "ok" : ""),
        stat("Circuits", st.circuits ? String(st.circuits.length) : "–"), stat("System tor service", st.system_service?.any_active ? "active (separate)" : "not used")),
      st.verification && !st.verification.verified ? h("div", { class: "banner err" }, st.verification.detail) : null,
      st.circuits?.length ? h("div", { class: "col" }, h("b", {}, "Current circuits (your computer → relays → exit)"), st.circuits.map((c) => h("div", { class: "mono" }, `#${c.id}  ${c.hops.join("  →  ")}  (${c.purpose || "?"})`))) : null,
      h("div", { class: "row wrap" },
        st.running ? btn("Stop Tor", () => act("stop"), "danger") : btn("Start Tor", () => act("start"), "primary"), st.running ? btn("Restart (new circuits)", () => act("restart")) : null,
        btn("Verify through Tor", () => load(true), "sm"), btn("Refresh", () => load(false), "sm"), btn("Diagnose", diagnose, "sm"), isDesktop ? btn("Show Tor log", showLog, "sm") : null))));
    drawUsage(); drawConfig();
  }
  async function act(what) {
    const r = await call(() => post(`/api/tor/${what}`, {}));
    if (r?.ok === false || r === null) { /* real error already shown */ }
    await load(false); refreshOverview();
  }
  async function drawUsage() {
    const u = await get("/api/tor/usage").catch(() => null); if (!u) return;
    const row = (label, text) => h("div", { class: "col" }, h("small", { class: "muted" }, label), h("div", { class: "row" }, h("code", { class: "mono", style: { overflowWrap: "anywhere" } }, text), btn("Copy", () => navigator.clipboard?.writeText(text).then(() => toast({ title: "Copied" })), "sm")));
    set(usage, card("Using Tor (browser and command-line guidance)", h("div", { class: "col" }, row("SOCKS proxy", u.socks), row("curl", u.curl), row("torsocks", u.torsocks), h("div", { class: "col" }, h("small", { class: "muted" }, "Firefox / browser proxy"), h("div", {}, u.firefox)), h("div", { class: "muted" }, u.note))));
  }
  async function drawConfig() {
    const c = st.config;
    const cc = h("input", { class: "input", value: (c.exit_countries || []).join(", "), placeholder: "e.g. gb, de, nl (empty = any)" });
    const strict = h("input", { type: "checkbox", checked: c.strict_exit });
    const port = h("input", { class: "input", type: "number", value: c.socks_port }), cport = h("input", { class: "input", type: "number", value: c.control_port });
    const br = h("textarea", { class: "input", rows: 3, placeholder: "One bridge per line, e.g. obfs4 1.2.3.4:443 FINGERPRINT cert=… iat-mode=0" }, (c.bridges || []).join("\n"));
    set(cfgBox, card("Tor configuration", isDesktop ? h("div", { class: "col" }, h("div", { class: "grid g2" }, h("label", { class: "field" }, "SOCKS port", port), h("label", { class: "field" }, "Control port", cport)),
      h("label", { class: "field" }, "Preferred exit countries", cc), h("label", { class: "switch" }, strict, "Only use those countries (strict – fails if none are available)"), h("label", { class: "field" }, "Bridges (optional, for restricted networks)", br),
      btn("Save", async () => {
        const body = { socks_port: +port.value, control_port: +cport.value, exit_countries: cc.value.split(",").map((x) => x.trim()).filter(Boolean), strict_exit: strict.checked, bridges: br.value.split("\n").map((x) => x.trim()).filter(Boolean) };
        try { const r = await put("/api/tor/config", body); toast({ title: r.valid ? "Saved" : "Saved – but Tor rejects it", body: r.valid ? (r.restart_needed ? "Restart Tor to apply." : "") : r.detail, level: r.valid ? "info" : "error" }, 9000); load(false); }
        catch (e) { toast({ title: "Not saved", body: e.message, level: "error" }, 9000); }
      }, "primary sm"), h("div", { class: "muted" }, "Config is written to a private torrc and validated with `tor --verify-config` before use. Tor runs as your user, bound to 127.0.0.1 only.")) : h("div", { class: "muted" }, "Change Tor settings from the desktop app.")));
  }
  async function diagnose() { set(extra, checks(await get("/api/tor/diagnose"))); }
  async function showLog() { const r = await get("/api/tor/log"); modal("Tor log", h("pre", { class: "out", style: { maxHeight: "60vh", overflow: "auto" } }, r.log || "(empty)"), []); }

  root.append(h("div", { class: "col" }, top, usage, cfgBox, extra, hist));
  await load(false); set(hist, await history("tor"));
  // while Tor is starting, poll every 2 s so progress is live; once running, every 5 s (and verify automatically after bootstrap)
  let alive = true, timer = 0;
  const tick = async () => { if (!alive) return; try { await load(!bootstrapping && st?.bootstrapped && !st?.connected); } catch { /* shown by the next successful poll */ } timer = setTimeout(tick, bootstrapping ? 2000 : 5000); };
  timer = setTimeout(tick, 2000);
  return { destroy: () => { alive = false; clearTimeout(timer); } };
}
