// JARVIS City – every building is a real agent, module or service; colours, lights, progress bars and road traffic are driven by
// the live state from /api/city and by real events on the event bus (agent runs, module jobs, downloads). Nothing is decorative data.
// Rendering: isometric canvas (pan / zoom / day-night) with an automatic flat-2D fallback when frames are slow.
import { bus, get, isDesktop, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";
import { lifecycle } from "./lifecycle.js";

const TW = 76, TH = 38;                           // isometric tile size (world units)
const REDUCED = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const PALETTE = {                                  // status -> [top, left, right, glow]
  active: ["#5fe3ff", "#1d7fb0", "#2aa6d8", "#38d6ff"], idle: ["#3c78b8", "#1d3f6a", "#26558c", "#2a7dff"], warning: ["#ffc24d", "#a56a10", "#cf8a1c", "#ffaa28"],
  error: ["#ff7a8a", "#8f2535", "#bf3347", "#ff5064"], disabled: ["#59657a", "#323b4a", "#3d4859", "#59657a"], paused: ["#a79bff", "#4b4390", "#5f55b5", "#8f82ff"],
  installing: ["#a98bff", "#4a3a9a", "#6a52d0", "#8f6bff"], updating: ["#a98bff", "#4a3a9a", "#6a52d0", "#8f6bff"], missing: ["#3a4458", "#232a38", "#2a3243", "#6b7a99"], stopped: ["#7a8aa5", "#3b4659", "#4a566b", "#7a8aa5"],
};
const SIZE = { hq: [2, 2, 150], agent: [1.1, 1.1, 62], module: [1.5, 1.5, 38], service: [1.5, 1.5, 52], infra: [1.6, 1.6, 30] };
const ICON = { hq: "◎", agent: "⬡", module: "▣", service: "◆", infra: "▤" };
const STATUS_TEXT = { active: "Active", idle: "Idle", warning: "Warning", error: "Failed", disabled: "Disabled", paused: "Paused", installing: "Installing", updating: "Updating", missing: "Not installed", stopped: "Stopped" };

// ---------------------------------------------------------------- layout (presentation only; positions are stable per id)
function layout(buildings) {
  const pos = {}, by = (k) => buildings.filter((b) => b.district === k).sort((a, b) => a.id.localeCompare(b.id));
  pos.hq = [0, 0];
  const services = by("services"); const ring = [];
  for (let i = -3; i <= 3; i += 2) { ring.push([i, -4], [4, i], [-i, 4], [-4, -i]); }
  services.forEach((b, i) => { pos[b.id] = ring[Math.floor((i * ring.length) / Math.max(services.length, 1)) % ring.length] || [4 + i, 0]; });
  const block = (list, cx, cy, step) => { const cols = Math.max(2, Math.ceil(Math.sqrt(list.length * 1.4))); list.forEach((b, i) => { const c = i % cols, r = Math.floor(i / cols); pos[b.id] = [cx + (c - (cols - 1) / 2) * step, cy + (r - (Math.ceil(list.length / cols) - 1) / 2) * step]; }); };
  block(by("agents"), -12, 3, 2.2); block(by("modules"), 12, -3, 2.3);
  by("infra").forEach((b, i, a) => { pos[b.id] = [(i - (a.length - 1) / 2) * 3, 11]; });
  return pos;
}

export async function city(root) {
  let data = null, pos = {}, byId = {}, selected = null, hovered = null, packets = [], seed = {};
  let mode = localStorage.getItem("jarvis_city_mode") || "auto", night = (localStorage.getItem("jarvis_city_night") ?? (new Date().getHours() >= 19 || new Date().getHours() < 6 ? "1" : "0")) === "1";
  let quality = mode === "flat" ? "flat" : "iso";
  const cam = { x: 0, y: 0, z: 0.8, tx: 0, ty: 0, tz: 0.8 };
  const canvas = h("canvas", { class: "city-canvas", tabindex: 0, "aria-label": "JARVIS City – interactive map of agents, modules and services" });
  const ctx = canvas.getContext("2d");
  const panel = h("aside", { class: "city-panel", "aria-live": "polite" }), stats = h("div", { class: "row wrap" }), tip = h("div", { class: "city-tip", hidden: true });
  let W = 0, H = 0, dpr = 1, raf = 0, last = 0, camT = 0, running = false, visible = true, frames = [], loaded = false;

  // ---------------------------------------------------------------- projection
  const iso = (gx, gy) => [(gx - gy) * TW / 2, (gx + gy) * TH / 2];
  const flat = (gx, gy) => [gx * 48, gy * 48];
  const P = (gx, gy) => (quality === "flat" ? flat(gx, gy) : iso(gx, gy));
  const toScreen = (wx, wy) => [(wx - cam.x) * cam.z + W / 2, (wy - cam.y) * cam.z + H / 2];
  const toWorld = (sx, sy) => [(sx - W / 2) / cam.z + cam.x, (sy - H / 2) / cam.z + cam.y];

  function resize() {
    const r = canvas.getBoundingClientRect(); dpr = Math.min(window.devicePixelRatio || 1, window.innerWidth < 700 ? 1.5 : 2);
    W = r.width; H = r.height; canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr); dirty();
  }
  const dirty = () => { needDraw = true; kick(); };
  let needDraw = true;

  // ---------------------------------------------------------------- data
  async function load(fresh = false) {
    try { data = await get(`/api/city${fresh ? "?fresh=true" : ""}`); } catch (e) { if (!loaded) set(panel, h("div", { class: "banner err" }, `Cannot load the city: ${e.message}`)); return; }
    byId = Object.fromEntries(data.buildings.map((b) => [b.id, b]));
    pos = layout(data.buildings);
    data.buildings.forEach((b) => { seed[b.id] ||= [...b.id].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7); });
    if (!loaded) { loaded = true; fit(true); }
    const s = data.summary;
    set(stats, pill(`${s.agents_active}/${s.agents} agents working`, s.agents_active ? "ok" : ""), pill(`${s.modules} modules`, ""), s.modules_problem ? pill(`${s.modules_problem} module problem${s.modules_problem > 1 ? "s" : ""}`, "warn") : null,
      pill(`${s.running_tool_calls} tool call${s.running_tool_calls === 1 ? "" : "s"} running`, s.running_tool_calls ? "info" : ""), h("span", { class: "muted" }, `updated ${new Date(data.ts * 1000).toLocaleTimeString()}`));
    if (selected && byId[selected]) { const sig = JSON.stringify(byId[selected]); if (sig !== panelSig) drawPanel(byId[selected]); }
    else if (selected) { selected = null; drawPanel(null); }
    dirty();
  }
  let refreshTimer = 0; const soon = () => { clearTimeout(refreshTimer); refreshTimer = setTimeout(() => load(true), 450); };

  // ---------------------------------------------------------------- drawing
  const shade = (hex, f) => { const n = parseInt(hex.slice(1), 16); const c = (v) => Math.max(0, Math.min(255, Math.round(v * f))); return `rgb(${c(n >> 16)},${c((n >> 8) & 255)},${c(n & 255)})`; };
  function poly(pts, fill, stroke) { ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y))); ctx.closePath(); if (fill) { ctx.fillStyle = fill; ctx.fill(); } if (stroke) { ctx.strokeStyle = stroke; ctx.stroke(); } }

  function drawRoads(t) {
    const hq = pos.hq; if (!hq) return;
    ctx.lineCap = "round"; ctx.lineJoin = "round";
    for (const e of data.connections) {
      const a = pos[e.from], b = pos[e.to]; if (!a || !b) continue;
      const pts = [a, [b[0], a[1]], b].map(([gx, gy]) => toScreen(...P(gx, gy)));
      ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.strokeStyle = night ? "rgba(10,24,48,.95)" : "rgba(40,70,110,.8)"; ctx.lineWidth = 9 * cam.z; ctx.stroke();
      ctx.strokeStyle = e.active ? "rgba(56,214,255,.85)" : "rgba(64,120,190,.28)"; ctx.lineWidth = 1.6 * cam.z;
      ctx.setLineDash(e.active ? [10 * cam.z, 14 * cam.z] : [3 * cam.z, 10 * cam.z]); ctx.lineDashOffset = e.active && !REDUCED ? -t / 40 * cam.z : 0; ctx.stroke(); ctx.setLineDash([]);
    }
  }

  function roadPoint(e, f) {                       // position along an edge's L-shaped road, f in 0..1
    const a = pos[e.from], b = pos[e.to]; const mid = [b[0], a[1]];
    const l1 = Math.abs(mid[0] - a[0]), l2 = Math.abs(b[1] - mid[1]), tot = l1 + l2 || 1, d = f * tot;
    return d <= l1 ? [a[0] + (mid[0] - a[0]) * (l1 ? d / l1 : 0), a[1]] : [mid[0], mid[1] + (b[1] - mid[1]) * (l2 ? (d - l1) / l2 : 0)];
  }

  function drawBuilding(b, t) {
    const [gx, gy] = pos[b.id] || [0, 0]; const [sw, sd, sh] = SIZE[b.kind] || SIZE.module;
    const pal = PALETTE[b.status] || PALETTE.idle, working = ["active", "installing", "updating"].includes(b.status);
    const z = cam.z; let [cx, cy] = toScreen(...P(gx, gy));
    if (quality === "flat") return drawFlat(b, cx, cy, pal, t);
    const hh = sh * z * (b.status === "missing" ? 0.12 : 1), w = sw * TW / 2 * z, d = sd * TH / 2 * z * 1.0;
    // footprint diamond corners (centre = cx,cy at ground)
    const top = [cx, cy - d], right = [cx + w, cy], bottom = [cx, cy + d], left = [cx - w, cy];
    const up = ([x, y]) => [x, y - hh];
    if (b.id === selected || b.id === hovered) { poly([top, right, bottom, left].map(([x, y]) => [x, y + 2 * z]), null, null); ctx.save(); ctx.shadowColor = pal[3]; ctx.shadowBlur = 26 * z; poly([top, right, bottom, left], "rgba(56,214,255,.18)", pal[3]); ctx.restore(); }
    if (b.status === "missing") { ctx.save(); ctx.setLineDash([6 * z, 5 * z]); ctx.lineWidth = 1.5 * z; poly([top, right, bottom, left], "rgba(20,30,50,.6)", pal[3]); ctx.restore(); drawLabel(b, cx, cy + d + 14 * z, pal); return; }
    const dim = b.status === "disabled" ? 0.7 : night ? 1 : 1.18;
    poly([left, bottom, up(bottom), up(left)], shade(pal[1], dim), "rgba(0,0,0,.35)");
    poly([bottom, right, up(right), up(bottom)], shade(pal[2], dim), "rgba(0,0,0,.35)");
    poly([up(top), up(right), up(bottom), up(left)], shade(pal[0], dim), "rgba(255,255,255,.18)");
    // lit windows (flicker only while the building is really working)
    const sd2 = seed[b.id] || 1; const rows = Math.max(2, Math.floor(sh / 14)), cols = 3;
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const on = (((sd2 >> (r * 3 + c)) & 3) !== 0) && !["disabled", "paused"].includes(b.status); if (!on) continue;
      const flick = working && !REDUCED ? 0.55 + 0.45 * Math.sin(t / 260 + sd2 + r * 1.7 + c * 2.3) : 1;
      ctx.fillStyle = `rgba(255,${b.status === "error" ? 120 : 230},${b.status === "warning" ? 120 : 160},${(night ? 0.9 : 0.5) * flick})`;
      const fx = (c + 0.5) / cols, fy = (r + 0.5) / (rows + 0.6), wx = (x0, x1) => x0 + (x1 - x0) * fx;
      ctx.fillRect(wx(left[0], bottom[0]) - 2 * z, wx(left[1], bottom[1]) - hh * fy - 2 * z, 4 * z, 4 * z);
      ctx.fillRect(wx(bottom[0], right[0]) - 2 * z, wx(bottom[1], right[1]) - hh * fy - 2 * z, 4 * z, 4 * z);
    }
    // roof marker
    const [rx, ry] = up([cx, cy]); ctx.fillStyle = "rgba(2,9,21,.7)"; ctx.font = `${Math.max(10, 15 * z)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(ICON[b.kind] || "•", rx, ry);
    effects(b, cx, cy, rx, ry, hh, d, z, t, pal);
    drawLabel(b, cx, cy + d + 13 * z, pal);
  }

  function effects(b, cx, cy, rx, ry, hh, d, z, t, pal) {
    const s = b.status, pulse = REDUCED ? 0.7 : 0.5 + 0.5 * Math.sin(t / 300);
    if (s === "active") { ctx.save(); ctx.strokeStyle = pal[3]; ctx.globalAlpha = 0.35 + 0.5 * pulse; ctx.lineWidth = 2 * z; ctx.beginPath(); ctx.ellipse(rx, ry - 6 * z, 16 * z, 7 * z, 0, 0, Math.PI * 2); ctx.stroke(); ctx.restore(); beam(rx, ry, z, pal[3], 0.5 + 0.5 * pulse, 26); }
    else if (s === "warning") { if (REDUCED || Math.floor(t / 450) % 2 === 0) badge(rx, ry - 20 * z, z, "!", "#ffaa28"); }
    else if (s === "error") { beam(rx, ry, z, "#ff5064", 0.4 + 0.6 * pulse, 40); badge(rx, ry - 24 * z, z, "×", "#ff5064"); }
    else if (s === "paused") badge(rx, ry - 20 * z, z, "II", "#8f82ff");
    else if (s === "installing" || s === "updating") {
      const bw = 62 * z, bx = cx - bw / 2, by = cy - hh - 26 * z;
      ctx.fillStyle = "rgba(2,9,21,.85)"; ctx.fillRect(bx, by, bw, 7 * z); ctx.strokeStyle = pal[3]; ctx.strokeRect(bx, by, bw, 7 * z);
      const sweep = REDUCED ? 0.5 : (t / 900) % 1; ctx.fillStyle = pal[3]; ctx.fillRect(bx + (bw * 0.55) * sweep, by, bw * 0.45, 7 * z);   // indeterminate: the real job reports log lines, not a percentage
      ctx.save(); ctx.strokeStyle = pal[3]; ctx.setLineDash([5 * z, 5 * z]); ctx.lineDashOffset = REDUCED ? 0 : -t / 60; ctx.strokeRect(cx - 18 * z, cy - hh - 4 * z, 36 * z, hh); ctx.restore();   // scaffolding
    }
  }
  const beam = (x, y, z, color, a, len) => { const g = ctx.createLinearGradient(x, y, x, y - len * z); g.addColorStop(0, color); g.addColorStop(1, "transparent"); ctx.save(); ctx.globalAlpha = a * 0.7; ctx.strokeStyle = g; ctx.lineWidth = 3 * z; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x, y - len * z); ctx.stroke(); ctx.restore(); };
  const badge = (x, y, z, text, color) => { ctx.save(); ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, 8 * z, 0, Math.PI * 2); ctx.fill(); ctx.fillStyle = "#021018"; ctx.font = `bold ${Math.max(9, 11 * z)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(text, x, y + 0.5); ctx.restore(); };
  function drawLabel(b, x, y, pal) {
    if (cam.z < 0.55 && b.id !== selected && b.id !== hovered && b.kind !== "hq") return;
    ctx.font = `${Math.max(9, 11 * Math.min(cam.z, 1.3))}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const tw = ctx.measureText(b.name).width + 14; ctx.fillStyle = "rgba(2,9,21,.78)"; ctx.fillRect(x - tw / 2, y - 8, tw, 16);
    ctx.fillStyle = pal[3]; ctx.beginPath(); ctx.arc(x - tw / 2 + 6, y, 2.5, 0, Math.PI * 2); ctx.fill(); ctx.fillStyle = "#d7e6f7"; ctx.fillText(b.name, x + 3, y + 0.5);
  }
  function drawFlat(b, cx, cy, pal, t) {
    const s = (b.kind === "hq" ? 40 : b.kind === "agent" ? 22 : 30) * cam.z;
    ctx.fillStyle = shade(pal[0], 0.6); ctx.strokeStyle = pal[3]; ctx.lineWidth = (b.id === selected ? 3 : 1.5); ctx.beginPath(); ctx.roundRect(cx - s / 2, cy - s / 2, s, s, 6); ctx.fill(); ctx.stroke();
    ctx.fillStyle = "#021018"; ctx.font = `${Math.max(10, s * 0.55)}px sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(ICON[b.kind] || "•", cx, cy);
    if (["warning", "error"].includes(b.status)) badge(cx + s / 2, cy - s / 2, cam.z, b.status === "error" ? "×" : "!", pal[3]);
    if (["installing", "updating"].includes(b.status)) { ctx.fillStyle = pal[3]; ctx.fillRect(cx - s / 2, cy + s / 2 + 3, s * (REDUCED ? 0.5 : ((t / 900) % 1)), 4); }
    drawLabel(b, cx, cy + s / 2 + 14 * cam.z, pal);
  }
  function drawGround(t) {
    const g = ctx.createRadialGradient(W / 2, H / 2, 40, W / 2, H / 2, Math.max(W, H) * 0.75);
    if (night) { g.addColorStop(0, "#0a1b3a"); g.addColorStop(1, "#020915"); } else { g.addColorStop(0, "#2c5b94"); g.addColorStop(1, "#0f2748"); }
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    // district pads + labels
    const pads = [["JARVIS CORE", 0, 0, 3.2], ["SERVICES", 0, 0, 5.4], ["AGENTS", -12, 3, 7], ["MODULES", 12, -3, 7], ["INFRASTRUCTURE", 0, 11, 5.6]];
    for (const [name, gx, gy, r] of pads) {
      const c = [[gx - r, gy - r], [gx + r, gy - r], [gx + r, gy + r], [gx - r, gy + r]].map(([x, y]) => toScreen(...P(x, y)));
      if (name === "SERVICES") { ctx.save(); ctx.setLineDash([4, 8]); poly(c, null, "rgba(56,214,255,.13)"); ctx.restore(); }
      else poly(c, night ? "rgba(20,60,120,.14)" : "rgba(120,180,255,.10)", "rgba(56,214,255,.20)");
      if (name !== "JARVIS CORE" && cam.z > 0.35) { const [lx, ly] = toScreen(...P(gx - r * 0.95, gy - r * 0.95)); ctx.fillStyle = "rgba(120,200,255,.55)"; ctx.font = `${Math.max(9, 11 * cam.z)}px sans-serif`; ctx.textAlign = "left"; ctx.fillText(name, lx, ly - 4); }
    }
  }
  function drawPackets(t) {
    packets = packets.filter((p) => t - p.t0 < p.dur);
    for (const p of packets) {
      const e = data?.connections.find((c) => (c.from === p.from && c.to === p.to) || (c.from === p.to && c.to === p.from)); if (!e || !pos[e.from] || !pos[e.to]) continue;
      let f = (t - p.t0) / p.dur; if (p.rev !== (e.from !== p.from)) f = 1 - f; else if (e.from !== p.from) f = 1 - f;
      const [gx, gy] = roadPoint(e, Math.max(0, Math.min(1, f))); const [x, y] = toScreen(...P(gx, gy));
      ctx.save(); ctx.fillStyle = p.color; ctx.shadowColor = p.color; ctx.shadowBlur = 12 * cam.z; ctx.beginPath(); ctx.arc(x, y, 3.2 * cam.z, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    }
  }

  function frame(ts) {
    raf = 0; if (!running || !visible || document.hidden) return;
    const animating = !REDUCED && data && (data.buildings.some((b) => ["active", "installing", "updating", "warning", "error"].includes(b.status)) || packets.length);
    const camMoving = Math.abs(cam.tx - cam.x) + Math.abs(cam.ty - cam.y) + Math.abs(cam.tz - cam.z) > 0.001;
    if (camMoving) {                                // time-based easing: settles in ~0.4 s at any frame rate
      const k = 1 - Math.exp(-Math.min(64, ts - (camT || ts - 16)) / 85); cam.x += (cam.tx - cam.x) * k; cam.y += (cam.ty - cam.y) * k; cam.z += (cam.tz - cam.z) * k; needDraw = true;
      if (Math.abs(cam.tx - cam.x) + Math.abs(cam.ty - cam.y) + Math.abs(cam.tz - cam.z) < 0.001) { cam.x = cam.tx; cam.y = cam.ty; cam.z = cam.tz; }
    }
    camT = camMoving ? ts : 0;
    if (needDraw || animating) {
      const t0 = performance.now(); last = ts; needDraw = false;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
      drawGround(ts);
      if (data) {
        drawRoads(ts);
        const order = [...data.buildings].sort((a, b) => { const pa = pos[a.id] || [0, 0], pb = pos[b.id] || [0, 0]; return (pa[0] + pa[1]) - (pb[0] + pb[1]); });
        order.forEach((b) => drawBuilding(b, ts));
        drawPackets(ts);
      }
      frames.push(performance.now() - t0); if (frames.length > 90) { autoQuality(); frames = []; }
      schedule(camMoving ? 0 : 1000 / 30 - (performance.now() - t0));         // animating: ~30 fps; otherwise nothing is scheduled at all
    }                                                                              // idle: no timer, no rAF – the next dirty() restarts it
  }
  let timer = 0;
  function schedule(delay = 0) {
    if (raf || timer || !running || !visible || document.hidden) return;
    timer = setTimeout(() => { timer = 0; raf = requestAnimationFrame(frame); }, Math.max(0, delay));
  }
  const kick = () => schedule(0);
  function autoQuality() {                         // weak hardware: if drawing regularly takes > 28 ms, drop to the flat 2D view
    if (mode !== "auto" || quality === "flat") return;
    const avg = frames.reduce((a, b) => a + b, 0) / frames.length;
    if (avg > 28) { quality = "flat"; toast({ title: "City switched to the lighter 2D view", body: `Drawing took ${avg.toFixed(0)} ms per frame on this device. Change it with the View button.` }, 7000); selected ? focus(selected, 0.9, true) : fit(true); dirty(); }
  }

  // ---------------------------------------------------------------- camera + input
  function focus(id, zoom, snap = false) {
    const p = pos[id] || [0, 0]; const [wx, wy] = P(...p); cam.tx = wx; cam.ty = wy; if (zoom) cam.tz = zoom; if (snap) { cam.x = wx; cam.y = wy; cam.z = cam.tz; } dirty();
  }
  function fit(snap = false) {                     // frame the whole city: bounds of every building in world space
    const pts = (data?.buildings || []).map((b) => P(...(pos[b.id] || [0, 0])));
    if (!pts.length || !W) return;
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]); const pad = quality === "flat" ? 70 : 150;
    const bw = Math.max(...xs) - Math.min(...xs) + pad * 2, bh = Math.max(...ys) - Math.min(...ys) + pad * 2 + (quality === "flat" ? 0 : 150);
    cam.tz = Math.max(0.2, Math.min(1.1, Math.min(W / bw, H / bh))); cam.tx = (Math.max(...xs) + Math.min(...xs)) / 2; cam.ty = (Math.max(...ys) + Math.min(...ys)) / 2 - (quality === "flat" ? 0 : 60);
    if (snap) { cam.x = cam.tx; cam.y = cam.ty; cam.z = cam.tz; } dirty();
  }
  const clampZ = (z) => Math.max(0.2, Math.min(2.4, z));
  function zoomAt(f, sx = W / 2, sy = H / 2) { const [wx, wy] = toWorld(sx, sy); cam.tz = clampZ(cam.tz * f); cam.tx = wx - (sx - W / 2) / cam.tz; cam.ty = wy - (sy - H / 2) / cam.tz; dirty(); }
  const pointers = new Map(); let dragMoved = 0, pinch0 = 0;
  canvas.addEventListener("pointerdown", (e) => { canvas.setPointerCapture(e.pointerId); pointers.set(e.pointerId, [e.offsetX, e.offsetY]); dragMoved = 0; if (pointers.size === 2) { const [a, b] = [...pointers.values()]; pinch0 = Math.hypot(a[0] - b[0], a[1] - b[1]); } });
  canvas.addEventListener("pointermove", (e) => {
    const prev = pointers.get(e.pointerId);
    if (prev && pointers.size === 1) { const dx = e.offsetX - prev[0], dy = e.offsetY - prev[1]; dragMoved += Math.abs(dx) + Math.abs(dy); cam.tx -= dx / cam.z; cam.ty -= dy / cam.z; cam.x = cam.tx; cam.y = cam.ty; dirty(); }
    else if (prev && pointers.size === 2) { pointers.set(e.pointerId, [e.offsetX, e.offsetY]); const [a, b] = [...pointers.values()]; const d = Math.hypot(a[0] - b[0], a[1] - b[1]); if (pinch0) { zoomAt(d / pinch0, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2); cam.z = cam.tz; } pinch0 = d; dragMoved = 99; }
    if (pointers.has(e.pointerId)) pointers.set(e.pointerId, [e.offsetX, e.offsetY]);
    if (e.pointerType === "mouse" && !pointers.size || (e.pointerType === "mouse" && dragMoved < 4)) { const b = hit(e.offsetX, e.offsetY); if (b?.id !== hovered) { hovered = b?.id || null; canvas.style.cursor = b ? "pointer" : "grab"; showTip(b, e.offsetX, e.offsetY); dirty(); } else if (b) showTip(b, e.offsetX, e.offsetY); }
  });
  const endPtr = (e) => { const was = pointers.size; pointers.delete(e.pointerId); if (pointers.size < 2) pinch0 = 0; if (was === 1 && dragMoved < 6) { const b = hit(e.offsetX, e.offsetY); select(b ? b.id : null); } };
  canvas.addEventListener("pointerup", endPtr); canvas.addEventListener("pointercancel", (e) => { pointers.delete(e.pointerId); pinch0 = 0; });
  // self-healing pointer state: a gesture that ends abnormally (OS gesture, lost capture) must never leave a ghost finger behind
  canvas.addEventListener("lostpointercapture", (e) => { pointers.delete(e.pointerId); if (pointers.size < 2) pinch0 = 0; });
  canvas.addEventListener("touchend", (e) => { if (!e.touches.length) { pointers.clear(); pinch0 = 0; } }, { passive: true });
  canvas.addEventListener("touchcancel", () => { pointers.clear(); pinch0 = 0; }, { passive: true });
  canvas.addEventListener("pointerleave", () => { hovered = null; tip.hidden = true; dirty(); });
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoomAt(Math.exp(-e.deltaY * 0.0015), e.offsetX, e.offsetY); }, { passive: false });
  canvas.addEventListener("keydown", (e) => { const s = 60 / cam.z; if (e.key === "+" || e.key === "=") zoomAt(1.2); else if (e.key === "-") zoomAt(1 / 1.2); else if (e.key === "ArrowLeft") cam.tx -= s; else if (e.key === "ArrowRight") cam.tx += s; else if (e.key === "ArrowUp") cam.ty -= s; else if (e.key === "ArrowDown") cam.ty += s; else if (e.key === "Escape") select(null); else return; e.preventDefault(); dirty(); });

  function hit(sx, sy) {                           // front-most building whose footprint+body contains the point
    if (!data) return null; let best = null, bd = -1e9;
    for (const b of data.buildings) {
      const [gx, gy] = pos[b.id] || [0, 0]; const [sw, sd, sh] = SIZE[b.kind] || SIZE.module; const [cx, cy] = toScreen(...P(gx, gy)); let inside;
      if (quality === "flat") { const s = (b.kind === "hq" ? 40 : b.kind === "agent" ? 22 : 30) * cam.z; inside = Math.abs(sx - cx) < s / 2 + 4 && Math.abs(sy - cy) < s / 2 + 4; }
      else { const w = sw * TW / 2 * cam.z, d = sd * TH / 2 * cam.z, hh = sh * cam.z * (b.status === "missing" ? 0.12 : 1); inside = Math.abs(sx - cx) < w && sy > cy - d - hh && sy < cy + d && (Math.abs(sx - cx) / w + Math.abs(sy - cy) / d <= 1.05 || sy < cy); }
      if (inside && gx + gy > bd) { best = b; bd = gx + gy; }
    }
    return best;
  }
  function showTip(b, x, y) { if (!b) { tip.hidden = true; return; } tip.hidden = false; tip.style.left = `${x + 14}px`; tip.style.top = `${y + 14}px`; tip.textContent = `${b.name} – ${STATUS_TEXT[b.status] || b.status}${b.task ? ` · ${b.task}` : ""}`; }

  function select(id) { if (id !== selected) extraHost.replaceChildren(); selected = id; if (id) focus(id, Math.max(cam.tz, 0.9)); drawPanel(id ? byId[id] : null); dirty(); }

  // ---------------------------------------------------------------- detail panel (real controls only)
  const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  const kvRow = (k, v) => (v === null || v === undefined || v === "" ? null : h("div", { class: "row", style: { justifyContent: "space-between", gap: "10px" } }, h("span", { class: "muted" }, k), h("b", { class: "mono", style: { textAlign: "right", overflowWrap: "anywhere" } }, String(v))));
  const act = async (fn, ok) => { try { const r = await fn(); if (r?.pending_approval) toast({ title: "Approval requested", body: `Request #${r.approval_id} – approve it in Approvals.`, level: "warning" }, 8000); else if (r?.ok === false) toast({ title: "Failed", body: r.error || "see details", level: "error" }, 9000); else if (ok) toast({ title: ok }); await load(true); return r; } catch (e) { toast({ title: "Failed", body: e.message, level: "error" }, 9000); return null; } };

  const extraHost = h("div", { id: "city-extra" });   // diagnostics / logs live here and survive background refreshes
  let panelSig = "";
  function drawPanel(b) {
    panelSig = b ? JSON.stringify(b) : "";
    if (!b) extraHost.replaceChildren();
    if (!b) return set(panel, h("div", { class: "col" }, h("h3", { style: { margin: 0 } }, "JARVIS City"), h("div", { class: "muted" }, "Click any building. Agents, modules and services are real; their lights, progress and road traffic follow the live state of JARVIS."),
      legend()));
    const d = b.detail || {}, edges = data.connections.filter((e) => e.from === b.id || e.to === b.id);
    set(panel, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("h3", { style: { margin: 0 } }, b.name), pill(STATUS_TEXT[b.status] || b.status, { active: "ok", idle: "", warning: "warn", error: "err", installing: "info", updating: "info" }[b.status] || ""), h("button", { class: "btn sm icon", onclick: () => select(null), "aria-label": "Close details", style: { marginLeft: "auto" } }, "✕")),
      h("div", { class: "muted" }, b.purpose),
      b.task ? h("div", { class: "banner" }, h("b", {}, "Current task: "), b.task) : h("div", { class: "muted" }, b.kind === "agent" ? "No task running right now." : ""),
      detailRows(b, d),
      controls(b),
      b.tools?.length ? h("details", {}, h("summary", { class: "muted" }, `${b.tools.length} tool${b.tools.length > 1 ? "s" : ""}`), h("div", { class: "row wrap" }, b.tools.map((t) => pill(t)))) : null,
      edges.length ? h("div", { class: "col" }, h("b", {}, "Connections"), edges.map((e) => { const other = e.from === b.id ? e.to : e.from; return h("div", { class: "row", style: { gap: "8px" } }, h("span", { class: `dot ${e.active ? "ok" : ""}` }), h("a", { href: "#", onclick: (ev) => { ev.preventDefault(); select(other); } }, byId[other]?.name || other), h("span", { class: "muted" }, `${e.label || "link"} · ${e.active ? "active now" : "idle"}`)); })) : null,
      extraHost));
  }
  function detailRows(b, d) {
    if (b.kind === "agent") return h("div", { class: "col" }, kvRow("Calls (24 h)", d.runs_24h), kvRow("Succeeded", d.ok_24h), kvRow("Failed", d.failed_24h), kvRow("Average call time", d.avg_ms != null ? `${d.avg_ms} ms` : null),
      kvRow("Last activity", d.last_activity ? ago(d.last_activity) : "none in 24 h"), kvRow("Last tool", d.last_tool), kvRow("Running now", (d.running_now || []).join(", ")), h("div", { class: "muted", style: { fontSize: "11px" } }, d.cpu_note),
      d.last_error ? h("div", { class: "banner err" }, h("b", {}, "Last failure: "), `${d.last_error.action} – ${d.last_error.message}`) : null);
    if (b.kind === "module") {
      const r = d.resources;
      return h("div", { class: "col" }, kvRow("Version", d.version), kvRow("Installed", d.installed == null ? null : d.installed ? "yes" : "no"), kvRow("Configured", d.configured == null ? null : d.configured ? "yes" : "no"), kvRow("Service running", d.running == null ? null : d.running ? "yes" : "no"),
        kvRow("Detail", d.status_detail), r ? kvRow("CPU / memory", `${r.cpu_percent}% / ${r.rss_mb} MB`) : null, d.job ? h("div", { class: `banner ${d.job.status === "error" ? "err" : ""}` }, h("b", {}, `${d.job.action}: ${d.job.status}`), d.job.last_line ? h("div", { class: "mono", style: { fontSize: "11px" } }, d.job.last_line) : null, d.job.error ? h("div", {}, d.job.error) : null) : null);
    }
    return h("div", { class: "col" }, Object.entries(d).filter(([k]) => !["error"].includes(k)).map(([k, v]) => kvRow(k.replaceAll("_", " "), typeof v === "object" ? JSON.stringify(v) : v)), d.error ? h("div", { class: "banner err" }, d.error) : null);
  }
  function controls(b) {
    const rows = [], open = (page) => h("a", { class: "btn sm", href: `#/${page}` }, "Open page");
    if (b.kind === "agent") {
      if (isDesktop) rows.push(b.paused ? btn("▶ Resume agent", () => act(() => post(`/api/city/agents/${b.agent}/resume`), "Agent resumed"), "ok sm") : btn("❚❚ Pause agent", () => act(() => post(`/api/city/agents/${b.agent}/pause`), "Agent paused – its tools are withdrawn"), "sm"));
      rows.push(btn("Diagnostics", () => agentDiag(b), "sm"), btn("Logs", () => agentLogs(b), "sm"));
    } else if (b.kind === "module") {
      const id = b.module, d = b.detail || {};
      if (isDesktop && !String(d.kind).includes("desktop")) rows.push(btn(b.enabled ? "Disable" : "Enable", () => act(() => post(`/api/modules/${id}/enable`, { enabled: !b.enabled }), b.enabled ? "Module disabled" : "Module enabled"), "sm"));
      if (isDesktop && b.status === "missing") rows.push(btn("Install…", async () => { if (await modal(`Install ${b.name}?`, h("div", {}, "Installing needs your approval on the desktop (Approvals). Progress then appears on this building."), [{ label: "Request install" }])) act(() => post(`/api/modules/${id}/install`), "Install requested"); }, "primary sm"));
      if (isDesktop && !["missing", "disabled", "installing", "updating"].includes(b.status) && !String(d.kind).includes("desktop")) rows.push(btn("Update", () => act(() => post(`/api/modules/${id}/update`), "Update requested"), "sm"));
      rows.push(btn("Health check", async () => { await act(() => post(`/api/modules/${id}/check`), "Checked"); }, "sm"), btn("Logs", () => moduleLogs(b), "sm"), open(b.page));
      if (b.status === "error" || d.job?.status === "error") rows.push(btn("Inspect error", () => moduleLogs(b), "danger sm"));
    } else rows.push(open(b.page));
    return h("div", { class: "row wrap" }, rows);
  }
  const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
  const extra = () => extraHost;
  async function agentDiag(b) {
    const a = await get(`/api/city/agents/${b.agent}/activity`).catch((e) => ({ error: e.message })); if (!extra()) return;
    const bad = (a.operations || []).filter((o) => o.status === "error" || o.status === "refused");
    set(extra(), card("Diagnostics", a.error ? h("div", { class: "banner err" }, a.error) : bad.length ? h("div", { class: "col" }, bad.slice(0, 6).map((o) => h("div", { class: "col", style: { borderTop: "1px solid var(--line)", paddingTop: "6px" } },
      h("b", { class: "mono" }, o.action), h("span", { class: "muted" }, `${o.status} · ${ago(o.created_at)}`), h("pre", { class: "out" }, o.result || "(no message)"),
      o.explanation?.likely_cause ? h("div", {}, h("b", {}, "Likely cause: "), o.explanation.likely_cause) : null, o.explanation?.suggestion ? h("div", {}, h("b", {}, "Fix: "), o.explanation.suggestion) : null,
      o.explanation?.retry_safe != null ? pill(o.explanation.retry_safe ? "retry is safe" : "check before retrying", o.explanation.retry_safe ? "ok" : "warn") : null))) : empty("No failures recorded for this agent.")));
  }
  async function agentLogs(b) {
    const a = await get(`/api/city/agents/${b.agent}/activity`).catch(() => null); if (!a || !extra()) return;
    set(extra(), card("Recent tool calls", a.runs.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, a.runs.slice(0, 25).map((r) => h("tr", {}, h("td", { class: "mono" }, r.tool), h("td", {}, pill(r.status, r.status === "ok" ? "ok" : "err")), h("td", { class: "muted" }, `${r.duration_ms} ms`), h("td", { class: "muted" }, ago(r.created_at)))))) : empty("No calls yet.")));
  }
  async function moduleLogs(b) {
    const job = b.detail?.job; let lines = [];
    if (job) { const j = await get(`/api/modules/jobs/${job.id}`).catch(() => null); lines = j?.log || []; }
    if (!extra()) return;
    set(extra(), card(job ? `Last ${job.action} (${job.status})` : "Status", h("div", { class: "col" }, job?.error ? h("div", { class: "banner err" }, job.error) : null,
      h("pre", { class: "out", style: { maxHeight: "260px", overflow: "auto" } }, lines.length ? lines.join("\n") : (b.detail?.status_detail || "No install/update has run in this session.")))));
  }
  const legend = () => h("div", { class: "city-legend" }, ["active", "idle", "warning", "error", "paused", "installing", "disabled", "missing"].map((s) => h("span", { class: "row", style: { gap: "6px" } }, h("i", { style: { background: PALETTE[s][3] } }), STATUS_TEXT[s])));

  // ---------------------------------------------------------------- real events -> road traffic
  const spawn = (from, to, color, dur = 1100) => { if (!data || packets.length > 40) return; packets.push({ from, to, color, t0: performance.now(), dur, rev: false }); dirty(); };
  const offs = [
    bus.on("agent.start", (e) => { spawn(`agent:${e.agent}`, "hq", "#38d6ff"); soon(); }),
    bus.on("agent.run", (e) => { spawn("hq", `agent:${e.agent}`, e.status === "ok" ? "#2fe39b" : "#ff5064"); soon(); }),
    bus.on("agent.paused", soon),
    bus.on("module.job", (j) => { if (j.module) spawn(`module:${j.module}`, "hq", "#8f6bff", 900); if (j.status) soon(); }),
    bus.on("module.status", soon),
    bus.on("download.progress", () => { if (Math.random() < 0.25) spawn("downloads", "network", "#38d6ff"); }),
    bus.on("approval.decided", soon),
  ];

  // ---------------------------------------------------------------- toolbar + mount
  const viewBtn = btn(mode === "flat" ? "View: 2D" : mode === "iso" ? "View: Isometric" : "View: Auto", () => {
    mode = mode === "auto" ? "iso" : mode === "iso" ? "flat" : "auto"; localStorage.setItem("jarvis_city_mode", mode); quality = mode === "flat" ? "flat" : "iso"; frames = [];
    viewBtn.textContent = mode === "flat" ? "View: 2D" : mode === "iso" ? "View: Isometric" : "View: Auto"; selected ? focus(selected, mode === "flat" ? 0.9 : 0.8, true) : fit(true); dirty(); }, "sm");
  const nightBtn = btn(night ? "☾ Night" : "☀ Day", () => { night = !night; localStorage.setItem("jarvis_city_night", night ? "1" : "0"); nightBtn.textContent = night ? "☾ Night" : "☀ Day"; dirty(); }, "sm");
  const bar = h("div", { class: "city-bar" }, btn("＋", () => zoomAt(1.25), "sm icon"), btn("－", () => zoomAt(0.8), "sm icon"), btn("◎ HQ", () => { select(null); focus("hq", quality === "flat" ? 0.9 : 0.62); }, "sm"), btn("Overview", () => { select(null); fit(); }, "sm"), nightBtn, viewBtn, btn("Refresh", () => load(true), "sm"));
  canvas.cityApi = { screenPos: (id) => { const p = pos[id]; if (!p) return null; const [x, y] = toScreen(...P(...p)); const r = canvas.getBoundingClientRect(); return { x: r.left + x, y: r.top + y - (quality === "flat" ? 0 : (SIZE[byId[id]?.kind]?.[2] || 40) * cam.z * 0.45) }; }, quality: () => quality, selected: () => selected, camera: () => ({ ...cam }), ids: () => Object.keys(byId) };   // read-only handle used by the browser tests
  root.classList.add("city-view");
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "JARVIS City"), h("div", { class: "sub" }, "Your real agents, modules and services as a living city. Lights, progress and traffic follow live system state."))),
    stats, h("div", { class: "city-wrap" }, h("div", { class: "city-stage" }, canvas, tip, bar), panel));
  drawPanel(null);
  const ro = new ResizeObserver(resize); ro.observe(canvas);
  const start = () => { running = true; visible = true; resize(); dirty(); schedule(); };
  const stop = () => { running = false; visible = false; cancelAnimationFrame(raf); clearTimeout(timer); raf = 0; timer = 0; };
  const onVis = () => (document.hidden ? stop() : (start(), load()));
  document.addEventListener("visibilitychange", onVis);
  await load(true); start();
  const poll = setInterval(() => { if (running) load(); }, 4000);
  return lifecycle(() => { stop(); clearInterval(poll); clearTimeout(refreshTimer); ro.disconnect(); offs.forEach((o) => o()); document.removeEventListener("visibilitychange", onVis); },
    { onShow: () => { start(); load(true); }, onHide: stop });
}
