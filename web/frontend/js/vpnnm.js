// VPN Manager – drives the real NetworkManager VPN connections through /api/vpn. Every value shown comes from the
// operating system; "protected" appears only when the backend verified that the public IP changed.
import { api, bus, del, get, isDesktop, post } from "./api.js";
import { duration, card, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const stat = (label, value, cls = "") => h("div", { class: `stat ${cls}` }, h("small", {}, label), h("b", {}, value ?? "–"));

async function call(fn, ok) {
  try {
    const r = await fn();
    if (r && r.pending_approval) toast({ title: "Approval requested", body: `Request #${r.approval_id} – approve it in Approvals.`, level: "warning" }, 9000);
    else if (r && r.ok === false) toast({ title: "VPN action failed", body: r.error || "See details", level: "error" }, 12000);
    else if (ok) toast({ title: ok });
    return r;
  } catch (e) { toast({ title: "VPN error", body: e.message, level: "error" }, 12000); return null; }
}

export async function nmPanel(root) {
  const top = h("div"), profilesBox = h("div"), diagBox = h("div"), histBox = h("div"), toolsBox = h("div");
  const search = h("input", { class: "input", placeholder: "Search profiles / servers…", oninput: () => drawProfiles() });
  let state = null, profiles = [], busy = false;

  async function load(withIp = true) {
    if (busy) return; busy = true;
    try {
      state = await get(`/api/vpn/status?ip=${withIp}`);
      profiles = state.profiles || [];
      drawTop(); drawProfiles(); drawTools();
    } catch (e) { set(top, card(null, h("div", { class: "banner err" }, `Cannot read VPN status: ${e.message}`))); }
    finally { busy = false; }
  }

  function drawTop() {
    const s = state, on = s.connected;
    const loc = s.location || {};
    set(top, card("Connection", h("div", { class: "col" },
      s.error ? h("div", { class: "banner err" }, s.error) : null,
      h("div", { class: `banner ${on ? (s.protected ? "ok" : "warn") : ""}` },
        h("b", {}, on ? `VPN connected: ${s.profile}` : "VPN disconnected"), " – ",
        on ? (s.verification || "") : "your traffic is not going through a VPN tunnel."),
      h("div", { class: "statbox" },
        stat("Status", on ? "CONNECTED" : "DISCONNECTED", on ? "ok" : "err"),
        stat("Provider / type", on ? ({ wireguard: "WireGuard", vpn: "OpenVPN / NM plugin" }[s.type] || s.type) : "–"),
        stat("Profile (server)", s.profile || "–"),
        stat("Exit location", [loc.city, loc.region, loc.country].filter(Boolean).join(", ") || "unknown (lookup unavailable)"),
        stat("Public IP", s.public_ip || "unavailable"),
        stat("Network owner", loc.org || "–"),
        stat("Connected for", s.duration_s != null ? duration(s.duration_s) : "–"),
        stat("Protection verified", on ? (s.protected ? "YES – IP changed" : "NO") : "n/a", on ? (s.protected ? "ok" : "warn") : "")),
      h("div", { class: "muted", style: { fontSize: "12px" } }, "Exit location comes from an IP lookup of your current public IP, not from the profile name. Kill switch: ", s.kill_switch?.detail || ""),
      h("div", { class: "row wrap" },
        on ? btn("Disconnect", () => act("disconnect"), "danger") : null,
        on ? btn("Reconnect", () => act("reconnect")) : null,
        btn("Refresh", () => load(true), "sm"), btn("Check DNS", dnsCheck, "sm"), btn("Diagnose", diagnose, "sm")))));
  }

  function drawProfiles() {
    const q = search.value.toLowerCase();
    const list = profiles.filter((p) => p.name.toLowerCase().includes(q)).sort((a, b) => (b.favourite - a.favourite) || a.name.localeCompare(b.name));
    set(profilesBox, card(`Profiles (${profiles.length})`, h("div", { class: "col" },
      h("div", { class: "row wrap" }, search, isDesktop ? h("label", { class: "btn" }, "Import .ovpn / .conf…", h("input", { type: "file", accept: ".ovpn,.conf", hidden: true, onchange: importFile })) : null),
      list.length ? list.map((p) => h("div", { class: "row wrap", style: { gap: "8px", padding: "6px 0", borderTop: "1px solid var(--line)" } },
        btn(p.favourite ? "★" : "☆", async () => { await call(() => post("/api/vpn/favourite", { profile: p.name })); load(false); }, "sm icon"),
        h("b", {}, p.name), pill(p.type === "wireguard" ? "WireGuard" : "OpenVPN/NM"), p.active ? pill("active", "ok") : null,
        h("span", { style: { marginLeft: "auto" } }),
        p.active ? null : btn("Connect", () => act("connect", p.name), "primary sm"),
        isDesktop ? btn("Auto-connect…", async () => { const on = await modal(`Auto-connect ${p.name}`, h("div", {}, "Connect this profile automatically whenever NetworkManager brings up a network?"), [{ label: "Enable", value: "on" }, { label: "Disable", value: "off", class: "" }]);
          if (on) await call(() => post("/api/vpn/autoconnect", { profile: p.name, on: on === "on" }), "Saved"); }, "sm") : null,
        isDesktop ? btn("Remove", async () => { if (await modal("Remove profile?", h("div", {}, `Delete "${p.name}" from NetworkManager?`), [{ label: "Remove", class: "danger" }])) { await call(() => del(`/api/vpn/profiles/${encodeURIComponent(p.name)}`), "Removed"); load(false); } }, "sm danger") : null))
        : empty(profiles.length ? "No profile matches your search." : "No VPN profiles yet. Import your own legitimate .ovpn or WireGuard .conf file."))));
  }

  function drawTools() {
    const t = state.tools || {};
    const missing = t.missing_packages || [];
    set(toolsBox, card("Installed VPN tools", h("div", { class: "col" },
      h("div", { class: "row wrap" }, ["nmcli", "openvpn", "wg", "wg-quick", "nm_openvpn_plugin"].map((k) => pill(`${k}: ${t[k]?.installed ? "installed" : "missing"}`, t[k]?.installed ? "ok" : "warn"))),
      missing.length ? h("div", { class: "banner warn" }, `Missing packages: ${missing.join(", ")}. `,
        isDesktop ? btn("Install via apt (needs approval)", async () => { for (const pkg of missing) await call(() => post("/api/tools/execute", { tool: "manage_package", args: { manager: "apt", action: "install", name: pkg } }), `Requested ${pkg}`); }, "sm primary") : null,
        h("div", { class: "muted" }, "Installing needs your approval on the desktop (Approvals); afterwards press Refresh to verify.")) : h("div", { class: "muted" }, "All tools present."))));
  }

  async function act(what, profile) {
    const r = await call(() => post(`/api/vpn/${what}`, profile ? { profile } : undefined));
    if (r?.ok) {
      const x = r.result || {};
      if (what !== "disconnect") toast({ title: x.protected ? "VPN connected and verified" : "VPN connected – protection NOT verified", body: x.protected ? `Public IP ${x.ip_before} → ${x.ip_after}` : "The public IP did not change.", level: x.protected ? "info" : "warning" }, 9000);
      else toast({ title: x.disconnected ? "VPN disconnected" : "Nothing to disconnect" });
    }
    load(true); loadHistory();
  }

  async function importFile(e) {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    try { const r = await api("/api/vpn/import", { method: "POST", form: fd }); toast({ title: "Imported", body: r.detail }); }
    catch (x) { toast({ title: "Import refused", body: x.message, level: "error" }, 15000); }
    e.target.value = ""; load(false); loadHistory();
  }

  async function diagnose() {
    const d = await get(`/api/vpn/diagnose${state?.profile ? `?profile=${encodeURIComponent(state.profile)}` : ""}`);
    set(diagBox, card(`Diagnostics – ${d.summary}`, h("div", { class: "col" }, d.checks.map((c) => h("div", { class: "row wrap" }, pill(c.ok ? "ok" : "problem", c.ok ? "ok" : "err"), h("b", {}, c.check), h("span", { class: "muted" }, c.detail), c.fix ? h("span", {}, "→ ", c.fix) : null)))));
  }
  async function dnsCheck() {
    const d = await get("/api/vpn/dns-check");
    set(diagBox, card("DNS check", h("div", { class: "col" }, h("div", { class: `banner ${d.possible_leak ? "warn" : d.verified ? "ok" : ""}` }, d.detail),
      d.vpn_dns ? h("div", { class: "mono" }, `VPN DNS: ${d.vpn_dns.join(", ") || "none"}   Physical link DNS: ${d.physical_link_dns.join(", ") || "none"}`) : null,
      d.limits ? h("div", { class: "muted" }, d.limits) : null)));
  }
  async function loadHistory() {
    const rows = await get("/api/vpn/history").catch(() => []);
    set(histBox, card("Connection log", rows.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["When", "Profile", "Action", "Result", "Detail"].map((x) => h("th", {}, x))),
      rows.slice(0, 25).map((r) => h("tr", {}, h("td", { class: "muted" }, new Date(r.at * 1000).toLocaleString()), h("td", {}, r.profile || "–"), h("td", {}, r.action),
        h("td", {}, pill(r.ok ? "ok" : "failed", r.ok ? "ok" : "err")), h("td", { class: "mono", style: { maxWidth: "380px", overflowWrap: "anywhere" } }, (r.detail || "").slice(0, 200))))))
      : empty("No VPN actions yet.")));
  }

  root.append(h("div", { class: "col" }, top, profilesBox, toolsBox, diagBox, histBox));
  await load(true); loadHistory();
  const poll = poller(() => load(false), 15000);
  const offs = [bus.on("connection", () => load(false))];
  poll.start();
  return lifecycle(() => { poll.stop(); offs.forEach((o) => o()); }, { onShow: () => { poll.start(); load(true); }, onHide: poll.stop });
}
