// Trading City – interactive 3D city (Three.js) inside the Trading Centre. Buildings are the nine market/finance services; their screens, the
// risk beacon, the platform tint, the traffic speed and the market-activity bursts are driven by the REAL snapshot from /api/trading/city.
// Purely decorative: the skyline, ambient particles and star field (they are not data and are labelled so in the legend).
// Without WebGL, or in low-power mode, the same dashboards are reached through a building list.
import { get } from "./api.js";
import { h, pill, toast } from "./ui.js";
import { BUILDINGS, dataSourcesPanel, openDashboard } from "./tradingcity_ui.js";
import { voice } from "./voice.js";

const REDUCED = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const ORDER = ["stocks", "crypto", "forex", "commodities", "portfolio", "analysis", "ai", "news", "risk"];
const DISTRICTS = { markets: ["stocks", "crypto", "forex", "commodities"], finance: ["portfolio", "risk"], intelligence: ["analysis", "ai", "news"] };
const COLORS = { stocks: 0x27d7ff, crypto: 0xffb02e, forex: 0x3d8bff, commodities: 0xffd24d, portfolio: 0xa066ff, analysis: 0x58f0c8, ai: 0xff4fd8, news: 0xff7ad9, risk: 0x7dffb0 };
const R = 30;
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const webglOK = () => { try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; } };

export async function tradingCity(root, hooks = {}) {
  let userChoseQuality = false, snap = null, selected = null, stopDash = null, hovered = null, lowPower = localStorage.getItem("jarvis_tc_low") === "1", dataListeners = new Set();
  const mobile = window.matchMedia("(max-width: 820px)").matches;
  if (mobile && localStorage.getItem("jarvis_tc_low") === null) lowPower = true;
  const gl = webglOK() && localStorage.getItem("jarvis_tc_list") !== "1";

  // ---------------------------------------------------------------- shared context for dashboards
  const ctx = {
    snap: () => snap, onData: (fn) => { dataListeners.add(fn); return () => dataListeners.delete(fn); }, refresh: (fresh) => loadData(fresh),
    exit: () => closeBuilding(), openTab: (t) => hooks.openTab?.(t), openBuilding: (id, sym) => { ctx.focusSymbol = sym; openBuilding(id); }, avatarSay: (t) => say(t), focusSymbol: null,
  };
  const stage = h("div", { class: "tc-stage" }), panel = h("aside", { class: "tc-panel", hidden: true, "aria-live": "polite" }), hud = h("div", { class: "tc-hud" }), bubble = h("div", { class: "tc-bubble", hidden: true });
  const tip = h("div", { class: "city-tip", hidden: true }), mini = h("canvas", { class: "tc-mini", width: 150, height: 150, "aria-label": "Minimap" }), status = h("div", { class: "row wrap" });
  const list = h("div", { class: "tc-list" });
  const lowBtn = btn("", () => { lowPower = !lowPower; userChoseQuality = !lowPower; localStorage.setItem("jarvis_tc_low", lowPower ? "1" : "0"); syncLow(); applyQuality(); }, "sm");
  function syncLow() { lowBtn.textContent = lowPower ? "Low power: on" : "Low power: off"; }
  syncLow();
  const bar = h("div", { class: "tc-bar" },
    ...Object.entries({ overview: "Overview", markets: "Markets", finance: "Finance", intelligence: "Intelligence" }).map(([k, l]) => btn(l, () => (k === "overview" ? (closeBuilding(), flyHome()) : flyDistrict(k)), "sm")),
    btn("⛶ Full screen", () => (document.fullscreenElement ? document.exitFullscreen() : stage.requestFullscreen?.().catch(() => toast({ title: "Full screen was refused by the browser", level: "warning" }))), "sm"),
    lowBtn,
    btn(gl ? "List view" : "3D view", () => { localStorage.setItem("jarvis_tc_list", gl ? "1" : "0"); hooks.reload?.(); }, "sm"));
  const legend = h("div", { class: "tc-legend muted" }, "Screens, risk beacon, platform tint, traffic speed and the green/red activity bursts follow live market data. Skyline, ambient particles and stars are decoration.");

  async function loadData(fresh = false) {
    try { snap = await get(`/api/trading/city${fresh ? "?fresh=true" : ""}`); } catch (e) { set(status, pill(`market data unavailable: ${e.message.slice(0, 60)}`, "err")); return; }
    drawStatus(); dataListeners.forEach((f) => { try { f(); } catch { /* a dashboard being closed */ } });
    scene3d?.onData(snap); drawList();
  }
  function drawStatus() {
    const s = snap, se = s.sentiment, n = s.unavailable.length;
    set(status, pill(`Portfolio ${s.portfolio.equity.toLocaleString(undefined, { maximumFractionDigits: 0 })} (${s.portfolio.return_pct >= 0 ? "+" : ""}${s.portfolio.return_pct.toFixed(2)}%)`, s.portfolio.return_pct >= 0 ? "ok" : "err"), pill("paper money", "info"),
      pill(`mood: ${se.label}${se.score != null ? ` (${se.score})` : ""}`, se.label === "bullish" ? "ok" : se.label === "bearish" ? "err" : ""), se.fear_greed?.value != null ? pill(`crypto fear & greed ${se.fear_greed.value}`, "") : null,
      h("button", { class: `btn sm ${n ? "" : "ok"}`, onclick: () => openSources(), title: "Which data is live, delayed or unavailable" }, n ? `⚠ ${n} data note${n > 1 ? "s" : ""}` : "✔ all data live"),
      h("span", { class: "muted", style: { fontSize: "11px" } }, `updated ${new Date(s.ts * 1000).toLocaleTimeString()}`));
  }
  function drawList() {
    if (!snap) return;
    set(list, ORDER.map((id) => { const b = BUILDINGS[id]; return h("button", { class: `tc-card ${selected === id ? "on" : ""}`, onclick: () => openBuilding(id) }, h("span", { class: "ico" }, b.icon), h("b", {}, b.name), h("small", { class: "muted" }, cardLine(id))); }));
  }
  function cardLine(id) {
    if (!snap) return BUILDINGS[id].blurb;
    if (snap.classes[id]) { const ok = snap.classes[id].filter((q) => q.price != null); if (!ok.length) return "no live data right now"; const q = ok[0]; return `${q.name} ${q.price >= 100 ? q.price.toFixed(0) : q.price.toFixed(3)} ${q.change_pct == null ? "" : (q.change_pct >= 0 ? "+" : "") + q.change_pct.toFixed(1) + "%"}`; }
    if (id === "portfolio") return `${snap.portfolio.equity.toLocaleString(undefined, { maximumFractionDigits: 0 })} · P&L ${snap.portfolio.pnl.toFixed(0)}`;
    if (id === "risk") return `risk ${snap.risk.level}`;
    if (id === "news") return snap.news[0]?.title.slice(0, 40) || "no headlines";
    return BUILDINGS[id].blurb;
  }

  // ---------------------------------------------------------------- panel / selection
  function openBuilding(id) {
    selected = id; stopDash?.(); panel.hidden = false; root.classList.add("tc-open");
    if (!snap) loadData();
    if (id === "sources") return;
    stopDash = openDashboard(id, panel, ctx); scene3d?.fly(id); drawList(); scene3d?.mark(id);
  }
  function openSources() { selected = null; stopDash?.(); stopDash = null; panel.hidden = false; root.classList.add("tc-open"); dataSourcesPanel(panel, ctx); }
  function closeBuilding() { selected = null; stopDash?.(); stopDash = null; panel.hidden = true; root.classList.remove("tc-open"); scene3d?.mark(null); drawList(); scene3d?.resize(); }
  const flyHome = () => scene3d?.home();
  const flyDistrict = (k) => scene3d?.district(DISTRICTS[k]);
  function say(text) { if (!text) return; bubble.textContent = text.slice(0, 220); bubble.hidden = false; clearTimeout(say.t); say.t = setTimeout(() => { bubble.hidden = true; }, 12000); scene3d?.avatarTalk(); }

  // ---------------------------------------------------------------- 3D scene
  let scene3d = null;
  if (gl) {
    try { scene3d = await buildScene(); } catch (e) { console.error("Trading City 3D failed", e); toast({ title: "3D view could not start", body: `${e.message}. Showing the building list instead.`, level: "warning" }, 9000); }
  }

  async function buildScene() {
    const THREE = await import("/static/vendor/three/three.module.min.js");
    const { OrbitControls } = await import("/static/vendor/three/OrbitControls.js");
    const canvas = h("canvas", { class: "tc-canvas", tabindex: 0, "aria-label": "Interactive 3D trading city" });
    stage.prepend(canvas);
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: !lowPower, alpha: false, powerPreference: "high-performance" });
    renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.15;
    const scene = new THREE.Scene(); scene.fog = new THREE.FogExp2(0x0a0420, 0.0075);
    const camera = new THREE.PerspectiveCamera(48, 1, 0.5, 600);
    const controls = new OrbitControls(camera, canvas);
    controls.enableDamping = true; controls.dampingFactor = 0.08; controls.maxPolarAngle = 1.42; controls.minDistance = 10; controls.maxDistance = 170; controls.screenSpacePanning = false; controls.autoRotateSpeed = 0.35;
    const disposables = [], pickables = [], bmap = {}, screens = {}, anim = [];
    const track = (o) => { disposables.push(o); return o; };

    // sky + ground
    const sky = document.createElement("canvas"); sky.width = 4; sky.height = 256; { const c = sky.getContext("2d"), g = c.createLinearGradient(0, 0, 0, 256); g.addColorStop(0, "#07021a"); g.addColorStop(0.55, "#2a0f55"); g.addColorStop(0.85, "#4a1d86"); g.addColorStop(1, "#102a6e"); c.fillStyle = g; c.fillRect(0, 0, 4, 256); }
    const skyTex = track(new THREE.CanvasTexture(sky)); skyTex.colorSpace = THREE.SRGBColorSpace; scene.background = skyTex;
    const gridC = document.createElement("canvas"); gridC.width = gridC.height = 256; { const c = gridC.getContext("2d"); c.fillStyle = "#070418"; c.fillRect(0, 0, 256, 256); c.strokeStyle = "rgba(120,90,255,.55)"; c.lineWidth = 2; c.strokeRect(0, 0, 256, 256); c.strokeStyle = "rgba(60,180,255,.22)"; c.lineWidth = 1; for (let i = 64; i < 256; i += 64) { c.beginPath(); c.moveTo(i, 0); c.lineTo(i, 256); c.moveTo(0, i); c.lineTo(256, i); c.stroke(); } }
    const gridTex = track(new THREE.CanvasTexture(gridC)); gridTex.wrapS = gridTex.wrapT = THREE.RepeatWrapping; gridTex.repeat.set(40, 40); gridTex.colorSpace = THREE.SRGBColorSpace; gridTex.anisotropy = 4;
    const ground = new THREE.Mesh(track(new THREE.PlaneGeometry(600, 600)), track(new THREE.MeshStandardMaterial({ map: gridTex, emissiveMap: gridTex, emissive: 0xffffff, emissiveIntensity: 0.55, roughness: 0.9, metalness: 0.1 })));
    ground.rotation.x = -Math.PI / 2; ground.position.y = -0.02; scene.add(ground);
    scene.add(new THREE.AmbientLight(0x6a5cff, 0.55), new THREE.HemisphereLight(0x8a6bff, 0x0c1c55, 0.7));
    const pl = [[0x27d7ff, 0, 14, 0, 900], [0xff4fd8, -34, 16, 20, 700], [0x8a5cff, 30, 16, -26, 700]].map(([c, x, y, z, i]) => { const l = new THREE.PointLight(c, i, 90, 1.6); l.position.set(x, y, z); scene.add(l); return l; });

    // materials / helpers
    const mats = new Map();
    const neon = (color, k = 1) => { const key = `${color}:${k}`; if (!mats.has(key)) mats.set(key, track(new THREE.MeshStandardMaterial({ color: 0x0a0a22, emissive: color, emissiveIntensity: k, metalness: 0.5, roughness: 0.4 }))); return mats.get(key); };
    const lineMat = (color, o = 0.9) => track(new THREE.LineBasicMaterial({ color, transparent: true, opacity: o }));
    const winTex = (color, rep = 1) => { const c = document.createElement("canvas"); c.width = 64; c.height = 128; const x = c.getContext("2d"); x.fillStyle = "#05051a"; x.fillRect(0, 0, 64, 128); const col = "#" + color.toString(16).padStart(6, "0");
      for (let yy = 4; yy < 124; yy += 8) for (let xx = 4; xx < 60; xx += 8) if (Math.random() < 0.55) { x.fillStyle = Math.random() < 0.15 ? "#ffffff" : col; x.globalAlpha = 0.35 + Math.random() * 0.6; x.fillRect(xx, yy, 4, 5); } x.globalAlpha = 1;
      const t = track(new THREE.CanvasTexture(c)); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(1, rep); t.colorSpace = THREE.SRGBColorSpace; return t; };
    const body = (geo, color, rep = 2) => new THREE.Mesh(track(geo), track(new THREE.MeshStandardMaterial({ color: 0x0b0b26, emissive: 0xffffff, emissiveMap: winTex(color, rep), emissiveIntensity: 0.9, metalness: 0.7, roughness: 0.3 })));
    const edges = (mesh, color) => { const e = new THREE.LineSegments(track(new THREE.EdgesGeometry(mesh.geometry)), lineMat(color, 0.85)); mesh.add(e); return e; };
    const screenMesh = (id, w, hgt) => { const cv = document.createElement("canvas"); cv.width = 320; cv.height = Math.round(320 * hgt / w); const tex = track(new THREE.CanvasTexture(cv)); tex.colorSpace = THREE.SRGBColorSpace;
      const m = new THREE.Mesh(track(new THREE.PlaneGeometry(w, hgt)), track(new THREE.MeshBasicMaterial({ map: tex, toneMapped: false, transparent: true }))); screens[id] = { cv, tex, w, hgt, mesh: m, scroll: 0 }; return m; };
    const add = (id, obj, x, z, ry) => { obj.position.set(x, 0, z); obj.rotation.y = ry; obj.userData.bid = id; scene.add(obj); bmap[id] = obj; obj.traverse((o) => { if (o.isMesh) { o.userData.bid = id; pickables.push(o); } }); };
    const ring = (r, tube, color, k = 1.2) => new THREE.Mesh(track(new THREE.TorusGeometry(r, tube, 8, 48)), neon(color, k));

    // central circular trading platform
    const plat = new THREE.Group();
    const disc = new THREE.Mesh(track(new THREE.CylinderGeometry(13, 14, 1.2, 64)), track(new THREE.MeshStandardMaterial({ color: 0x0c0a2c, emissive: 0x3a1b8a, emissiveIntensity: 0.5, metalness: 0.8, roughness: 0.25 }))); disc.position.y = 0.6; plat.add(disc);
    const rim = ring(13.4, 0.22, 0x27d7ff, 1.6); rim.rotation.x = Math.PI / 2; rim.position.y = 1.25; plat.add(rim);
    const rimIn = ring(8.5, 0.12, 0xa066ff, 1.3); rimIn.rotation.x = Math.PI / 2; rimIn.position.y = 1.25; plat.add(rimIn);
    const holo = ring(5.2, 0.1, 0x58f0c8, 1.4); holo.position.y = 9; holo.rotation.x = Math.PI / 2; plat.add(holo);
    const holo2 = ring(3.4, 0.08, 0xff4fd8, 1.4); holo2.position.y = 9; plat.add(holo2); anim.push((t) => { holo.rotation.z = t * 0.6; holo2.rotation.x = t * 0.8; });
    scene.add(plat);

    // buildings
    const wire = (geo, color, k = 0.7) => new THREE.Mesh(track(geo), track(new THREE.MeshBasicMaterial({ color, wireframe: true, transparent: true, opacity: k })));
    function makeStocks(c) { const g = new THREE.Group(); [[8, 12, 8], [6.4, 10, 6.4], [4.6, 9, 4.6]].reduce((y, [w, hh, d], i) => { const m = body(new THREE.BoxGeometry(w, hh, d), c, 3 - i); m.position.y = y + hh / 2; edges(m, c); g.add(m); return y + hh; }, 0); const sp = new THREE.Mesh(track(new THREE.CylinderGeometry(0.12, 0.5, 8, 8)), neon(c, 1.6)); sp.position.y = 39; g.add(sp);
      const sc = screenMesh("stocks", 6.2, 3.1); sc.position.set(0, 9, 4.05); g.add(sc); g.userData.top = 43; return g; }
    function makeCrypto(c) { const g = new THREE.Group(); const m = body(new THREE.CylinderGeometry(4.2, 4.8, 26, 6), c, 4); m.position.y = 13; edges(m, c); g.add(m); for (let i = 0; i < 4; i++) { const r = ring(5.2, 0.18, c, 1.4); r.rotation.x = Math.PI / 2; r.position.y = 5 + i * 6; g.add(r); }
      const coin = new THREE.Mesh(track(new THREE.CylinderGeometry(2.2, 2.2, 0.5, 32)), neon(0xffd24d, 1.8)); coin.rotation.x = Math.PI / 2; coin.position.y = 31; g.add(coin); anim.push((t) => { coin.rotation.z = t * 1.4; });
      const sc = screenMesh("crypto", 5.4, 2.7); sc.position.set(0, 10, 4.4); g.add(sc); g.userData.top = 34; return g; }
    function makeForex(c) { const g = new THREE.Group(); const m = body(new THREE.CylinderGeometry(6, 6.4, 16, 28), c, 3); m.position.y = 8; edges(m, c); g.add(m); [4, 9, 14].forEach((y) => { const r = ring(6.6, 0.16, c, 1.3); r.rotation.x = Math.PI / 2; r.position.y = y; g.add(r); });
      const globe = wire(new THREE.SphereGeometry(3.2, 16, 12), c, 0.8); globe.position.y = 21; g.add(globe); anim.push((t) => { globe.rotation.y = t * 0.7; });
      const sc = screenMesh("forex", 6, 3); sc.position.set(0, 8, 6.55); g.add(sc); g.userData.top = 26; return g; }
    function makeCommodities(c) { const g = new THREE.Group(); [[11, 3], [8.5, 3], [6, 3], [3.6, 3]].reduce((y, [w, hh]) => { const m = body(new THREE.BoxGeometry(w, hh, w), 0xffb02e, 1); m.position.y = y + hh / 2; edges(m, c); g.add(m); return y + hh; }, 0);
      const tip = new THREE.Mesh(track(new THREE.ConeGeometry(2, 4, 4)), neon(0xffd24d, 2)); tip.position.y = 14; g.add(tip); [-8, 8].forEach((x) => { const tk = new THREE.Mesh(track(new THREE.CylinderGeometry(1.8, 1.8, 6, 16)), neon(0xff8a2e, 0.9)); tk.position.set(x, 3, 4); g.add(tk); });
      const sc = screenMesh("commodities", 6, 3); sc.position.set(0, 4.5, 5.6); g.add(sc); g.userData.top = 17; return g; }
    function makePortfolio(c) { const g = new THREE.Group(); const m = body(new THREE.BoxGeometry(9, 28, 9), c, 4); m.position.y = 14; edges(m, c); g.add(m); const crown = ring(6.5, 0.28, c, 1.8); crown.rotation.x = Math.PI / 2; crown.position.y = 29; g.add(crown);
      const donut = new THREE.Mesh(track(new THREE.TorusGeometry(3, 0.7, 10, 32)), neon(0xff4fd8, 1.5)); donut.position.y = 36; g.add(donut); anim.push((t) => { donut.rotation.y = t; donut.rotation.x = Math.sin(t) * 0.4; });
      const sc = screenMesh("portfolio", 6.4, 3.2); sc.position.set(0, 12, 4.6); g.add(sc); g.userData.top = 40; return g; }
    function makeAnalysis(c) { const g = new THREE.Group(); const base = body(new THREE.BoxGeometry(11, 5, 9), c, 1); base.position.y = 2.5; edges(base, c); g.add(base);
      const dome = new THREE.Mesh(track(new THREE.SphereGeometry(4.2, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2)), track(new THREE.MeshStandardMaterial({ color: 0x0c1a3a, emissive: c, emissiveIntensity: 0.55, metalness: 0.9, roughness: 0.2 }))); dome.position.y = 5; g.add(dome);
      [[-4.6, 0], [4.6, 0]].forEach(([x], i) => { const dish = new THREE.Mesh(track(new THREE.ConeGeometry(1.6, 1.2, 16, 1, true)), neon(c, 1.2)); dish.position.set(x, 10 + i, 0); dish.rotation.z = (i ? -1 : 1) * 0.9; g.add(dish); const mast = new THREE.Mesh(track(new THREE.CylinderGeometry(0.1, 0.1, 6, 6)), neon(c, 1)); mast.position.set(x, 7, 0); g.add(mast); });
      const sc = screenMesh("analysis", 7, 3.5); sc.position.set(0, 12, 0); sc.rotation.y = 0; g.add(sc); anim.push((t) => { sc.position.y = 12 + Math.sin(t * 1.3) * 0.35; }); g.userData.top = 16; return g; }
    function makeAI(c) { const g = new THREE.Group(); const spire = new THREE.Mesh(track(new THREE.ConeGeometry(3.6, 44, 6)), track(new THREE.MeshStandardMaterial({ color: 0x120a30, emissive: c, emissiveIntensity: 0.35, metalness: 0.9, roughness: 0.2 }))); spire.position.y = 22; edges(spire, c); g.add(spire);
      const orb = new THREE.Mesh(track(new THREE.SphereGeometry(2.4, 24, 16)), neon(c, 2)); orb.position.y = 47; g.add(orb); anim.push((t) => { orb.scale.setScalar(1 + Math.sin(t * 2.2) * 0.1); });
      [3, 4.4].forEach((r, i) => { const rg = ring(r, 0.1, c, 1.6); rg.position.y = 47; g.add(rg); anim.push((t) => { rg.rotation.x = t * (0.8 + i * 0.4); rg.rotation.y = t * 0.5; }); }); g.userData.top = 52; return g; }
    function makeNews(c) { const g = new THREE.Group(); const m = body(new THREE.BoxGeometry(13, 10, 7), c, 2); m.position.y = 5; edges(m, c); g.add(m); const sc = screenMesh("news", 12, 4.2); sc.position.set(0, 13.5, 0.2); g.add(sc);
      [-5.5, 5.5].forEach((x) => { const pole = new THREE.Mesh(track(new THREE.CylinderGeometry(0.2, 0.2, 5, 6)), neon(c, 1)); pole.position.set(x, 12.5, 0); g.add(pole); }); g.userData.top = 17; return g; }
    function makeRisk(c) { const g = new THREE.Group(); const m = body(new THREE.CylinderGeometry(5.6, 6.2, 14, 8), c, 2); m.position.y = 7; edges(m, c); g.add(m); const beacon = new THREE.Mesh(track(new THREE.SphereGeometry(1.6, 16, 12)), track(new THREE.MeshStandardMaterial({ color: 0x103018, emissive: 0x2fe39b, emissiveIntensity: 2.2 }))); beacon.position.y = 16.5; g.add(beacon); g.userData.beacon = beacon;
      const shield = ring(4, 0.15, c, 1.2); shield.position.y = 10; shield.rotation.x = Math.PI / 2; g.add(shield);
      const sc = screenMesh("risk", 5.4, 2.7); sc.position.set(0, 7, 6.3); g.add(sc); g.userData.top = 19; return g; }
    const makers = { stocks: makeStocks, crypto: makeCrypto, forex: makeForex, commodities: makeCommodities, portfolio: makePortfolio, analysis: makeAnalysis, ai: makeAI, news: makeNews, risk: makeRisk };
    const pos = {};
    ORDER.forEach((id, i) => { const a = (i / ORDER.length) * Math.PI * 2 - Math.PI / 2; const x = Math.cos(a) * R, z = Math.sin(a) * R; pos[id] = new THREE.Vector3(x, 0, z); add(id, makers[id](COLORS[id]), x, z, -a + Math.PI / 2 + Math.PI); });

    // roads from the platform to each building + a ring road, with traffic
    const roadMat = track(new THREE.MeshStandardMaterial({ color: 0x0a0824, emissive: 0x3b1f9a, emissiveIntensity: 0.6 }));
    const paths = [];
    ORDER.forEach((id) => { const p = pos[id], len = p.length() - 15, rd = new THREE.Mesh(track(new THREE.BoxGeometry(2.2, 0.08, len)), roadMat); rd.position.copy(p.clone().multiplyScalar(0.5 + 7 / p.length())).setY(0.05); rd.rotation.y = Math.atan2(p.x, p.z); scene.add(rd);
      paths.push({ a: p.clone().normalize().multiplyScalar(14), b: p.clone().normalize().multiplyScalar(p.length() - 7), cls: id }); });
    const ringRoad = ring(R, 0.45, 0x5a35c8, 0.7); ringRoad.rotation.x = Math.PI / 2; ringRoad.position.y = 0.1; scene.add(ringRoad);
    let traffic = null, trafficN = 0; const tdat = [];
    function buildTraffic(n) { if (traffic) { scene.remove(traffic); traffic.geometry.dispose(); traffic.material.dispose(); } trafficN = n; tdat.length = 0; if (!n) { traffic = null; return; }
      traffic = new THREE.InstancedMesh(new THREE.BoxGeometry(0.9, 0.5, 1.8), new THREE.MeshBasicMaterial({ color: 0xffffff }), n); const col = new THREE.Color();
      for (let i = 0; i < n; i++) { const ring_ = i % 4 === 0; tdat.push(ring_ ? { ring: true, ang: Math.random() * 6.28, dir: Math.random() < 0.5 ? 1 : -1, sp: 0.1 + Math.random() * 0.12 } : { path: paths[i % paths.length], f: Math.random(), dir: i % 2 ? 1 : -1, sp: 0.18 + Math.random() * 0.25 }); col.setHex([0x27d7ff, 0xff4fd8, 0xa066ff, 0xffd24d][i % 4]); traffic.setColorAt(i, col); } scene.add(traffic); }
    const dummy = new THREE.Object3D(); let activity = 1;
    anim.push((t, dt) => { if (!traffic) return; for (let i = 0; i < trafficN; i++) { const d = tdat[i];
      if (d.ring) { d.ang += d.dir * d.sp * dt * activity; dummy.position.set(Math.cos(d.ang) * (R + d.dir * 0.9), 0.35, Math.sin(d.ang) * (R + d.dir * 0.9)); dummy.rotation.y = -d.ang + (d.dir > 0 ? 0 : Math.PI); }
      else { d.f += d.dir * d.sp * dt * activity * 0.2; if (d.f > 1) d.f = 0; if (d.f < 0) d.f = 1; dummy.position.lerpVectors(d.path.a, d.path.b, d.f); const off = d.dir * 0.55; dummy.position.x += off * Math.cos(Math.atan2(d.path.b.x, d.path.b.z)); dummy.position.z -= off * Math.sin(Math.atan2(d.path.b.x, d.path.b.z)); dummy.position.y = 0.35; dummy.rotation.y = Math.atan2(d.path.b.x, d.path.b.z) + (d.dir > 0 ? 0 : Math.PI); }
      dummy.updateMatrix(); traffic.setMatrixAt(i, dummy.matrix); } traffic.instanceMatrix.needsUpdate = true; });

    // decorative skyline + stars + ambient particles
    let skyline = null;
    function buildSkyline(n) { if (skyline) { scene.remove(skyline); skyline.geometry.dispose(); skyline.material.dispose(); skyline = null; } if (!n) return; const g = new THREE.BoxGeometry(1, 1, 1); g.translate(0, 0.5, 0);
      skyline = new THREE.InstancedMesh(g, track(new THREE.MeshStandardMaterial({ color: 0x0b0828, emissive: 0xffffff, emissiveMap: winTex(0x8a5cff, 1), emissiveIntensity: 0.65, metalness: 0.6, roughness: 0.4 })), n); const m = new THREE.Object3D();
      for (let i = 0; i < n; i++) { const a = Math.random() * 6.283, r = 105 + Math.random() * 90, w = 3 + Math.random() * 6, hh = 8 + Math.random() * (20 + (r < 140 ? 20 : 45)); m.position.set(Math.cos(a) * r, 0, Math.sin(a) * r); m.scale.set(w, hh, w); m.rotation.y = Math.random(); m.updateMatrix(); skyline.setMatrixAt(i, m.matrix); } scene.add(skyline); }
    const pts = (n, spread, y0, size, color, op) => { const p = new Float32Array(n * 3); for (let i = 0; i < n; i++) { p[i * 3] = (Math.random() - 0.5) * spread; p[i * 3 + 1] = y0 + Math.random() * 60; p[i * 3 + 2] = (Math.random() - 0.5) * spread; } const g = track(new THREE.BufferGeometry()); g.setAttribute("position", new THREE.BufferAttribute(p, 3));
      return new THREE.Points(g, track(new THREE.PointsMaterial({ color, size, transparent: true, opacity: op, depthWrite: false, blending: THREE.AdditiveBlending, sizeAttenuation: true }))); };
    const stars = pts(350, 500, 50, 0.9, 0xcbb8ff, 0.8); scene.add(stars);
    let ambient = null; const buildAmbient = (n) => { if (ambient) { scene.remove(ambient); ambient.geometry.dispose(); ambient.material.dispose(); ambient = null; } if (n) { ambient = pts(n, 160, 1, 0.35, 0x58f0ff, 0.7); scene.add(ambient); } };
    anim.push((t, dt) => { if (ambient) { const a = ambient.geometry.attributes.position; for (let i = 0; i < a.count; i++) { let y = a.getY(i) + dt * 1.1; if (y > 60) y = 1; a.setY(i, y); } a.needsUpdate = true; } stars.rotation.y = t * 0.004; });

    // real-data activity bursts: rise from a market building, green = up, red = down
    const BURST = 160, bp = new Float32Array(BURST * 3), bv = new Float32Array(BURST), blife = new Float32Array(BURST), bc = new Float32Array(BURST * 3);
    const bg = track(new THREE.BufferGeometry()); bg.setAttribute("position", new THREE.BufferAttribute(bp, 3)); bg.setAttribute("color", new THREE.BufferAttribute(bc, 3));
    const bursts = new THREE.Points(bg, track(new THREE.PointsMaterial({ size: 0.9, vertexColors: true, transparent: true, opacity: 0.95, depthWrite: false, blending: THREE.AdditiveBlending }))); bursts.frustumCulled = false; scene.add(bursts); let bi = 0;
    for (let i = 0; i < BURST; i++) bp[i * 3 + 1] = -100;
    const emit = (id, n, up) => { const b = pos[id]; if (!b) return; for (let k = 0; k < n; k++) { const i = bi++ % BURST; bp[i * 3] = b.x + (Math.random() - 0.5) * 6; bp[i * 3 + 1] = 2; bp[i * 3 + 2] = b.z + (Math.random() - 0.5) * 6; bv[i] = 3 + Math.random() * 5; blife[i] = 1; const c = up ? [0.18, 0.9, 0.6] : [1, 0.3, 0.4]; bc.set(c, i * 3); } bg.attributes.color.needsUpdate = true; };
    anim.push((t, dt) => { let any = false; for (let i = 0; i < BURST; i++) { if (blife[i] > 0) { any = true; bp[i * 3 + 1] += bv[i] * dt; blife[i] -= dt * 0.35; if (blife[i] <= 0) bp[i * 3 + 1] = -100; } } if (any) bg.attributes.position.needsUpdate = true; });

    // AI avatar
    const avatar = new THREE.Group(); avatar.position.set(0, 3.2, 7.5);
    const head = new THREE.Mesh(track(new THREE.IcosahedronGeometry(1.1, 1)), track(new THREE.MeshBasicMaterial({ color: 0x27d7ff, wireframe: true }))); head.position.y = 3.6; avatar.add(head);
    const core = new THREE.Mesh(track(new THREE.SphereGeometry(0.65, 20, 14)), neon(0xff4fd8, 2.2)); core.position.y = 3.6; avatar.add(core);
    const torso = new THREE.Mesh(track(new THREE.ConeGeometry(1.5, 3, 12, 1, true)), track(new THREE.MeshBasicMaterial({ color: 0x8a5cff, wireframe: true, transparent: true, opacity: 0.8 }))); torso.position.y = 1.2; avatar.add(torso);
    const halo = ring(1.9, 0.06, 0x27d7ff, 2); halo.rotation.x = Math.PI / 2; halo.position.y = 5.2; avatar.add(halo);
    const orbit = [0, 1, 2].map((i) => { const o = new THREE.Mesh(track(new THREE.SphereGeometry(0.17, 8, 6)), neon(0x58f0c8, 2)); avatar.add(o); return o; });
    avatar.traverse((o) => { if (o.isMesh) { o.userData.bid = "ai"; pickables.push(o); } }); scene.add(avatar);
    let talk = 0; anim.push((t) => { avatar.position.y = 3.2 + Math.sin(t * 1.4) * 0.25; head.rotation.y = t * 0.8; halo.rotation.z = t; const s = 1 + talk * 0.25 * Math.abs(Math.sin(t * 14)); core.scale.setScalar(s); talk = Math.max(0, talk - 0.005);
      orbit.forEach((o, i) => { const a = t * 1.3 + (i * Math.PI * 2) / 3; o.position.set(Math.cos(a) * 1.7, 3.6 + Math.sin(a * 1.7) * 0.5, Math.sin(a) * 1.7); }); });

    // screens (painted from the real snapshot)
    function paint(id, title, rows, accent = "#27d7ff", foot = "") {
      const s = screens[id]; if (!s) return; const c = s.cv.getContext("2d"), W = s.cv.width, H = s.cv.height;
      c.fillStyle = "#050515"; c.fillRect(0, 0, W, H); c.strokeStyle = accent; c.lineWidth = 3; c.strokeRect(2, 2, W - 4, H - 4);
      c.fillStyle = accent; c.font = "bold 20px monospace"; c.fillText(title.slice(0, 26), 12, 26); c.font = "bold 18px monospace";
      rows.slice(0, 3).forEach(([l, r, col], i) => { const y = 54 + i * 28; c.fillStyle = "#cfe3ff"; c.fillText(String(l).slice(0, 12), 12, y); c.fillStyle = col || "#ffffff"; c.textAlign = "right"; c.fillText(String(r).slice(0, 18), W - 12, y); c.textAlign = "left"; });
      if (foot) { c.fillStyle = "#ffb02e"; c.font = "13px monospace"; c.fillText(foot.slice(0, 34), 12, H - 8); } s.tex.needsUpdate = true; }
    const gain = "#2fe39b", loss = "#ff5064", dim = "#7f93b0";
    function paintAll(d) {
      const fmt = (q) => (q.price == null ? ["n/a", dim] : [`${q.price >= 1000 ? q.price.toFixed(0) : q.price >= 10 ? q.price.toFixed(2) : q.price.toFixed(4)} ${q.change_pct == null ? "" : (q.change_pct >= 0 ? "+" : "") + q.change_pct.toFixed(1) + "%"}`, q.change_pct == null ? "#cfe3ff" : q.change_pct >= 0 ? gain : loss]);
      for (const cid of ["stocks", "crypto", "forex", "commodities"]) { const qs = d.classes[cid], ok = qs.filter((q) => q.price != null);
        const foot = !ok.length ? "NO LIVE DATA" : ok.some((q) => q.delayed) ? "DELAYED (daily reference)" : ok.some((q) => q.stale_seconds) ? "STALE – last real values" : ok.length < qs.length ? `PARTIAL ${ok.length}/${qs.length}` : "";
        paint(cid, BUILDINGS[cid].name.toUpperCase().replace("CRYPTOCURRENCY ", "CRYPTO "), (ok.length ? ok : qs).slice(0, 3).map((q) => { const [t, col] = fmt(q); return [q.name, t, col]; }), "#" + COLORS[cid].toString(16).padStart(6, "0"), foot); }
      const p = d.portfolio; paint("portfolio", "PORTFOLIO (PAPER)", [["Net worth", p.equity.toLocaleString(undefined, { maximumFractionDigits: 0 })], ["P&L", `${p.pnl >= 0 ? "+" : ""}${p.pnl.toFixed(0)} (${p.return_pct.toFixed(1)}%)`, p.pnl >= 0 ? gain : loss], ["Positions", p.positions]], "#a066ff", "VIRTUAL MONEY");
      paint("risk", "RISK CONTROL", [["Level", d.risk.level.toUpperCase(), d.risk.level === "high" ? loss : d.risk.level === "elevated" ? "#ffb02e" : gain], ["Invested", d.risk.invested_pct + "%"], ["Warnings", d.risk.warnings.length]], "#7dffb0");
      const bc_ = d.risk.level === "high" ? 0xff3040 : d.risk.level === "elevated" ? 0xffb02e : 0x2fe39b; const bm = bmap.risk.userData.beacon.material; bm.emissive.setHex(bc_); 
      const se = d.sentiment; rim.material = neon(se.label === "bullish" ? 0x2fe39b : se.label === "bearish" ? 0xff5064 : 0x27d7ff, 1.6);
      paint("analysis", "ANALYSIS CENTRE", [["Mood", se.label, se.label === "bullish" ? gain : se.label === "bearish" ? loss : "#cfe3ff"], ["Breadth", se.breadth_pct == null ? "n/a" : se.breadth_pct + "% up"], ["F&G", se.fear_greed?.value == null ? "n/a" : se.fear_greed.value]], "#58f0c8", "open for charts");
      activity = Math.min(1.8, 0.5 + Math.abs(se.avg_change_pct || 0) / 2);
    }
    let nIdx = 0; const paintNews = () => { const d = snap; if (!d || !screens.news) return; const n = d.news; if (!n.length) return paint("news", "NEWS & SIGNALS", [["Headlines", "n/a", dim]], "#ff7ad9", "NO FEED DATA"); const t = n[nIdx++ % n.length].title; paint("news", "NEWS & SIGNALS", [[t.slice(0, 28), ""], [t.slice(28, 56), ""], [t.slice(56, 84), ""]], "#ff7ad9", "your configured feeds"); };
    const newsTimer = setInterval(paintNews, 6000);

    // quality / sizing / loop
    let low = lowPower, W = 1, H = 1, raf = 0, running = false, needRender = true, last = 0, clock = 0, frames = [];
    const ANIMATE = () => !REDUCED;
    function applyQuality() { low = lowPower; renderer.setPixelRatio(low ? 1 : Math.min(window.devicePixelRatio || 1, 1.75)); buildSkyline(low ? 50 : 150); buildTraffic(low ? 20 : 70); buildAmbient(low ? 0 : 260); stars.visible = !low; pl.forEach((l, i) => { l.visible = !low || i === 0; }); resize(); kick(); }
    function resize() { const r = stage.getBoundingClientRect(); W = Math.max(200, r.width); H = Math.max(200, r.height); renderer.setSize(W, H, false); camera.aspect = W / H; camera.updateProjectionMatrix(); kick(); }
    const ro = new ResizeObserver(resize); ro.observe(stage);
    let tween = null;
    const fly = (tp, tt, ms = 1100) => { tween = { t0: performance.now(), ms, p0: camera.position.clone(), t0v: controls.target.clone(), p1: tp, t1: tt }; kick(); };
    const home = () => fly(new THREE.Vector3(0, 62, 92), new THREE.Vector3(0, 6, 0), 1200);
    const flyTo = (id) => { const b = pos[id]; if (!b) return; const dir = b.clone().normalize(); const top = bmap[id].userData.top || 20; fly(b.clone().add(dir.multiplyScalar(26)).setY(top * 0.7 + 8), b.clone().setY(top * 0.42)); };
    const district = (ids) => { const c = new THREE.Vector3(); ids.forEach((i) => c.add(pos[i])); c.multiplyScalar(1 / ids.length); const d = c.clone().normalize(); fly(c.clone().add(d.multiplyScalar(34)).setY(26), c.clone().setY(8)); };
    camera.position.set(0, 62, 92); controls.target.set(0, 6, 0); controls.update();
    controls.addEventListener("change", kick); controls.addEventListener("start", () => { tween = null; controls.autoRotate = false; });

    function frame(ts) {
      raf = 0; if (!running || document.hidden) return;
      const dt = Math.min(0.1, (ts - (last || ts)) / 1000); const interval = low ? 1000 / 30 : 0;
      if (interval && ts - last < interval) { schedule(); return; } last = ts; clock += dt;
      if (tween) { const k = Math.min(1, (performance.now() - tween.t0) / tween.ms), e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2; camera.position.lerpVectors(tween.p0, tween.p1, e); controls.target.lerpVectors(tween.t0v, tween.t1, e); if (k >= 1) tween = null; }
      if (ANIMATE()) { anim.forEach((f) => f(clock, dt)); if (!selected && !tween && !hoveredId) { controls.autoRotate = !low; } else controls.autoRotate = false; }
      controls.update(); renderer.render(scene, camera); needRender = false; drawMini(); placeBubble();
      frames.push(dt * 1000); if (frames.length > 120) { const avg = frames.reduce((a, b) => a + b, 0) / frames.length; frames = []; if (!low && !userChoseQuality && avg > 48 && ANIMATE()) { lowPower = true; localStorage.setItem("jarvis_tc_low", "1"); syncLow(); applyQuality(); toast({ title: "City switched to low-power mode", body: `Frames were taking ${avg.toFixed(0)} ms on this device. Toggle it with the Low power button.` }, 8000); } }
      if (ANIMATE() || tween || needRender) schedule();
    }
    function schedule() { if (!raf && running && !document.hidden) raf = requestAnimationFrame(frame); }
    function kick() { needRender = true; schedule(); }

    // picking
    const ray = new THREE.Raycaster(), ptr = new THREE.Vector2(); let down = null, hoveredId = null, lastMove = 0;
    const pick = (ev) => { const r = canvas.getBoundingClientRect(); ptr.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1); ray.setFromCamera(ptr, camera); const hit = ray.intersectObjects(pickables, false)[0]; return hit ? hit.object.userData.bid : null; };
    canvas.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    canvas.addEventListener("pointerup", (e) => { if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 6) { const id = pick(e); if (id) openBuilding(id); } down = null; });
    canvas.addEventListener("pointermove", (e) => { if (e.pointerType !== "mouse" || e.buttons || performance.now() - lastMove < 40) return; lastMove = performance.now(); const id = pick(e); if (id !== hoveredId) { hoveredId = id; hovered = id; canvas.style.cursor = id ? "pointer" : "grab"; Object.keys(bmap).forEach((k) => bmap[k].traverse((o) => { if (o.isMesh && o.material?.emissive && o.material.emissiveIntensity < 1.4 && !o.userData.keep) o.userData.base ??= o.material.emissiveIntensity; })); kick(); }
      if (id) { tip.hidden = false; tip.style.left = `${e.offsetX + 14}px`; tip.style.top = `${e.offsetY + 14}px`; tip.textContent = `${BUILDINGS[id].name} – ${cardLine(id)}`; } else tip.hidden = true; });
    canvas.addEventListener("pointerleave", () => { hoveredId = null; tip.hidden = true; });
    const marker = new THREE.Mesh(track(new THREE.RingGeometry(9, 9.8, 48)), track(new THREE.MeshBasicMaterial({ color: 0x27d7ff, side: THREE.DoubleSide, transparent: true, opacity: 0.9 }))); marker.rotation.x = -Math.PI / 2; marker.position.y = 0.2; marker.visible = false; scene.add(marker);
    anim.push((t) => { marker.scale.setScalar(1 + Math.sin(t * 4) * 0.04); });

    // minimap
    const mc = mini.getContext("2d");
    function drawMini() { const S = 150, k = S / (R * 2.7); mc.clearRect(0, 0, S, S); mc.fillStyle = "rgba(6,3,24,.85)"; mc.fillRect(0, 0, S, S); mc.strokeStyle = "rgba(120,90,255,.6)"; mc.strokeRect(0.5, 0.5, S - 1, S - 1);
      const X = (x) => S / 2 + x * k, Z = (z) => S / 2 + z * k; mc.beginPath(); mc.arc(S / 2, S / 2, 14 * k, 0, 7); mc.strokeStyle = "rgba(39,215,255,.6)"; mc.stroke(); mc.beginPath(); mc.arc(S / 2, S / 2, R * k, 0, 7); mc.strokeStyle = "rgba(160,102,255,.35)"; mc.stroke();
      ORDER.forEach((id) => { const p = pos[id]; const ok = snap?.classes?.[id] ? snap.classes[id].some((q) => q.price != null) : !!snap; mc.fillStyle = id === selected ? "#ffffff" : ok ? "#" + COLORS[id].toString(16).padStart(6, "0") : "#59657a"; mc.beginPath(); mc.arc(X(p.x), Z(p.z), id === selected ? 5 : 3.5, 0, 7); mc.fill(); });
      const a = Math.atan2(controls.target.x - camera.position.x, controls.target.z - camera.position.z); mc.save(); mc.translate(X(camera.position.x), Z(camera.position.z)); mc.rotate(-a + Math.PI); mc.fillStyle = "#ff4fd8"; mc.beginPath(); mc.moveTo(0, -6); mc.lineTo(4, 5); mc.lineTo(-4, 5); mc.closePath(); mc.fill(); mc.restore(); }
    mini.addEventListener("click", (e) => { const r = mini.getBoundingClientRect(), S = 150, k = S / (R * 2.7), x = ((e.clientX - r.left) / r.width * S - S / 2) / k, z = ((e.clientY - r.top) / r.height * S - S / 2) / k; let best = null, bd = 1e9; ORDER.forEach((id) => { const d = Math.hypot(pos[id].x - x, pos[id].z - z); if (d < bd) { bd = d; best = id; } }); if (bd < 9) openBuilding(best); else if (Math.hypot(x, z) < 15) { closeBuilding(); home(); } else fly(new THREE.Vector3(x * 1.3, 34, z * 1.3 + 30), new THREE.Vector3(x, 4, z)); });
    const proj = new THREE.Vector3(); function placeBubble() { if (bubble.hidden) return; proj.copy(avatar.position).add(new THREE.Vector3(0, 6.5, 0)).project(camera); const vis = proj.z < 1; bubble.style.display = vis ? "" : "none"; bubble.style.left = `${(proj.x * 0.5 + 0.5) * W}px`; bubble.style.top = `${(-proj.y * 0.5 + 0.5) * H}px`; }
    const onFs = () => { setTimeout(resize, 80); }; document.addEventListener("fullscreenchange", onFs);
    const onVis = () => (document.hidden ? stop() : start()); document.addEventListener("visibilitychange", onVis);
    function start() { if (running) return; running = true; last = 0; kick(); }
    function stop() { running = false; cancelAnimationFrame(raf); raf = 0; }

    applyQuality(); home(); tween && (tween.ms = 1);
    stage.append(mini); canvas.tcApi = {
      ids: () => ORDER, screenPos: (id) => { const r = canvas.getBoundingClientRect(), top = bmap[id].userData.top || 20, v = new THREE.Vector3();
        for (const fy of [0.4, 0.55, 0.25, 0.7, 0.12]) for (const dx of [0, -3, 3, -5, 5]) { v.copy(pos[id]).setY(top * fy); const side = new THREE.Vector3(-pos[id].z, 0, pos[id].x).normalize().multiplyScalar(dx); v.add(side); const q = v.clone().project(camera);
          if (q.z > 1 || Math.abs(q.x) > 0.98 || Math.abs(q.y) > 0.98) continue; ptr.set(q.x, q.y); ray.setFromCamera(ptr, camera); const hit = ray.intersectObjects(pickables, false)[0]; if (hit && hit.object.userData.bid === id) return { x: r.left + (q.x * 0.5 + 0.5) * r.width, y: r.top + (-q.y * 0.5 + 0.5) * r.height }; }
        return null; },
      capture: () => { renderer.render(scene, camera); return canvas.toDataURL("image/png"); },
      avatarPos: () => { const p = avatar.position.clone().add(new THREE.Vector3(0, 3.6, 0)).project(camera); const r = canvas.getBoundingClientRect(); return { x: r.left + (p.x * 0.5 + 0.5) * r.width, y: r.top + (-p.y * 0.5 + 0.5) * r.height }; },
      selected: () => selected, camera: () => ({ x: camera.position.x, y: camera.position.y, z: camera.position.z, tx: controls.target.x, tz: controls.target.z, dist: camera.position.distanceTo(controls.target) }),
      stats: () => ({ calls: renderer.info.render.calls, triangles: renderer.info.render.triangles, geometries: renderer.info.memory.geometries, textures: renderer.info.memory.textures, low, pixelRatio: renderer.getPixelRatio(), traffic: trafficN, tweening: !!tween }),
      screenText: (id) => screens[id]?.cv.toDataURL("image/png").length, running: () => running,
    };
    return {
      THREE, canvas, onData: (d) => { paintAll(d); paintNews(); for (const cid of ["stocks", "crypto", "forex", "commodities"]) { const ch = d.classes[cid].filter((q) => q.price != null && q.change_pct != null); if (ch.length) { const avg = ch.reduce((s, q) => s + q.change_pct, 0) / ch.length; emit(cid, Math.min(40, 8 + Math.round(Math.abs(avg) * 6)), avg >= 0); } } kick(); },
      fly: flyTo, home, district, resize, mark: (id) => { marker.visible = !!id; if (id) marker.position.set(pos[id].x, 0.2, pos[id].z); kick(); }, avatarTalk: () => { talk = 1; kick(); }, applyQuality, start, stop, avatarPos: () => avatar,
      dispose: () => { stop(); clearInterval(newsTimer); ro.disconnect(); document.removeEventListener("fullscreenchange", onFs); document.removeEventListener("visibilitychange", onVis); controls.dispose();
        scene.traverse((o) => { o.geometry?.dispose?.(); const m = o.material; (Array.isArray(m) ? m : m ? [m] : []).forEach((x) => { x.map?.dispose?.(); x.emissiveMap?.dispose?.(); x.dispose?.(); }); }); disposables.forEach((d) => d.dispose?.()); renderer.dispose(); renderer.forceContextLoss(); canvas.remove(); },
    };
  }
  function applyQuality() { scene3d?.applyQuality(); }

  // ---------------------------------------------------------------- avatar speech + mount
  const speakBtn = btn("🔊 Speak update", () => snap && voice.say(snap.brief), "sm");
  stage.append(bar, hud, bubble, tip);
  set(hud, status, h("div", { class: "row wrap" }, scene3d ? null : pill("3D unavailable here – building list shown", "warn"), speakBtn));
  if (scene3d) { scene3d.canvas.addEventListener("dblclick", () => scene3d.home()); }
  root.append(h("div", { class: "tc-wrap" }, stage, panel), legend, h("div", { class: scene3d ? "tc-list tc-list-small" : "tc-list" }, list));
  root.classList.add("tc-root");
  await loadData();
  if (snap) { say(snap.brief.split(/(?<=[.!?])\s/)[0]); drawList(); }
  scene3d?.start(); scene3d?.resize();
  const poll = setInterval(() => { if (!document.hidden) loadData(); }, 60000);
  return {
    destroy() { clearInterval(poll); stopDash?.(); scene3d?.dispose(); root.classList.remove("tc-open", "tc-root"); },
    show() { scene3d?.start(); scene3d?.resize(); loadData(); }, hide() { scene3d?.stop(); },
  };
}
