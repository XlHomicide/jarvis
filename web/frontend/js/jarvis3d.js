// JARVIS City – the main dashboard. A 3D (Three.js) city in which EVERY building is one JARVIS application: the buildings, their names, their
// districts and their routes come from the one navigation configuration (/api/ui/apps), and each building's beacon, glow and data stream
// come from the real per-application status (/api/city/status). Decoration (skyline, stars, ambient traffic) is labelled as decoration.
// Without WebGL the same buildings are reachable through the building list.
import { get, isDesktop } from "./api.js";
import { h, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";
import { CELL, DCOL, DORDER, RING, footprint, footprints, hash, layout } from "./citylayout.js";
import { createCityLife } from "./citylife.js";
import { createCityTasks } from "./citytasks.js";
import { createTown } from "./citytown.js";
import { createCivicTown } from "./citybuildings.js";
import { createEnvironment, PRESETS as ENV_PRESETS } from "./cityenv.js";
import { loadSettings, saveSettings, settingsPanel, syncSettingsFromBackend } from "./citysettings.js";
import { createCityAudio } from "./cityaudio.js";
import { createCityAssistant } from "./cityassistant.js";
import { post } from "./api.js";

const REDUCED = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const SCOL = { active: 0x2fe39b, processing: 0xffb02e, warning: 0xffb02e, failed: 0xff3b4e, paused: 0xa066ff, idle: 0x3a6fb0, disconnected: 0x59657a };
const SLABEL = { active: "Active", processing: "Processing", warning: "Warning", failed: "Failed", paused: "Paused", idle: "Idle", disconnected: "Disconnected" };
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const hex = (n) => "#" + n.toString(16).padStart(6, "0");
const webglOK = () => { try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; } };
export const enter = (route) => { location.hash = `#/${route}`; };

export async function jarvisCity(root) {
  const [appsRes] = await Promise.all([get("/api/ui/apps").catch(() => []), syncSettingsFromBackend()]);
  const apps = appsRes.filter((a) => a.building && (isDesktop || !a.desktop_only));
  if (!apps.length) { root.append(h("div", { class: "banner err" }, "The navigation configuration could not be loaded from the JARVIS core.")); return; }
  const byId = Object.fromEntries(apps.map((a) => [a.id, a])), L = layout(apps);
  let status = {}, summary = {}, selected = null, hoveredId = null, entering = null, scene3d = null, userLow = false;
  const cityCfg = loadSettings(), clockPill = h("span", { class: "pill info", title: "City time" }, ""), audio = createCityAudio();
  let lowPower = localStorage.getItem("jarvis_jc_low") === "1";
  const mobile = window.matchMedia("(max-width: 820px)").matches;
  if (mobile && localStorage.getItem("jarvis_jc_low") === null) lowPower = true;
  const gl = webglOK() && localStorage.getItem("jarvis_jc_list") !== "1";

  const stage = h("div", { class: "jc-stage" }), hud = h("div", { class: "jc-hud" }), tip = h("div", { class: "jc-tip", hidden: true }), banner = h("div", { class: "jc-enter", hidden: true });
  const listBox = h("div", { class: "jc-list" }), live = h("div", { class: "row wrap" });
  const stOf = (id) => status[id] || { status: "idle", task: null };

  function drawList() {
    set(listBox, L.districts.map((d) => h("div", { class: "jc-dist" }, h("div", { class: "jc-dist-h", style: { color: hex(d.color) } }, d.name),
      h("div", { class: "jc-dist-g" }, d.ids.map((id) => { const a = byId[id], s = stOf(id);
        return h("a", { class: "jc-card", href: `#/${a.route}`, "data-building": id, title: a.description, style: { "--c": hex(d.color) } },
          h("span", { class: `jc-dot s-${s.status}`, title: SLABEL[s.status] }), h("span", { class: "ico" }, a.icon), h("b", {}, a.name), h("small", { class: "muted" }, s.task || SLABEL[s.status])); })))));
  }
  function drawLive() {
    const n = (k) => Object.values(status).filter((s) => s.status === k).length, sm = summary || {};
    set(live, pill(`${apps.length} buildings`, "info"), pill(`${n("active") + n("processing")} active`, n("active") + n("processing") ? "ok" : ""), n("warning") + n("failed") ? pill(`${n("warning") + n("failed")} need attention`, "err") : null,
      sm.agents != null ? pill(`agents ${sm.agents_active ?? 0}/${sm.agents}`, sm.agents_active ? "ok" : "") : null, sm.modules != null ? pill(`modules ${sm.modules}${sm.modules_problem ? ` (${sm.modules_problem} problem)` : ""}`, sm.modules_problem ? "warn" : "") : null);
  }
  async function loadStatus(fresh = false) {
    try { const r = await get(`/api/city/status${fresh ? "?fresh=true" : ""}`); status = r.apps; summary = r.summary; }
    catch (e) { set(live, pill(`live status unavailable: ${e.message.slice(0, 60)}`, "err")); return; }
    drawLive(); drawList(); scene3d?.onStatus(status, summary);
  }

  // ---- 3D scene ------------------------------------------------------------------------------------------------------------------------------
  async function buildScene() {
    const THREE = await import("/static/vendor/three/three.module.min.js");
    const { OrbitControls } = await import("/static/vendor/three/OrbitControls.js");
    const canvas = h("canvas", { class: "jc-canvas", tabindex: 0, "aria-label": "JARVIS City – every building is an application" }); stage.prepend(canvas);
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: !lowPower, powerPreference: "high-performance" });
    renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.35;
    const scene = new THREE.Scene(); scene.fog = new THREE.FogExp2(0x070216, 0.0013);
    const camera = new THREE.PerspectiveCamera(46, 1, 1, 3200);
    const controls = new OrbitControls(camera, canvas);
    Object.assign(controls, { enableDamping: true, dampingFactor: 0.09, maxPolarAngle: 1.38, minDistance: 16, maxDistance: 430, screenSpacePanning: false, autoRotateSpeed: 0.25, panSpeed: 1.1, zoomSpeed: 0.9 });
    controls.mouseButtons = { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.ROTATE };
    controls.touches = { ONE: THREE.TOUCH.PAN, TWO: THREE.TOUCH.DOLLY_ROTATE };
    const disp = [], pickables = [], bmap = {}, anim = [], beacons = {}, track = (o) => { disp.push(o); return o; };
    let life = null, env = null, town = null, tasks = null, civicTown = null;      // City 2.0: people, traffic, bubbles (citylife.js); created once the buildings exist
    const cache = new Map(); const memo = (k, f) => { if (!cache.has(k)) cache.set(k, track(f())); return cache.get(k); };

    // sky + ground
    const sk = document.createElement("canvas"); sk.width = 4; sk.height = 256; { const c = sk.getContext("2d"), g = c.createLinearGradient(0, 0, 0, 256); g.addColorStop(0, "#04010f"); g.addColorStop(0.5, "#1a0a40"); g.addColorStop(0.85, "#3a1670"); g.addColorStop(1, "#0d2562"); c.fillStyle = g; c.fillRect(0, 0, 4, 256); }
    const skyTex = track(new THREE.CanvasTexture(sk)); skyTex.colorSpace = THREE.SRGBColorSpace; scene.background = skyTex;
    const mix = (a, b, t) => { const A = new THREE.Color(a), B = new THREE.Color(b); return "#" + A.lerp(B, t).getHexString(); };
    let skyF = -1;
    const gc = document.createElement("canvas"); gc.width = gc.height = 128; { const c = gc.getContext("2d"); c.fillStyle = "#06031a"; c.fillRect(0, 0, 128, 128); c.strokeStyle = "rgba(120,90,255,.6)"; c.strokeRect(0, 0, 128, 128); c.strokeStyle = "rgba(40,200,255,.2)"; c.beginPath(); c.moveTo(64, 0); c.lineTo(64, 128); c.moveTo(0, 64); c.lineTo(128, 64); c.stroke(); }
    const gt = track(new THREE.CanvasTexture(gc)); gt.wrapS = gt.wrapT = THREE.RepeatWrapping; gt.repeat.set(90, 90); gt.colorSpace = THREE.SRGBColorSpace; gt.anisotropy = 4;
    const ground = new THREE.Mesh(track(new THREE.PlaneGeometry(900, 900)), track(new THREE.MeshStandardMaterial({ map: gt, emissiveMap: gt, emissive: 0xffffff, emissiveIntensity: 0.5, roughness: 0.9 }))); ground.rotation.x = -Math.PI / 2; ground.position.y = -0.05; scene.add(ground);
    const amb = new THREE.AmbientLight(0x6a5cff, 0.6), hemi = new THREE.HemisphereLight(0x8a6bff, 0x0c1c55, 0.75); scene.add(amb, hemi);
    const lights = [[0x27d7ff, 0, 40, 0, 2600], [0xff4fd8, -140, 40, 100, 1900], [0x8a5cff, 140, 40, -100, 1900]].map(([c, x, y, z, i]) => { const l = new THREE.PointLight(c, i, 260, 1.5); l.userData.base = i; l.position.set(x, y, z); scene.add(l); return l; });

    // Ultra tier only (opt-in, hard-warned in citysettings.js): a real shadow-casting sun, a one-time static
    // reflection env map for glass, and baked AO (the AO itself lives in citygeom.js/citybuildings.js).
    let ultra = cityCfg.quality === "ultra";
    const sun = new THREE.DirectionalLight(0xfff2d8, 0); sun.position.set(130, 190, 95); sun.target.position.set(0, 0, 0);
    sun.shadow.mapSize.set(1024, 1024); sun.shadow.bias = -0.0015;
    Object.assign(sun.shadow.camera, { near: 10, far: 420, left: -160, right: 160, top: 160, bottom: -160 });
    scene.add(sun, sun.target);
    // A real per-frame live reflection (CubeCamera), or even baking the dense live scene into one with
    // PMREMGenerator.fromScene, measured several real seconds of main-thread stall here – instead this builds a
    // tiny hand-painted cube texture (six 4×4 canvases, no render-to-texture pass at all) from the current
    // theme's own sky colours, so it's effectively free and still gives glass a believable tinted reflection.
    let envTex = null;
    function buildEnvCube() {
      const P = ENV_PRESETS[cityCfg.env] || ENV_PRESETS.night, top = new THREE.Color(P.top), hor = new THREE.Color(P.hor), bot = new THREE.Color(0x05050a);
      const mk = (c) => { const cv = document.createElement("canvas"); cv.width = cv.height = 4; cv.getContext("2d").fillStyle = "#" + c.getHexString(); cv.getContext("2d").fillRect(0, 0, 4, 4); return cv; };
      const t = track(new THREE.CubeTexture([mk(hor), mk(hor), mk(top), mk(bot), mk(hor), mk(hor)])); t.needsUpdate = true; t.colorSpace = THREE.SRGBColorSpace; return t;
    }
    function bakeEnvMap() { envTex = buildEnvCube(); scene.environment = envTex; civicTown?.setEnvMap(envTex); }
    function clearEnvMap() { envTex = null; scene.environment = null; civicTown?.setEnvMap(null); }
    function applyUltra(v) {
      ultra = !!v; renderer.shadowMap.enabled = ultra; renderer.shadowMap.type = THREE.PCFShadowMap;
      sun.intensity = ultra ? 1.1 : 0; sun.castShadow = ultra; ground.receiveShadow = ultra; kick();
      // rebuilding the civic town (AO baked in) is the one step with real cost – deferred past this click/tick
      // so the modal closing and this toast aren't delayed by it, with a wide margin on a slow GPU.
      if (ultra) toast({ title: "Turning on Ultra graphics…", body: "Baking shadows and reflections." }, 4000);
      setTimeout(() => { civicTown?.setUltra(ultra); if (ultra) bakeEnvMap(); else clearEnvMap(); kick(); }, 0);
    }

    // materials / textures
    const winTex = (color) => memo(`win${color}`, () => { const c = document.createElement("canvas"); c.width = 64; c.height = 128; const x = c.getContext("2d"); x.fillStyle = "#05051a"; x.fillRect(0, 0, 64, 128); const col = hex(color), r = (() => { let s = color; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); })();
      for (let yy = 4; yy < 124; yy += 8) for (let xx = 4; xx < 60; xx += 8) if (r() < 0.55) { x.fillStyle = r() < 0.12 ? "#ffffff" : col; x.globalAlpha = 0.35 + r() * 0.6; x.fillRect(xx, yy, 4, 5); } x.globalAlpha = 1; const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.colorSpace = THREE.SRGBColorSpace; return t; });
    const bodyMat = (color) => memo(`body${color}`, () => new THREE.MeshStandardMaterial({ color: 0x0b0b26, emissive: 0xffffff, emissiveMap: winTex(color), emissiveIntensity: 1.25, metalness: 0.7, roughness: 0.3 }));
    const neon = (color, k = 1.4) => memo(`neon${color}:${k}`, () => new THREE.MeshStandardMaterial({ color: 0x0a0a22, emissive: color, emissiveIntensity: k, metalness: 0.4, roughness: 0.4 }));
    const lineMat = (color) => memo(`line${color}`, () => new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.85 }));
    const geo = (k, f) => memo(`g${k}`, f);
    const body = (g, color) => { const m = new THREE.Mesh(g, bodyMat(color)); m.add(new THREE.LineSegments(memo(`e${g.uuid}`, () => new THREE.EdgesGeometry(g)), lineMat(color))); return m; };
    const ringM = (r, t, color, k = 1.4) => new THREE.Mesh(geo(`tor${r}:${t}`, () => new THREE.TorusGeometry(r, t, 8, 40)), neon(color, k));
    const Bx = (w, hh, d) => geo(`b${w}:${hh}:${d}`, () => new THREE.BoxGeometry(w, hh, d)), Cy = (a, b, hh, n = 16) => geo(`c${a}:${b}:${hh}:${n}`, () => new THREE.CylinderGeometry(a, b, hh, n));
    const up = (m, y) => { m.position.y = y; return m; };

    // building archetypes: one distinct silhouette per kind; every building gets a beacon (status) and a name sign
    const ARCH = ["tower", "cyl", "step", "dome", "twin", "spire", "hex"];
    function archetype(kind, w, H, c, id) {
      const g = new THREE.Group();
      if (kind === "tower") { let y = 0; [[1, 0.5], [0.78, 0.3], [0.52, 0.2]].forEach(([k, f]) => { const hh = H * f; g.add(up(body(Bx(w * k, hh, w * k), c), y + hh / 2)); y += hh; }); g.add(up(new THREE.Mesh(Cy(0.15, 0.4, H * 0.25, 6), neon(c, 1.8)), H * 1.12)); }
      else if (kind === "cyl") { g.add(up(body(Cy(w * 0.5, w * 0.56, H, 18), c), H / 2)); [0.25, 0.5, 0.75].forEach((f) => { const r = ringM(w * 0.62, 0.2, c); r.rotation.x = Math.PI / 2; r.position.y = H * f; g.add(r); }); }
      else if (kind === "step") { let y = 0; [1, 0.78, 0.56, 0.34].forEach((k) => { const hh = H / 4; g.add(up(body(Bx(w * k, hh, w * k), c), y + hh / 2)); y += hh; }); g.add(up(new THREE.Mesh(geo(`cone${c}`, () => new THREE.ConeGeometry(w * 0.16, H * 0.3, 4)), neon(c, 2)), H * 1.12)); }
      else if (kind === "dome") { g.add(up(body(Bx(w, H * 0.5, w * 0.85), c), H * 0.25)); const d = new THREE.Mesh(geo(`dome${w}`, () => new THREE.SphereGeometry(w * 0.42, 22, 12, 0, Math.PI * 2, 0, Math.PI / 2)), memo(`domeMat${c}`, () => new THREE.MeshStandardMaterial({ color: 0x0c1a3a, emissive: c, emissiveIntensity: 0.55, metalness: 0.9, roughness: 0.2 }))); d.position.y = H * 0.5; g.add(d); g.add(up(new THREE.Mesh(Cy(0.1, 0.1, H * 0.35, 6), neon(c, 1.6)), H * 0.5 + w * 0.42 + H * 0.15)); }
      else if (kind === "twin") { [-1, 1].forEach((s) => { const t = up(body(Bx(w * 0.36, H, w * 0.5), c), H / 2); t.position.x = s * w * 0.32; g.add(t); }); g.add(up(new THREE.Mesh(Bx(w * 0.4, 1.2, w * 0.3), neon(c, 1.3)), H * 0.7)); }
      else if (kind === "spire") { const sp = new THREE.Mesh(geo(`sp${w}:${H}`, () => new THREE.ConeGeometry(w * 0.5, H, 6)), memo(`spMat${c}`, () => new THREE.MeshStandardMaterial({ color: 0x120a30, emissive: c, emissiveIntensity: 0.4, metalness: 0.9, roughness: 0.2 }))); sp.position.y = H / 2; sp.add(new THREE.LineSegments(memo(`e${sp.geometry.uuid}`, () => new THREE.EdgesGeometry(sp.geometry)), lineMat(c))); g.add(sp); g.add(up(new THREE.Mesh(geo("orb", () => new THREE.SphereGeometry(1, 14, 10)), neon(c, 2)), H + 1)); }
      else { g.add(up(body(Cy(w * 0.48, w * 0.52, H, 6), c), H / 2)); g.add(up(new THREE.Mesh(Cy(w * 0.55, w * 0.55, 0.8, 6), neon(c, 1.5)), H)); g.add(up(new THREE.Mesh(Cy(0.12, 0.12, H * 0.3, 6), neon(c, 1.6)), H * 1.15)); }
      return g;
    }
    function special(id, w, H, c) {
      const g = new THREE.Group();
      if (id === "headquarters") { let y = 0; [[1, 0.35], [0.74, 0.3], [0.5, 0.25], [0.28, 0.1]].forEach(([k, f]) => { const hh = H * f; g.add(up(body(Bx(w * k, hh, w * k), c), y + hh / 2)); y += hh; });
        [0.55, 0.8, 1.05].forEach((f, i) => { const r = ringM(w * (0.7 - i * 0.12), 0.25, i % 2 ? 0xff4fd8 : c, 1.7); r.rotation.x = Math.PI / 2; r.position.y = H * f; g.add(r); anim.push((t) => { r.rotation.z = t * (0.5 + i * 0.3); }); });
        g.add(up(new THREE.Mesh(Cy(0.3, 0.9, H * 0.35, 6), neon(c, 2)), H * 1.2)); return g; }
      if (id === "hub") { g.add(up(body(Cy(w * 0.42, w * 0.5, H, 24), c), H / 2)); const r1 = ringM(w * 0.8, 0.3, 0xff4fd8, 1.8), r2 = ringM(w * 0.62, 0.2, c, 1.8); r1.position.y = H * 0.7; r2.position.y = H * 0.7; r1.rotation.x = Math.PI / 2; g.add(r1, r2); anim.push((t) => { r1.rotation.z = t * 0.8; r2.rotation.x = t * 0.9; }); return g; }
      return null;
    }

    // name sign + status beacon + hover ring
    function sign(text, color, w = 18) { const c = document.createElement("canvas"); c.width = 512; c.height = 96; const x = c.getContext("2d"); x.fillStyle = "rgba(6,3,28,.82)"; x.fillRect(0, 0, 512, 96); x.strokeStyle = hex(color); x.lineWidth = 4; x.strokeRect(2, 2, 508, 92);
      x.fillStyle = "#e6f3ff"; let size = 40; x.font = `bold ${size}px sans-serif`; while (x.measureText(text).width > 480 && size > 18) { size -= 2; x.font = `bold ${size}px sans-serif`; } x.textAlign = "center"; x.textBaseline = "middle"; x.fillText(text, 256, 50);
      const t = track(new THREE.CanvasTexture(c)); t.colorSpace = THREE.SRGBColorSpace; const s = new THREE.Sprite(track(new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false }))); s.scale.set(w, w * 96 / 512, 1); return s; }
    const beaconMats = Object.fromEntries(Object.entries(SCOL).map(([k, c]) => [k, track(new THREE.MeshStandardMaterial({ color: 0x101010, emissive: c, emissiveIntensity: k === "idle" || k === "disconnected" ? 0.8 : 2.4 }))]));
    const haloMat = track(new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.9, side: THREE.DoubleSide }));

    // districts
    const padMats = [];
    L.districts.forEach((d) => {
      const pad = new THREE.Mesh(track(new THREE.BoxGeometry(d.half * 2, 0.8, d.half * 2)), track(new THREE.MeshStandardMaterial({ color: 0x0c0a2c, emissive: d.color, emissiveIntensity: 0.12, metalness: 0.8, roughness: 0.3 }))); pad.position.set(d.x, 0.35, d.z); scene.add(pad); padMats.push(pad.material);
      const e = new THREE.LineSegments(track(new THREE.EdgesGeometry(pad.geometry)), track(new THREE.LineBasicMaterial({ color: d.color }))); e.position.copy(pad.position); scene.add(e);
      const s = sign(d.name.toUpperCase(), d.color, 64); s.position.set(d.x, 6, d.z + d.half + 4); scene.add(s);
    });
    // buildings
    L.districts.forEach((d) => d.ids.forEach((id) => {
      const a = byId[id], [x, z] = L.pos[id], r = hash(id), { w, top: H } = footprint(id);
      const grp = special(id, w, H, d.color) || archetype(id === "assistant" ? "dome" : ARCH[r % ARCH.length], w, H, d.color, id);
      grp.position.set(x, 0.75, z); grp.rotation.y = Math.atan2(-x, -z) * 0 + ((r >> 3) % 4) * 0; grp.userData = { bid: id, top: H, w };
      const beacon = new THREE.Mesh(geo("beacon", () => new THREE.SphereGeometry(1.3, 14, 10)), beaconMats.idle); beacon.position.y = H * 1.38 + 3; grp.add(beacon); beacons[id] = beacon;
      const sg = sign(a.name, d.color, id === "headquarters" ? 46 : 27); sg.position.y = H * 1.38 + (id === "headquarters" ? 12 : 9); grp.add(sg);
      const halo = new THREE.Mesh(geo(`halo${w}`, () => new THREE.RingGeometry(w * 0.85, w * 0.85 + 0.9, 40)), haloMat); halo.rotation.x = -Math.PI / 2; halo.position.y = 0.3; halo.visible = false; grp.add(halo); grp.userData.halo = halo;
      grp.traverse((o) => { if (o.isMesh && o !== beacon && o !== halo) { o.userData.bid = id; pickables.push(o); } }); beacon.userData.bid = id; pickables.push(beacon);
      scene.add(grp); bmap[id] = grp;
    }));
    // decorative traffic paths (the crude straight-box roads + ring torus that used to be drawn here are superseded by
    // citytown.js's lane-marked ring road, spokes, kerbs and crossings, added below once the sim graph exists)
    const paths = [];
    L.districts.filter((d) => d.id !== "central").forEach((d) => { const len = Math.hypot(d.x, d.z), ang = Math.atan2(d.x, d.z); void len;
      paths.push({ a: new THREE.Vector3(Math.sin(ang) * 70, 0.5, Math.cos(ang) * 70), b: new THREE.Vector3(d.x - Math.sin(ang) * (d.half + 2), 0.5, d.z - Math.cos(ang) * (d.half + 2)), ang }); });
    let traffic = null, tN = 0; const tdat = [], dummy = new THREE.Object3D(); let activity = 1;
    function buildTraffic(n) { if (traffic) { scene.remove(traffic); traffic.geometry.dispose(); traffic.material.dispose(); traffic = null; } tN = paths.length ? n : 0; tdat.length = 0; if (!tN) return; traffic = new THREE.InstancedMesh(new THREE.BoxGeometry(1.1, 0.6, 2.4), new THREE.MeshBasicMaterial({ color: 0xffffff }), tN); const col = new THREE.Color();
      for (let i = 0; i < tN; i++) { tdat.push({ p: paths[i % paths.length], f: Math.random(), dir: i % 2 ? 1 : -1, sp: 0.04 + Math.random() * 0.06 }); col.setHex([0x27d7ff, 0xff4fd8, 0xa066ff, 0xffd24d][i % 4]); traffic.setColorAt(i, col); } scene.add(traffic); }
    anim.push((t, dt) => { if (!traffic) return; tdat.forEach((d, i) => { d.f += d.dir * d.sp * dt * activity; if (d.f > 1) d.f = 0; if (d.f < 0) d.f = 1; dummy.position.lerpVectors(d.p.a, d.p.b, d.f); dummy.position.x += d.dir * 0.9 * Math.cos(d.p.ang); dummy.position.z -= d.dir * 0.9 * Math.sin(d.p.ang); dummy.rotation.y = d.p.ang + (d.dir > 0 ? 0 : Math.PI); dummy.updateMatrix(); traffic.setMatrixAt(i, dummy.matrix); }); traffic.instanceMatrix.needsUpdate = true; });
    // skyline + stars (decoration)
    let skyline = null; function buildSkyline(n) { if (skyline) { scene.remove(skyline); skyline.geometry.dispose(); skyline.material.dispose(); skyline = null; } if (!n) return; const g = new THREE.BoxGeometry(1, 1, 1); g.translate(0, 0.5, 0); skyline = new THREE.InstancedMesh(g, new THREE.MeshStandardMaterial({ color: 0x0b0828, emissive: 0xffffff, emissiveMap: winTex(0x8a5cff), emissiveIntensity: 0.55, metalness: 0.6, roughness: 0.4 }), n); const m = new THREE.Object3D();
      for (let i = 0; i < n; i++) { const a = Math.random() * 6.283, r = 270 + Math.random() * 150; m.position.set(Math.cos(a) * r, 0, Math.sin(a) * r); m.scale.set(8 + Math.random() * 14, 25 + Math.random() * 90, 8 + Math.random() * 14); m.rotation.y = Math.random(); m.updateMatrix(); skyline.setMatrixAt(i, m.matrix); } scene.add(skyline); }
    const sp = new Float32Array(500 * 3); for (let i = 0; i < 500; i++) { sp[i * 3] = (Math.random() - 0.5) * 1000; sp[i * 3 + 1] = 120 + Math.random() * 200; sp[i * 3 + 2] = (Math.random() - 0.5) * 1000; }
    const sg_ = track(new THREE.BufferGeometry()); sg_.setAttribute("position", new THREE.BufferAttribute(sp, 3)); const stars = new THREE.Points(sg_, track(new THREE.PointsMaterial({ color: 0xcbb8ff, size: 1.6, transparent: true, opacity: 0.8, depthWrite: false }))); scene.add(stars);

    // REAL data streams: from Headquarters to every building whose application is active or processing
    const hqPos = new THREE.Vector3(0, 40, 0); let streams = [], sLines = null, sPts = null;
    function buildStreams() { if (sLines) { scene.remove(sLines); sLines.geometry.dispose(); } if (sPts) { scene.remove(sPts); sPts.geometry.dispose(); } streams = [];
      Object.entries(status).forEach(([id, s]) => { if (id !== "headquarters" && bmap[id] && (s.status === "active" || s.status === "processing")) streams.push({ id, to: new THREE.Vector3(L.pos[id][0], bmap[id].userData.top * 1.38 + 3, L.pos[id][1]) }); });
      streams = streams.slice(0, 20); if (!streams.length) { sLines = sPts = null; return; }
      const lp = new Float32Array(streams.length * 6); streams.forEach((s, i) => { lp.set([hqPos.x, hqPos.y, hqPos.z, s.to.x, s.to.y, s.to.z], i * 6); });
      const lg = new THREE.BufferGeometry(); lg.setAttribute("position", new THREE.BufferAttribute(lp, 3)); sLines = new THREE.LineSegments(lg, new THREE.LineBasicMaterial({ color: 0x27d7ff, transparent: true, opacity: 0.35 })); scene.add(sLines);
      const pg = new THREE.BufferGeometry(); pg.setAttribute("position", new THREE.BufferAttribute(new Float32Array(streams.length * 5 * 3), 3)); sPts = new THREE.Points(pg, new THREE.PointsMaterial({ color: 0x9ff6ff, size: 2.2, transparent: true, opacity: 0.95, depthWrite: false, blending: THREE.AdditiveBlending })); sPts.frustumCulled = false; scene.add(sPts); }
    anim.push((t) => { if (!sPts) return; const a = sPts.geometry.attributes.position; streams.forEach((s, i) => { for (let k = 0; k < 5; k++) { const f = (t * 0.35 + k / 5 + i * 0.13) % 1, o = (i * 5 + k) * 3; a.array[o] = hqPos.x + (s.to.x - hqPos.x) * f; a.array[o + 1] = hqPos.y + (s.to.y - hqPos.y) * f; a.array[o + 2] = hqPos.z + (s.to.z - hqPos.z) * f; } }); a.needsUpdate = true; });

    // holographic billboard over Headquarters: real counts, honest wording
    const bc = document.createElement("canvas"); bc.width = 512; bc.height = 256; const btex = track(new THREE.CanvasTexture(bc)); btex.colorSpace = THREE.SRGBColorSpace;
    const bb = new THREE.Mesh(track(new THREE.PlaneGeometry(40, 20)), track(new THREE.MeshBasicMaterial({ map: btex, transparent: true, toneMapped: false, side: THREE.DoubleSide }))); bb.position.set(0, 124, 0); scene.add(bb); anim.push((t) => { bb.rotation.y = t * 0.25; bb.position.y = 124 + Math.sin(t) * 0.8; });
    function paintBoard() { const c = bc.getContext("2d"), n = (k) => Object.values(status).filter((s) => s.status === k).length; c.clearRect(0, 0, 512, 256); c.fillStyle = "rgba(4,2,26,.78)"; c.fillRect(0, 0, 512, 256); c.strokeStyle = "#27d7ff"; c.lineWidth = 5; c.strokeRect(3, 3, 506, 250);
      c.fillStyle = "#27d7ff"; c.font = "bold 44px monospace"; c.fillText("JARVIS CITY", 24, 64); c.font = "bold 30px monospace";
      [[`${apps.length} buildings`, "#cfe3ff"], [`${n("active") + n("processing")} active / processing`, "#2fe39b"], [`${n("warning") + n("failed")} need attention`, n("warning") + n("failed") ? "#ff5064" : "#7f93b0"], [`agents ${summary.agents_active ?? "–"}/${summary.agents ?? "–"} · modules ${summary.modules ?? "–"}`, "#cfe3ff"]].forEach(([t, col], i) => { c.fillStyle = col; c.fillText(t, 24, 118 + i * 44); }); btex.needsUpdate = true; }

    // day / night: the simulation's clock drives sky, fog, lights and how brightly the windows glow (cyberpunk palette at every hour)
    function applyDaylight(f) {
      if (Math.abs(f - skyF) > 0.02) { skyF = f; const c = sk.getContext("2d"), gr = c.createLinearGradient(0, 0, 0, 256); gr.addColorStop(0, mix("#04010f", "#16226e", f)); gr.addColorStop(0.5, mix("#1a0a40", "#5a34a8", f)); gr.addColorStop(0.85, mix("#3a1670", "#7a4ad0", f)); gr.addColorStop(1, mix("#0d2562", "#2f86d6", f)); c.fillStyle = gr; c.fillRect(0, 0, 4, 256); skyTex.needsUpdate = true; }
      env?.setLight(f); amb.intensity = 0.34 + 0.28 * f; hemi.intensity = 0.45 + 0.3 * f; lights.forEach((l) => { l.intensity = l.userData.base * (1.3 - 0.55 * f); });
      for (const [k, m] of cache) { if (k.startsWith("body")) m.emissiveIntensity = 0.75 + (1 - f) * 1.15; }
      ground.material.emissiveIntensity = 0.3 + (1 - f) * 0.3; stars.visible = false; renderer.toneMappingExposure = 1.15 + f * 0.08;
      if (ultra) { const ang = (0.15 + f * 0.7) * Math.PI; sun.position.set(Math.cos(ang) * 160, 60 + Math.sin(ang) * 160, 95); sun.intensity = 0.4 + f * 0.9; }
      kick();
    }

    // quality, size, loop
    let low = lowPower, W = 1, H_ = 1, raf = 0, running = false, last = 0, clock = 0, frames = [], tween = null, saved = null;
    function applyQuality() { low = lowPower; renderer.setPixelRatio(low ? 1 : Math.min(devicePixelRatio || 1, 1.75)); buildSkyline(0); buildTraffic(0); life?.setLow(low); env?.setLow(low); stars.visible = !low; lights.forEach((l, i) => { l.visible = !low || i === 0; }); resize(); }
    function resize() { const r = stage.getBoundingClientRect(); W = Math.max(200, r.width); H_ = Math.max(200, r.height); life?.resize(W, H_); renderer.setSize(W, H_, false); camera.aspect = W / H_; camera.updateProjectionMatrix(); kick(); }
    const ro = new ResizeObserver(resize); ro.observe(stage);
    const fly = (p, t, ms = 900, done) => { tween = { t0: performance.now(), ms: REDUCED ? 1 : ms, p0: camera.position.clone(), q0: controls.target.clone(), p1: p, q1: t, done }; kick(); };
    const camState = () => ({ p: camera.position.toArray(), t: controls.target.toArray() });
    const putCam = (s) => { camera.position.fromArray(s.p); controls.target.fromArray(s.t); controls.update(); kick(); };
    const home = () => fly(new THREE.Vector3(0, 118, 262), new THREE.Vector3(0, 30, 0), 1000);
    const flyDistrict = (id) => { const d = L.districts.find((x) => x.id === id); if (!d) return; if (id === "central") return fly(new THREE.Vector3(0, 150, 85), new THREE.Vector3(0, 6, 0)); const dir = new THREE.Vector3(d.x, 0, d.z).normalize(); fly(new THREE.Vector3(d.x, 0, d.z).add(dir.multiplyScalar(d.half * 1.25 + 28)).setY(d.half * 1.1 + 26), new THREE.Vector3(d.x, 8, d.z), 1000); };
    const flyBuilding = (id, done) => { const b = bmap[id]; if (!b) return done?.(); const p = new THREE.Vector3(b.position.x, 0, b.position.z), dir = p.lengthSq() > 1 ? p.clone().normalize() : new THREE.Vector3(0, 0, 1); fly(p.clone().add(dir.multiplyScalar(36)).setY(b.userData.top * 0.8 + 16), p.clone().setY(b.userData.top * 0.45), 750, done); };
    putCam({ p: [0, 118, 262], t: [0, 30, 0] }); try { const s = JSON.parse(sessionStorage.getItem("jarvis_jc_cam") || "null"); if (s) putCam(s); } catch { /* keep default */ }
    controls.addEventListener("change", kick); controls.addEventListener("start", () => { tween = null; controls.autoRotate = false; });
    controls.addEventListener("end", () => sessionStorage.setItem("jarvis_jc_cam", JSON.stringify(camState())));
    controls.addEventListener("change", () => { const t = controls.target, k = 230 / Math.max(230, Math.hypot(t.x, t.z)); if (k < 1) { t.x *= k; t.z *= k; } });

    function frame(ts) {
      raf = 0; if (!running || document.hidden) return; const rdt = Math.min(0.5, (ts - (last || ts)) / 1000), dt = Math.min(0.1, rdt);
      if (low && ts - last < 1000 / 30) { schedule(); return; } last = ts; clock += dt;
      if (tween) { const k = Math.min(1, (performance.now() - tween.t0) / tween.ms), e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2; camera.position.lerpVectors(tween.p0, tween.p1, e); controls.target.lerpVectors(tween.q0, tween.q1, e); if (k >= 1) { const f = tween.done; tween = null; f?.(); } }
      env?.update(REDUCED ? 0 : rdt); town?.update(dt); tasks?.update(); if (!REDUCED) { life?.update(rdt); } else if (life && Math.floor(clock * 2) !== Math.floor((clock - dt) * 2) && Math.floor(clock) % 3 === 0) life.update(0.02);
      if (!REDUCED) { anim.forEach((f) => f(clock, dt)); Object.entries(beacons).forEach(([id, b]) => { const s = stOf(id).status; const p = s === "active" || s === "processing" || s === "warning" || s === "failed" ? 1 + Math.sin(clock * (s === "failed" ? 9 : 3.2) + hash(id)) * 0.28 : 1; b.scale.setScalar(p); }); }
      controls.update(); renderer.render(scene, camera);
      frames.push(dt * 1000); if (frames.length > 120) { const avg = frames.reduce((a, b) => a + b, 0) / frames.length; frames = [];
        if (ultra && avg > 60 && !REDUCED) { cityCfg.quality = "high"; saveSettings(cityCfg); applyUltra(false); const qsel = settingsBox?.querySelector?.("#cs-quality"); if (qsel) qsel.value = "high"; toast({ title: "Ultra graphics turned off", body: `Frames took ${avg.toFixed(0)} ms with Ultra on here, so the city switched back to High to keep things smooth.` }, 9000); }
        else if (!low && !userLow && avg > 50 && !REDUCED) { lowPower = true; localStorage.setItem("jarvis_jc_low", "1"); syncLow(); applyQuality(); toast({ title: "City switched to low-power mode", body: `Frames took ${avg.toFixed(0)} ms here. Toggle it with the Low power button.` }, 8000); } }
      schedule();
    }
    function schedule() { if (!raf && running && !document.hidden) raf = requestAnimationFrame(frame); }
    function kick() { schedule(); }

    // picking, hover, click
    const ray = new THREE.Raycaster(), ptr = new THREE.Vector2(); let down = null, lastMove = 0;
    const pickHit = (ev) => { const r = canvas.getBoundingClientRect(); ptr.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1); ray.setFromCamera(ptr, camera); const hit = ray.intersectObjects(pickables, false)[0]; return hit || null; };
    const pick = (ev) => pickHit(ev)?.object.userData.bid || null;
    function hover(id, ev) { if (id !== hoveredId) { if (hoveredId && bmap[hoveredId] && hoveredId !== selected) bmap[hoveredId].userData.halo.visible = false; hoveredId = id; if (id) bmap[id].userData.halo.visible = true; canvas.style.cursor = id ? "pointer" : "grab"; }
      if (id && ev) { const a = byId[id], s = stOf(id); tip.hidden = false; tip.style.left = `${ev.offsetX + 14}px`; tip.style.top = `${ev.offsetY + 14}px`; set(tip, h("b", {}, a.name), h("div", { class: "muted" }, a.district_name), h("div", {}, h("span", { class: `jc-dot s-${s.status}` }), ` ${SLABEL[s.status]}${s.task ? " – " + s.task : ""}`), h("div", { class: "muted" }, "click to enter")); } else tip.hidden = true; kick(); }
    canvas.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    canvas.addEventListener("pointerup", (e) => { if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 6) { const nb = pickHit(e), nn = life?.pickNpc(e); if (nn && (!nb || nn.distance < nb.distance)) life.select(nn.npc.id); else if (nb) enterBuilding(nb.object.userData.bid); else if (life?.selected()) life.select(null); } down = null; });
    canvas.addEventListener("pointermove", (e) => { if (e.pointerType !== "mouse" || e.buttons || performance.now() - lastMove < 40) return; lastMove = performance.now(); const nb = pickHit(e), nn = life?.pickNpc(e); if (nn && (!nb || nn.distance < nb.distance)) { hover(null); tip.hidden = false; tip.style.left = `${e.offsetX + 14}px`; tip.style.top = `${e.offsetY + 14}px`; set(tip, h("b", {}, nn.npc.name), h("div", { class: "muted" }, nn.npc.title), h("div", {}, nn.npc.activity), h("div", { class: "muted" }, "click for details")); canvas.style.cursor = "pointer"; } else hover(nb ? nb.object.userData.bid : null, e); });
    canvas.addEventListener("pointerleave", () => hover(null));
    function enterBuilding(id) {
      if (entering) return; const a = byId[id]; entering = id; selected = id; saved = camState(); sessionStorage.setItem("jarvis_jc_cam", JSON.stringify(saved));
      bmap[id].userData.halo.visible = true; set(banner, h("span", { class: "muted" }, "ENTERING "), h("b", {}, a.name.toUpperCase())); banner.hidden = false; tip.hidden = true;
      flyBuilding(id, () => { enter(a.route); });
    }
    const onFs = () => setTimeout(resize, 80), onVis = () => (document.hidden ? stop() : start());
    document.addEventListener("fullscreenchange", onFs); document.addEventListener("visibilitychange", onVis);
    function start() { if (running) return; running = true; last = 0; audio.resume(); kick(); }
    function stop() { running = false; cancelAnimationFrame(raf); raf = 0; audio.pause(); }
    function returned() { entering = null; banner.hidden = true; if (selected && bmap[selected]) bmap[selected].userData.halo.visible = false; selected = null; tween = null; if (saved) putCam(saved); }
    const FP = footprints(L);
    env = createEnvironment({ THREE, scene, camera, controls, cfg: cityCfg, mobile: window.matchMedia("(max-width: 820px), (pointer: coarse)").matches });
    life = createCityLife({ THREE, scene, camera, controls, canvas, stage, L, apps, footprints: FP, pos: L.pos, cfg: cityCfg, setLight: applyDaylight,
      hooks: { onClock: (hr, ph) => { clockPill.textContent = `${String(Math.floor(hr)).padStart(2, "0")}:${String(Math.floor((hr % 1) * 60)).padStart(2, "0")} · ${ph}`; }, onSelect: () => kick() } });
    const tops = Object.fromEntries(Object.keys(FP).map((id) => [id, FP[id].top]));
    const bodyMats = () => [...cache.entries()].filter(([k]) => k.startsWith("body")).map(([, v]) => v);
    town = createTown({ THREE, scene, L, footprints: FP, pos: L.pos, graph: life.sim.graph, tops, padMats, bodyMats, groundMat: ground.material, mobile });
    town.apply(cityCfg.theme || "cyberpunk");
    civicTown = createCivicTown({ THREE, scene, civicMap: life.sim.civicMap });
    tasks = createCityTasks({ THREE, scene, life, cfg: cityCfg });
    applyQuality(); applyUltra(ultra); paintBoard(); stage.append(tip);
    canvas.jcApi = {
      ids: () => Object.keys(bmap), districts: () => L.districts.map((d) => d.id), selected: () => selected, running: () => running, entering: () => entering, status: (id) => stOf(id).status,
      beaconColor: (id) => beacons[id].material.emissive.getHex(), streams: () => streams.map((s) => s.id),
      camera: () => ({ x: camera.position.x, y: camera.position.y, z: camera.position.z, tx: controls.target.x, tz: controls.target.z, dist: camera.position.distanceTo(controls.target) }),
      env: env.api, town: town.api, civicTown: civicTown, tasks: tasks, stats: () => ({ calls: renderer.info.render.calls, triangles: renderer.info.render.triangles, low, pixelRatio: renderer.getPixelRatio(), traffic: life ? life.api.stats().cars : 0, tweening: !!tween, ultra, shadows: renderer.shadowMap.enabled, envMap: !!scene.environment }), life: life.api,
      npcClickable: (id) => { const sp = life.api.npcScreen(id); if (!sp) return null; const e = { clientX: sp.x, clientY: sp.y }, nb = pickHit(e), nn = life.pickNpc(e); return nn && nn.npc.id === id && (!nb || nn.distance < nb.distance) ? sp : null; },
      refresh: () => loadStatus(true), capture: () => { renderer.render(scene, camera); return canvas.toDataURL("image/png"); }, setCamera: (s) => putCam(s), camState,
      screenPos: (id) => { const r = canvas.getBoundingClientRect(), top = bmap[id].userData.top, b = bmap[id].position, v = new THREE.Vector3();
        for (const fy of [0.35, 0.55, 0.2, 0.75, 0.1]) for (const dx of [0, -3, 3, -5, 5]) { v.set(b.x + dx, top * fy, b.z); const q = v.clone().project(camera); if (q.z > 1 || Math.abs(q.x) > 0.97 || Math.abs(q.y) > 0.97) continue; ptr.set(q.x, q.y); ray.setFromCamera(ptr, camera); const hit = ray.intersectObjects(pickables, false)[0]; if (hit && hit.object.userData.bid === id) { const x = r.left + (q.x * 0.5 + 0.5) * r.width, y = r.top + (-q.y * 0.5 + 0.5) * r.height; if (document.elementFromPoint(x, y) === canvas) return { x, y }; } }
        return null; },
    };
    return { canvas, life, env, town, civicTown, tasks, resize, applyQuality, applyUltra, start, stop, home, flyDistrict, returned, onStatus: () => { { const bad = Object.values(status).filter((x) => x.status === "warning" || x.status === "failed").length; life.setFacts({ alert: bad > 0, alertCount: bad, agentsActive: summary.agents_active || 0 }); } Object.entries(beacons).forEach(([id, b]) => { b.material = beaconMats[stOf(id).status] || beaconMats.idle; }); buildStreams(); paintBoard(); activity = 0.5 + Math.min(1.5, Object.values(status).filter((s) => s.status === "active").length / 6); kick(); },
      dispose: () => { stop(); life?.dispose(); env?.dispose(); town?.dispose(); civicTown?.dispose(); tasks?.dispose(); audio.dispose(); ro.disconnect(); document.removeEventListener("fullscreenchange", onFs); document.removeEventListener("visibilitychange", onVis); controls.dispose();
        scene.traverse((o) => { o.geometry?.dispose?.(); const m = o.material; (Array.isArray(m) ? m : m ? [m] : []).forEach((x) => { x.map?.dispose?.(); x.emissiveMap?.dispose?.(); x.dispose?.(); }); }); disp.forEach((d) => d.dispose?.()); renderer.dispose(); renderer.forceContextLoss(); canvas.remove(); } };
  }
  if (gl) { try { scene3d = await buildScene(); } catch (e) { console.error("JARVIS City 3D failed", e); toast({ title: "3D city could not start", body: `${e.message}. Showing the building list instead.`, level: "warning" }, 9000); } }

  // ---- chrome ---------------------------------------------------------------------------------------------------------------------------
  const lowBtn = btn("", () => { lowPower = !lowPower; userLow = !lowPower; localStorage.setItem("jarvis_jc_low", lowPower ? "1" : "0"); syncLow(); scene3d?.applyQuality(); }, "sm");
  function syncLow() { lowBtn.textContent = lowPower ? "Low power: on" : "Low power: off"; } syncLow();
  // ---- City 2.0 settings, optional sound and cached dialogue (the settings panel only exists when the 3D city does)
  const onCityChange = (key) => { scene3d?.life.settingsChanged(key); if (key === "theme" || key === "reset") { scene3d?.town.apply(cityCfg.theme); scene3d?.civicTown.apply(cityCfg.theme); if (cityCfg.quality === "ultra") scene3d?.applyUltra(true); } if (key === "env" || key === "theme" || key === "reset") scene3d?.env.applyPreset(cityCfg.env); if (key.startsWith("fx.") || key === "reset") scene3d?.env.applyFlags(); if (key === "sound.on" || key === "reset") applyAudio(); if (key === "quality" || key === "reset") scene3d?.applyUltra(cityCfg.quality === "ultra"); };
  function applyAudio() { if (!scene3d) return; if (cityCfg.sound.on) audio.enable(() => scene3d.life.api.audioState(), cityCfg).catch((e) => toast({ title: "Sound could not start", body: e.message, level: "warning" })); else audio.disable(); }
  async function loadDialogue() { try { const r = await get("/api/city/dialogue"); const n = scene3d?.life.addDialogue(r.conversations); aiNote.textContent = r.conversations.length ? `${r.conversations.length} AI-written conversations cached (${r.updated ? "last " + new Date(r.updated * 1000).toLocaleDateString() : ""}).` : "No AI-written dialogue cached yet."; return n; } catch { return 0; } }
  const aiNote = h("small", { class: "muted" }, "");
  async function generateDialogue() { const r = await post("/api/city/dialogue/generate", {}); if (r.started) setTimeout(loadDialogue, 25000); return r.message; }
  const settingsBox = h("div", { class: "jc-settings-wrap", hidden: true }, scene3d ? settingsPanel(cityCfg, onCityChange, { generate: generateDialogue, aiStatus: () => "" }) : null, aiNote);
  const bar = h("div", { class: "jc-bar" }, btn("⟲ Reset camera", () => scene3d?.home(), "sm"),
    ...L.districts.map((d) => h("button", { class: "btn sm jc-chip", style: { "--c": hex(d.color) }, onclick: () => scene3d?.flyDistrict(d.id) }, d.name.replace(" District", ""))),
    btn("⛶ Full screen", () => (document.fullscreenElement ? document.exitFullscreen() : stage.requestFullscreen?.().catch(() => toast({ title: "Full screen was refused by the browser", level: "warning" }))), "sm"),
    scene3d ? lowBtn : null, scene3d ? btn("⚙ City settings", () => { settingsBox.hidden = !settingsBox.hidden; }, "sm") : null, btn(scene3d || !gl ? "List only" : "3D view", () => { localStorage.setItem("jarvis_jc_list", scene3d ? "1" : "0"); location.reload(); }, "sm"));
  stage.append(banner, hud, bar, settingsBox);
  if (scene3d) { loadDialogue(); }
  set(hud, h("div", { class: "jc-title" }, h("b", {}, "JARVIS CITY"), h("span", { class: "muted" }, "every building is an application – click one to enter; click a person to see what they are doing")), h("div", { class: "row wrap" }, live, scene3d ? clockPill : null),
    scene3d ? null : pill("3D unavailable here – every building is listed below", "warn"));
  const legend = h("div", { class: "jc-legend muted" }, "Building beacons, glow and the data streams from Headquarters follow each application's real status (green active · amber processing/warning · red failed · violet paused · blue idle · grey disconnected). The people, their conversations, cars, building screens, hologram ads and the skyline are an environmental simulation (decoration): NPC dialogue is text only and never runs anything.");
  root.classList.add("jc-root");
  if (scene3d) root.append(stage, legend, h("details", { class: "jc-details" }, h("summary", {}, "All buildings"), listBox)); else root.append(h("div", { class: "jc-stage jc-flat" }, hud, bar), legend, listBox);
  const assistant = createCityAssistant(root);
  drawList(); await loadStatus(true);
  scene3d?.start(); scene3d?.resize();
  const poll = poller(() => { if (!document.hidden) loadStatus(); }, 6000); poll.start();
  return lifecycle(() => { poll.stop(); scene3d?.dispose(); assistant.dispose(); root.classList.remove("jc-root"); },
    { onShow: () => { poll.start(); scene3d?.returned(); scene3d?.start(); scene3d?.resize(); }, onHide: () => { poll.stop(); scene3d?.stop(); } });
}
