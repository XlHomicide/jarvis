// Command Hub – circular floating navigation around the JARVIS core. Every node is a real page; the live badges
// (VPN, downloads, terminals, approvals, voice) come from the real endpoints, nothing is decorative data.
import { bus, get, isDesktop } from "./api.js";
import { h } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";
import { voice } from "./voice.js";

const SVGNS = "http://www.w3.org/2000/svg";
const svg = (t, a = {}) => { const e = document.createElementNS(SVGNS, t); for (const [k, v] of Object.entries(a)) e.setAttribute(k, v); return e; };

// Nodes come from the one navigation configuration (backend core/intelligence/ui_apps.py → /api/ui/apps).
async function hubConfig() {
  let apps = null;
  try { apps = await get("/api/ui/apps"); } catch { try { apps = JSON.parse(localStorage.getItem("jarvis_apps") || "null"); } catch { apps = null; } }
  return (apps || []).filter((a) => a.hub !== null && a.hub !== undefined).sort((a, b) => a.hub - b.hub)
    .filter((a) => isDesktop || !a.desktop_only).map((a) => [a.route, a.icon, a.hub_label || a.name]);
}

export async function hub(root) {
  const nodes = await hubConfig();
  if (!nodes.length) { root.append(h("div", { class: "banner err" }, "The navigation configuration could not be loaded from the JARVIS core.")); return; }
  const stage = h("div", { class: "hub-stage" });
  const lines = svg("svg", { class: "hub-lines", viewBox: "0 0 100 100", "aria-hidden": "true" });
  const core = h("button", { class: "hub-core", title: "Talk to JARVIS", "aria-label": "JARVIS core – open the assistant", onclick: () => (location.hash = "#/command") },
    h("div", { class: "hub-ring r1" }), h("div", { class: "hub-ring r2" }), h("div", { class: "hub-ring r3" }),
    h("img", { src: "/static/icons/jarvis.svg", alt: "", draggable: "false" }), h("span", { class: "hub-state" }, "STANDING BY"));
  const label = h("div", { class: "hub-label", "aria-live": "polite" }, "Choose an application");
  const badges = {};
  const els = nodes.map(([key, icon, name], i) => {
    const a = h("a", { class: "hub-node", href: `#/${key}`, "data-key": key, "aria-label": name,
      onmouseenter: () => (label.textContent = name), onfocus: () => (label.textContent = name), onpointerdown: () => (label.textContent = name),
      onmouseleave: () => (label.textContent = "Choose an application") },
      h("span", { class: "ico" }, icon), h("span", { class: "nm" }, name), (badges[key] = h("span", { class: "hub-badge", hidden: true })));
    return a;
  });

  // place nodes on a circle (percent coordinates of the square stage) and draw a glowing line core → node
  function layout() {
    const n = els.length, r = 40;                                            // radius as % of the stage
    lines.replaceChildren();
    els.forEach((el, i) => {
      const ang = (-90 + (360 / n) * i) * Math.PI / 180;
      const x = 50 + r * Math.cos(ang), y = 50 + r * Math.sin(ang);
      el.style.left = `${x}%`; el.style.top = `${y}%`; el.style.setProperty("--i", i);
      const ln = svg("line", { x1: 50, y1: 50, x2: x, y2: y, class: "hub-line", "data-key": el.dataset.key });
      lines.append(ln);
    });
    lines.append(svg("circle", { cx: 50, cy: 50, r, class: "hub-orbit" }));
  }
  layout();
  stage.append(lines, ...els, core);

  const list = h("div", { class: "hub-list" }, nodes.map(([key, icon, name]) => h("a", { class: "hub-li", href: `#/${key}` }, h("span", { class: "ico" }, icon), name)));
  const toggle = h("button", { class: "btn sm hub-toggle", onclick: () => root.classList.toggle("hub-listmode") }, "☰ List view");
  root.classList.add("hub-view");
  root.append(h("div", { class: "hub-wrap" }, stage, label, list, toggle));

  const setActive = () => {
    const cur = location.hash.replace(/^#\//, "").split("?")[0];
    els.forEach((e) => e.classList.toggle("active", e.dataset.key === cur));
    lines.querySelectorAll(".hub-line").forEach((l) => l.classList.toggle("on", l.dataset.key === cur));
  };
  setActive();
  els.forEach((e) => e.addEventListener("pointerenter", () => lines.querySelector(`.hub-line[data-key="${e.dataset.key}"]`)?.classList.add("hot")));
  els.forEach((e) => e.addEventListener("pointerleave", () => lines.querySelector(`.hub-line[data-key="${e.dataset.key}"]`)?.classList.remove("hot")));

  const setBadge = (key, text, cls = "") => { const b = badges[key]; if (!b) return; b.hidden = !text; b.textContent = text || ""; b.className = `hub-badge ${cls}`; };
  async function refresh() {
    try {
      const [m, st] = await Promise.all([get("/api/monitor"), get("/api/status")]);
      setBadge("vpn", m.vpn.connected ? "ON" : m.vpn.error ? "!" : "OFF", m.vpn.connected ? "ok" : "warn");
      setBadge("downloads", m.downloads.active ? String(m.downloads.active) : "", "info");
      setBadge("terminal", m.terminal.sessions.filter((t) => t.alive).length ? String(m.terminal.sessions.filter((t) => t.alive).length) : "", "info");
      setBadge("modules", String(m.modules.filter((x) => x.enabled && x.status !== "operational").length || ""), "warn");
      setBadge("dashboard", st.pending_approvals ? String(st.pending_approvals) : "", "warn");
    } catch { /* hub still works without badges */ }
  }
  const offs = [bus.on("voice.state", (s) => { core.dataset.state = s; core.querySelector(".hub-state").textContent = ({ idle: "STANDING BY", wake: "AWAITING WAKE WORD", listening: "LISTENING", thinking: "PROCESSING", speaking: "SPEAKING" })[s] || s.toUpperCase(); }),
    bus.on("download.progress", refresh), bus.on("approval.requested", refresh), bus.on("approval.decided", refresh)];
  const poll = poller(refresh, 20000);
  poll.start();
  const onHash = () => setActive();
  window.addEventListener("hashchange", onHash);
  if (voice.state) core.dataset.state = voice.state;
  return lifecycle(() => { offs.forEach((o) => o()); poll.stop(); window.removeEventListener("hashchange", onHash); },
    { onShow: () => { poll.start(); setActive(); }, onHide: () => poll.stop() });
}
