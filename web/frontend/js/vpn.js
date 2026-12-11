// VPN & Privacy – one page: NordVPN (official client), Tor (JARVIS-managed, user mode) and other NetworkManager VPN profiles.
// The banner shows which service is really active (live checks) and warns about unsupported combinations.
import { get, isDesktop, post } from "./api.js";
import { h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";
import { nordPanel, torPanel } from "./privacy.js";
import { nmPanel } from "./vpnnm.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const LABEL = { nordvpn: "NordVPN", tor: "Tor", other_vpn: "Other VPN", disconnected: "Disconnected", conflict: "CONFLICT" };

export async function vpn(root) {
  let tab = sessionStorage.getItem("jarvis_vpn_tab") || "nordvpn", ov = null, current = null;
  const banner = h("div"), tabs = h("div", { class: "tabs" }), body = h("div");

  async function refreshOverview() {
    try { ov = await get("/api/privacy/overview"); } catch (e) { return set(banner, h("div", { class: "banner err" }, `Cannot read privacy status: ${e.message}`)); }
    const on = (k) => ov.active.includes(k);
    set(banner, h("div", { class: `banner ${ov.mode === "disconnected" ? "" : ov.mode === "conflict" ? "err" : "ok"}` }, h("div", { class: "row wrap" },
      h("b", {}, "Active now:"), pill(LABEL[ov.mode] || ov.mode, ov.mode === "conflict" ? "err" : ov.mode === "disconnected" ? "" : "ok"),
      h("span", { class: "row", style: { gap: "6px" } }, pill(`NordVPN ${on("nordvpn") ? "ON" : ov.nordvpn.installed ? "off" : "not installed"}`, on("nordvpn") ? "ok" : ""),
        pill(`Tor ${ov.tor.connected ? "ON (verified)" : ov.tor.running ? "starting…" : ov.tor.installed ? "off" : "not installed"}`, ov.tor.connected ? "ok" : ov.tor.running ? "warn" : ""),
        pill(`Other VPN ${on("other_vpn") ? ov.other_vpn.join(", ") : "off"}`, on("other_vpn") ? "ok" : "")),
      h("span", { style: { marginLeft: "auto" } }), ov.active.length ? h("button", { class: "btn sm danger", onclick: disconnectAll }, "Disconnect everything") : null),
      ov.warnings.map((w) => h("div", { class: "muted", style: { color: "var(--warn)", marginTop: "6px" } }, "⚠ ", w))));
  }
  async function disconnectAll() {
    if (!(await modal("Disconnect everything?", h("div", {}, "NordVPN, Tor and any NetworkManager VPN will be turned off. Your traffic will then use your normal connection."), [{ label: "Disconnect all", class: "danger" }]))) return;
    const res = [];
    if (ov.nordvpn.connected) res.push(post("/api/nordvpn/disconnect").catch((e) => toast({ title: "NordVPN", body: e.message, level: "error" })));
    if (ov.tor.running) res.push(post("/api/tor/stop").catch((e) => toast({ title: "Tor", body: e.message, level: "error" })));
    if (ov.other_vpn.length) res.push(post("/api/vpn/disconnect").catch((e) => toast({ title: "VPN", body: e.message, level: "error" })));
    await Promise.all(res); await refreshOverview(); mount(tab);
  }

  async function mount(which) {
    tab = which; sessionStorage.setItem("jarvis_vpn_tab", which);
    current?.destroy?.(); current = null;
    set(tabs, [["nordvpn", "NordVPN"], ["tor", "Tor"], ["other", "Other VPN profiles"]].map(([k, l]) => h("button", { class: `tab ${tab === k ? "active" : ""}`, onclick: () => mount(k) }, l)));
    const box = h("div"); set(body, box);
    if (which === "nordvpn") current = await nordPanel(box, refreshOverview);
    else if (which === "tor") current = await torPanel(box, refreshOverview);
    else { const lc = await nmPanel(box); current = { destroy: () => lc?.() }; }
  }

  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "VPN & Privacy"), h("div", { class: "sub" }, "NordVPN through its official client, Tor as a verified local proxy, and other VPN profiles. NordVPN and Tor are never run together automatically."))), banner, tabs, body);
  await refreshOverview(); await mount(tab);
  const poll = poller(() => refreshOverview(), 8000); poll.start();
  return lifecycle(() => { poll.stop(); current?.destroy?.(); }, { onShow: () => { poll.start(); mount(tab); }, onHide: () => { poll.stop(); current?.destroy?.(); current = null; } });
}
