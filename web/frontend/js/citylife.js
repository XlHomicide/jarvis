// City life renderer – draws the simulation from citysim.js inside the existing JARVIS City scene: instanced 3D miniature people with animated poses,
// speech/thought bubbles, props, traffic lights, cars, animated building screens, hologram ads, the NPC info panel, selection and the event feed.
// It reads the scene objects it needs from jarvis3d.js and never changes what a building does.
import { CELL } from "./citylayout.js";
import { createSim, daylight, phaseOf } from "./citysim.js";
import { h } from "./ui.js";

const SCALE = 1.7;
const hex = (n) => "#" + n.toString(16).padStart(6, "0");
const HERO = { hub: "command", devstudio: "code", evolution: "code", intel: "graph", automation: "pipeline", trading: "market", operations: "ops" };
const ADS = [["JARVIS CITY", "ONE CITY · ONE THEME", "#27d7ff"], ["AGENT NETWORK", "SIX SPECIALISTS ONLINE", "#ff4fd8"], ["NEXUS EXCHANGE", "MARKETS NEVER SLEEP", "#ffb02e"], ["SECURE · PRIVATE · LOCAL", "YOUR DATA STAYS HOME", "#58f0c8"], ["BUILD THE FUTURE", "SELF-DEVELOPMENT CENTRE", "#a066ff"]];

export function createCityLife({ THREE, scene, camera, controls, canvas, stage, L, apps, footprints, pos, cfg, setLight, hooks = {} }) {
  const names = Object.fromEntries(apps.map((a) => [a.id, a.name])), districtOf = Object.fromEntries(apps.map((a) => [a.id, a.district]));
  const sim = createSim({ districts: L.districts, pos, footprints, names, districtOf, config: cfg, cell: CELL });
  const disp = []; const track = (o) => { disp.push(o); return o; };
  let low = false, W = 1, Hh = 1, follow = null, selected = null, lastLight = -1, frameN = 0, screenIdx = 0, clock = 0;
  const eff = () => ({ pop: low ? Math.min(cfg.population, 30) : cfg.population, screens: cfg.fx.screens && !low, ads: cfg.fx.ads && !low, maxBubbles: low ? Math.min(3, cfg.maxBubbles) : cfg.maxBubbles });
  sim.cfg.maxBubbles = eff().maxBubbles;
  const root = new THREE.Group(); scene.add(root);
  const PAD = 0.75;       // district pads are raised: people and props stand on them, on the street level elsewhere
  const groundY = (x, z) => { for (const d of L.districts) if (Math.abs(x - d.x) < d.half && Math.abs(z - d.z) < d.half) return PAD; return 0.12; };
  const M = (c, o = {}) => track(new THREE.MeshStandardMaterial({ color: c, roughness: 0.55, metalness: 0.25, ...o })), B = (c) => track(new THREE.MeshBasicMaterial({ color: c }));
  const m4 = new THREE.Matrix4(), m5 = new THREE.Matrix4(), q = new THREE.Quaternion(), v3 = new THREE.Vector3(), one = new THREE.Vector3(1, 1, 1), zero = new THREE.Matrix4().makeScale(0, 0, 0), col = new THREE.Color();

  // ------------------------------------------------------------------ static props from the simulation's own spots (so people sit where furniture really is)
  const g = sim.graph;
  function statics() {
    const desks = [], mons = [], chairs = [], crates = [], panels = [], pads = [], benches = [];
    const place = (arr, x, y, z, ry, sx = 1, sy = 1, sz = 1) => { m4.compose(v3.set(x, y + groundY(x, z), z), q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), ry), new THREE.Vector3(sx, sy, sz)); arr.push(m4.clone()); };
    for (const [id, sp] of Object.entries(g.spots)) {
      for (const d of sp.desks) { const dx = Math.sin(d.ry), dz = Math.cos(d.ry); place(desks, d.x + dx * 0.95, 0.8, d.z + dz * 0.95, d.ry, 1.5, 0.1, 0.75); place(mons, d.x + dx * 1.05, 1.18, d.z + dz * 1.05, d.ry, 0.62, 0.38, 0.05); place(chairs, d.x - dx * 0.1, 0.42, d.z - dz * 0.1, d.ry, 0.5, 0.1, 0.5); }
      const t = sp.tool; place(crates, t.x + Math.sin(t.ry) * 0.9, 0.4, t.z + Math.cos(t.ry) * 0.9, t.ry, 1.0, 0.8, 0.6);
      const s = sp.stand; place(panels, s.x + Math.sin(s.ry) * 1.1, 1.5, s.z + Math.cos(s.ry) * 1.1, s.ry, 1.6, 1.1, 0.05);
    }
    for (const b of g.benches) { place(benches, b.x, 0.25, b.z, b.ry, 1.7, 0.16, 0.55); place(benches, b.x - Math.sin(b.ry) * 0.3, 0.6, b.z - Math.cos(b.ry) * 0.3, b.ry, 1.7, 0.5, 0.08); }
    for (const [k, n] of Object.entries(g.meetSpots)) place(pads, g.nodes[n].x, 0.08, g.nodes[n].z, 0, 4.4, 0.05, 4.4);
    const inst = (geo, mat, list) => { const m = new THREE.InstancedMesh(geo, mat, list.length); list.forEach((x, i) => m.setMatrixAt(i, x)); m.instanceMatrix.needsUpdate = true; m.frustumCulled = false; root.add(m); return m; };
    const box = track(new THREE.BoxGeometry(1, 1, 1)), cyl = track(new THREE.CylinderGeometry(0.5, 0.5, 1, 20));
    inst(box, M(0x1b2150, { emissive: 0x1030a0, emissiveIntensity: 0.4 }), desks); const monitors = inst(box, B(0x27d7ff), mons); inst(box, M(0x2a2a50), chairs); inst(box, M(0xff8a2e, { emissive: 0xff5a00, emissiveIntensity: 0.5 }), crates);
    const holo = inst(box, track(new THREE.MeshBasicMaterial({ color: 0x58f0c8, transparent: true, opacity: 0.55 })), panels); inst(box, M(0x2a2f6a), benches);
    inst(cyl, track(new THREE.MeshBasicMaterial({ color: 0xa066ff, transparent: true, opacity: 0.25 })), pads);
    return { monitors, holo };
  }
  const props = statics();

  // ------------------------------------------------------------------ characters (instanced: one mesh per body part, shared by every person)
  const MAXN = 150;
  const parts = {}; const geo = {
    leg: track(new THREE.BoxGeometry(0.3, 0.75, 0.32).translate(0, -0.375, 0)), arm: track(new THREE.BoxGeometry(0.2, 0.7, 0.22).translate(0, -0.35, 0)), torso: track(new THREE.BoxGeometry(0.72, 0.78, 0.42)),
    head: track(new THREE.SphereGeometry(0.28, 10, 8)), hair: track(new THREE.SphereGeometry(0.31, 10, 6, 0, Math.PI * 2, 0, Math.PI / 2)), shadow: track(new THREE.CircleGeometry(0.6, 12).rotateX(-Math.PI / 2)) };
  const cmat = (o = {}) => track(new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.6, metalness: 0.05, ...o }));
  const mats = { leg: cmat(), arm: cmat({ emissive: 0x0a1840, emissiveIntensity: 0.5 }), torso: cmat({ emissive: 0x0a1840, emissiveIntensity: 0.6 }), head: cmat(), hair: cmat(), shadow: track(new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.38, depthWrite: false })) };
  for (const k of Object.keys(geo)) { const m = new THREE.InstancedMesh(geo[k], mats[k], MAXN * (k === "leg" || k === "arm" ? 2 : 1)); m.count = 0; m.frustumCulled = false; if (k !== "shadow") m.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(m.instanceMatrix.count * 3).fill(1), 3); root.add(m); parts[k] = m; }
  function paintOutfits() {
    const n = sim.npcs.length; for (const k of Object.keys(parts)) parts[k].count = (k === "leg" || k === "arm" ? 2 : 1) * n;
    sim.npcs.forEach((p, i) => { const o = p.outfit, set = (m, idx, c) => { col.setHex(c); m.setColorAt(idx, col); };
      set(parts.torso, i, o.shirt); set(parts.head, i, o.skin); set(parts.hair, i, o.hair); set(parts.leg, i * 2, o.pants); set(parts.leg, i * 2 + 1, o.pants); set(parts.arm, i * 2, o.shirt); set(parts.arm, i * 2 + 1, o.shirt); });
    for (const k of Object.keys(parts)) if (parts[k].instanceColor) parts[k].instanceColor.needsUpdate = true;
  }
  paintOutfits();
  const Y = new THREE.Vector3(0, 1, 0), hidden = new Set();
  function pose(p) {
    const ph = p.phase, a = { legL: 0, legR: 0, armL: 0, armR: 0, head: 0, lean: 0, drop: 0, bob: 0, yaw: 0 };
    switch (p.pose) {
      case "walk": { const s = Math.sin(ph); a.legL = s * 0.85; a.legR = -s * 0.85; a.armL = -s * 0.7; a.armR = s * 0.7; a.bob = Math.abs(Math.cos(ph)) * 0.07; break; }
      case "sit": a.legL = a.legR = -1.45; a.drop = 0.42; a.armL = a.armR = -0.3; break;
      case "type": { a.legL = a.legR = -1.45; a.drop = 0.42; a.armL = -1.25 + Math.sin(ph * 2.4) * 0.12; a.armR = -1.25 + Math.sin(ph * 2.4 + 1.6) * 0.12; a.head = -0.12; break; }
      case "talk": a.armR = -0.55 + Math.sin(ph * 0.9) * 0.55; a.armL = Math.sin(ph * 0.5) * 0.15; a.head = Math.sin(ph * 0.8) * 0.12; a.yaw = Math.sin(ph * 0.4) * 0.12; break;
      case "listen": a.head = Math.sin(ph * 0.45) * 0.1; a.armL = a.armR = 0.05; break;
      case "display": a.armR = -1.35; a.armL = 0.1; a.head = -0.2; break;
      case "operate": a.lean = 0.2; a.armL = -1.0 + Math.sin(ph * 1.6) * 0.35; a.armR = -1.0 - Math.sin(ph * 1.6) * 0.35; break;
      case "meet": a.armR = Math.sin(ph * 0.6) > 0.6 ? -0.9 : 0.05; a.head = Math.sin(ph * 0.35) * 0.15; break;
      default: a.armL = Math.sin(ph * 0.25) * 0.05; a.armR = -Math.sin(ph * 0.25) * 0.05; a.bob = Math.sin(ph * 0.3) * 0.015;
    }
    return a;
  }
  const rootM = new THREE.Matrix4(), loc = new THREE.Matrix4(), out = new THREE.Matrix4(), qa = new THREE.Quaternion(), pv = new THREE.Vector3(), sv = new THREE.Vector3();
  function setPart(mesh, idx, px, py, pz, rx) { loc.makeRotationX(rx); loc.setPosition(px, py, pz); out.multiplyMatrices(rootM, loc); mesh.setMatrixAt(idx, out); }
  function updateChars(dt, far) {
    const list = sim.npcs; const lod = far ? 0 : 1;
    parts.leg.visible = parts.arm.visible = !far;
    for (let i = 0; i < list.length; i++) {
      const p = list[i], vis = cfg.fx.pedestrians && p.present && !p.inside && p.alpha > 0.03;
      if (!vis) { if (!hidden.has(i)) { hidden.add(i); for (const [k, mesh] of Object.entries(parts)) { if (k === "leg" || k === "arm") { mesh.setMatrixAt(i * 2, zero); mesh.setMatrixAt(i * 2 + 1, zero); } else mesh.setMatrixAt(i, zero); } } continue; }
      hidden.delete(i); const s = SCALE * p.outfit.scale * (0.35 + 0.65 * p.alpha), a = pose(p), gy = groundY(p.x, p.z); p._y = p._y === undefined ? gy : p._y + (gy - p._y) * Math.min(1, 10 * dt);
      rootM.compose(pv.set(p.x, p._y + a.bob, p.z), qa.setFromAxisAngle(Y, p.heading + a.yaw), sv.set(s, s, s));
      if (a.lean) { m5.makeRotationX(a.lean); rootM.multiply(m5); }
      const hip = 0.75 - a.drop;
      setPart(parts.torso, i, 0, hip + 0.39, 0, 0); setPart(parts.head, i, 0, hip + 1.03, 0.02, a.head); setPart(parts.hair, i, 0, hip + 1.07, 0.02, a.head);
      if (lod) { setPart(parts.leg, i * 2, -0.17, hip, 0, a.legL); setPart(parts.leg, i * 2 + 1, 0.17, hip, 0, a.legR); setPart(parts.arm, i * 2, -0.46, hip + 0.72, 0, a.armL); setPart(parts.arm, i * 2 + 1, 0.46, hip + 0.72, 0, a.armR); }
      m4.compose(pv.set(p.x, p._y + 0.04, p.z), qa.setFromAxisAngle(Y, 0), sv.set(s, 1, s)); parts.shadow.setMatrixAt(i, m4);
    }
    for (const mesh of Object.values(parts)) mesh.instanceMatrix.needsUpdate = true;
  }

  // ------------------------------------------------------------------ traffic: ring-road cars and spoke cars that obey the lights
  const RING_R = 70, cars = []; const carGeo = { body: track(new THREE.BoxGeometry(1.15, 0.55, 2.5)), cab: track(new THREE.BoxGeometry(0.95, 0.42, 1.2)), lamp: track(new THREE.BoxGeometry(0.95, 0.14, 0.12)) };
  const carMat = { body: M(0xffffff, { roughness: 0.3, metalness: 0.7 }), cab: M(0x0a1230, { emissive: 0x2255aa, emissiveIntensity: 0.5 }), lamp: track(new THREE.MeshBasicMaterial({ color: 0xfff2b0 })) };
  const CAR_MAX = 52; const carMesh = {}; for (const k of Object.keys(carGeo)) { const m = new THREE.InstancedMesh(carGeo[k], carMat[k], CAR_MAX); m.count = 0; m.frustumCulled = false; if (k === "body") m.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(CAR_MAX * 3).fill(1), 3); root.add(m); carMesh[k] = m; }
  const spokes = L.districts.filter((d) => d.id !== "central").map((d, si) => ({ si, ang: Math.atan2(d.z, d.x), dist: Math.hypot(d.x, d.z), half: d.half }));
  function buildCars() {
    cars.length = 0; const n = cfg.fx.vehicles ? Math.round((cfg.traffic / 100) * (low ? 20 : CAR_MAX)) : 0; const palette = [0x27d7ff, 0xff4fd8, 0xa066ff, 0xffd24d, 0x3d8bff, 0xffffff];
    for (let i = 0; i < n; i++) { const c = { kind: i % 2 ? "ring" : "spoke", color: palette[i % palette.length], speed: 7 + Math.random() * 4, dir: i % 4 < 2 ? 1 : -1, s: Math.random() }; if (c.kind === "ring") c.theta = Math.random() * Math.PI * 2; else { c.sp = spokes[i % Math.max(1, spokes.length)]; c.r0 = 62; c.r1 = c.sp ? c.sp.dist - c.sp.half - 4 : 100; c.r = c.r0 + Math.random() * (c.r1 - c.r0); } cars.push(c); }
    carMesh.body.count = carMesh.cab.count = carMesh.lamp.count = cars.length; cars.forEach((c, i) => { col.setHex(c.color); carMesh.body.setColorAt(i, col); }); if (carMesh.body.instanceColor) carMesh.body.instanceColor.needsUpdate = true;
  }
  const angDiff = (a, b) => { let d = a - b; while (d > Math.PI) d -= 2 * Math.PI; while (d < -Math.PI) d += 2 * Math.PI; return d; };
  let carsMoving = 0, carsHeld = 0;
  function updateCars(dt) {
    carsMoving = carsHeld = 0;
    for (let i = 0; i < cars.length; i++) {
      const c = cars[i]; let x, z, hd, held = false;
      if (c.kind === "ring") {
        const lane = c.dir > 0 ? RING_R + 1.4 : RING_R - 1.4; const next = c.theta + c.dir * 0.12;
        for (const sp of spokes) { const st = sim.lightState(sp.si), ahead = angDiff(sp.ang, c.theta) * c.dir; if (cfg.fx.lights && st !== "green" && ahead > 0.012 && ahead < 0.075) held = true; }
        if (!held) c.theta += c.dir * (c.speed / lane) * dt; x = Math.cos(c.theta) * lane; z = Math.sin(c.theta) * lane; hd = Math.atan2(-Math.sin(c.theta) * c.dir, Math.cos(c.theta) * c.dir);
      } else {
        const sp = c.sp; if (!sp) continue; const st = sim.lightState(sp.si), crossing = c.dir > 0 ? c.r > RING_R - 7 && c.r < RING_R - 1 : c.r < RING_R + 7 && c.r > RING_R + 1;
        if (cfg.fx.lights && crossing && st !== "red") held = true;                          // the ring road has the green: spoke traffic waits
        if (!held) { c.r += c.dir * c.speed * dt; if (c.r > c.r1) { c.r = c.r1; c.dir = -1; } if (c.r < c.r0) { c.r = c.r0; c.dir = 1; } }
        const off = c.dir > 0 ? 1.3 : -1.3, ca = Math.cos(sp.ang), sa = Math.sin(sp.ang); x = ca * c.r - sa * off; z = sa * c.r + ca * off; hd = Math.atan2(sa * c.dir, ca * c.dir);
      }
      held ? carsHeld++ : carsMoving++;
      c.y = c.y === undefined ? groundY(x, z) : c.y + (groundY(x, z) - c.y) * Math.min(1, 6 * dt); const k = i; rootM.compose(pv.set(x, c.y + 0.35, z), qa.setFromAxisAngle(Y, hd), one); carMesh.body.setMatrixAt(k, rootM); loc.makeTranslation(0, 0.45, -0.15); out.multiplyMatrices(rootM, loc); carMesh.cab.setMatrixAt(k, out); loc.makeTranslation(0, 0.05, 1.2); out.multiplyMatrices(rootM, loc); carMesh.lamp.setMatrixAt(k, out);
    }
    for (const m of Object.values(carMesh)) m.instanceMatrix.needsUpdate = true;
  }

  // ------------------------------------------------------------------ traffic lights (posts at each junction of a spoke and the ring road)
  const lampsMat = []; const lightsGroup = new THREE.Group(); root.add(lightsGroup);
  spokes.forEach((sp) => { const ca = Math.cos(sp.ang), sa = Math.sin(sp.ang), r = { red: M(0x220000, { emissive: 0xff2030, emissiveIntensity: 0.1 }), amb: M(0x221800, { emissive: 0xffb02e, emissiveIntensity: 0.1 }), grn: M(0x002210, { emissive: 0x2fe39b, emissiveIntensity: 0.1 }) }; lampsMat.push({ sp, ...r });
    for (const side of [-1, 1]) { const px = ca * (RING_R + 6) - sa * 5.5 * side, pz = sa * (RING_R + 6) + ca * 5.5 * side; const gy = groundY(px, pz), pole = new THREE.Mesh(track(new THREE.CylinderGeometry(0.12, 0.14, 4.6, 6)), M(0x1a1a3a)); pole.position.set(px, gy + 2.3, pz); lightsGroup.add(pole);
      [[r.red, 4.2], [r.amb, 3.6], [r.grn, 3.0]].forEach(([mat, y]) => { const s = new THREE.Mesh(track(new THREE.SphereGeometry(0.28, 10, 8)), mat); s.position.set(px, gy + y, pz); lightsGroup.add(s); }); } });
  function paintLights() { for (const l of lampsMat) { const st = sim.lightState(l.sp.si), on = cfg.fx.lights; l.red.emissiveIntensity = on && st === "red" ? 2.6 : 0.08; l.amb.emissiveIntensity = on && st === "amber" ? 2.6 : 0.08; l.grn.emissiveIntensity = on && st === "green" ? 2.6 : 0.08; } lightsGroup.visible = cfg.fx.lights; }

  // ------------------------------------------------------------------ animated screens + hologram ads + occupancy lamps
  const screens = []; const tex = (w, hh) => { const c = document.createElement("canvas"); c.width = w; c.height = hh; const t = track(new THREE.CanvasTexture(c)); t.colorSpace = THREE.SRGBColorSpace; return { c, t, x: c.getContext("2d") }; };
  for (const [id, kind] of Object.entries(HERO)) { const d = g.doors[id]; if (!d) continue; const fp = footprints[id], T = tex(256, 128), m = new THREE.Mesh(track(new THREE.PlaneGeometry(8, 4)), track(new THREE.MeshBasicMaterial({ map: T.t, transparent: true, toneMapped: false })));
    m.position.set(pos[id][0] + d.nx * (fp.w / 2 + 0.15), PAD + Math.min(fp.top * 0.6, 14), pos[id][1] + d.nz * (fp.w / 2 + 0.15)); m.rotation.y = Math.atan2(d.nx, d.nz); root.add(m); screens.push({ id, kind, T, m, p: Math.random() * 10, data: Array.from({ length: 24 }, () => Math.random()) }); }
  function drawScreen(s, t) {
    const { x, c } = s.T, f = sim.state.facts; x.fillStyle = "#04061c"; x.fillRect(0, 0, c.width, c.height); x.strokeStyle = "#27d7ff"; x.lineWidth = 3; x.strokeRect(1, 1, c.width - 2, c.height - 2); x.font = "bold 14px monospace"; x.fillStyle = "#27d7ff"; x.fillText((names[s.id] || s.id).toUpperCase().slice(0, 26), 8, 18); x.font = "9px monospace"; x.fillStyle = "#7f93b0"; x.fillText(s.kind === "command" || s.kind === "ops" ? "LIVE COUNTS · FEED" : "SIMULATED DISPLAY", 8, 122);
    if (s.kind === "command" || s.kind === "ops") { x.font = "bold 13px monospace"; const rows = [[`agents active`, f.agentsActive ?? "–"], [`alerts`, f.alertCount ?? 0], [`people on site`, sim.stats().present], [`events today`, sim.state.stats.events]]; rows.forEach(([a, b], i) => { x.fillStyle = "#cfe3ff"; x.fillText(a, 10, 42 + i * 17); x.fillStyle = a === "alerts" && b > 0 ? "#ff5064" : "#2fe39b"; x.textAlign = "right"; x.fillText(String(b), 246, 42 + i * 17); x.textAlign = "left"; }); if (Math.floor(t * 2) % 2) { x.fillStyle = "#27d7ff"; x.fillRect(10, 108, 8, 2); } }
    else if (s.kind === "code") { x.font = "10px monospace"; const toks = ["const", "await", "return", "if (ok)", "build()", "agent.run", "tests: pass", "git push", "deploy", "refactor", "// fix", "import"]; for (let i = 0; i < 8; i++) { const k = (Math.floor(t * 2) + i * 7) % toks.length; x.fillStyle = ["#a066ff", "#58f0c8", "#ffb02e", "#27d7ff"][(k + i) % 4]; x.fillText(`${String(((Math.floor(t * 2) + i) % 90) + 10).padStart(2, "0")}  ${toks[k]} ${toks[(k * 3 + i) % toks.length]}`, 10, 36 + i * 11); } }
    else if (s.kind === "graph") { s.data.push(Math.min(1, Math.max(0, s.data[s.data.length - 1] + (Math.random() - 0.5) * 0.3))); s.data.shift(); x.strokeStyle = "#58f0c8"; x.lineWidth = 2; x.beginPath(); s.data.forEach((v, i) => { const px = 10 + (i / (s.data.length - 1)) * 236, py = 108 - v * 68; i ? x.lineTo(px, py) : x.moveTo(px, py); }); x.stroke(); x.fillStyle = "#ff4fd8"; const lv = s.data[s.data.length - 1]; x.beginPath(); x.arc(246, 108 - lv * 68, 3, 0, 7); x.fill(); }
    else if (s.kind === "market") { s.data.push(Math.min(1, Math.max(0, s.data[s.data.length - 1] + (Math.random() - 0.5) * 0.35))); s.data.shift(); s.data.forEach((v, i) => { const up = i && v >= s.data[i - 1]; x.fillStyle = up ? "#2fe39b" : "#ff5064"; x.fillRect(10 + i * 9.8, 108 - v * 66, 7, v * 66); }); }
    else { for (let i = 0; i < 4; i++) { const bx = 12 + i * 60; x.strokeStyle = "#a066ff"; x.strokeRect(bx, 50, 44, 30); x.fillStyle = "#27d7ff"; x.fillText(["IN", "FILTER", "RUN", "OUT"][i], bx + 8, 69); if (i < 3) { x.fillStyle = "#58f0c8"; x.fillRect(bx + 44, 64, 16, 2); const px = bx + 44 + ((t * 20 + i * 5) % 16); x.fillRect(px, 62, 4, 6); } } }
    s.T.t.needsUpdate = true;
  }
  const ads = []; if (true) { const centres = [[0, -92], [-84, 40], [84, 40], [0, 112]]; centres.forEach(([x, z], i) => { const T = tex(512, 192), m = new THREE.Mesh(track(new THREE.PlaneGeometry(26, 9.75)), track(new THREE.MeshBasicMaterial({ map: T.t, transparent: true, opacity: 0.85, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide, toneMapped: false }))); m.position.set(x, 38, z); root.add(m); ads.push({ m, T, i, last: -1 }); }); }
  function drawAd(a, t) { const [t1, t2, c] = ADS[(Math.floor(t / 7) + a.i) % ADS.length]; if (a.last === t1) return; a.last = t1; const { x, c: cv } = a.T; x.clearRect(0, 0, cv.width, cv.height); x.strokeStyle = c; x.lineWidth = 5; x.strokeRect(4, 4, cv.width - 8, cv.height - 8); x.fillStyle = c; x.font = "bold 50px sans-serif"; x.textAlign = "center"; x.fillText(t1, 256, 92); x.font = "28px sans-serif"; x.fillStyle = "#cfe3ff"; x.fillText(t2, 256, 140); x.font = "16px monospace"; x.fillStyle = "#7f93b0"; x.fillText("HOLOGRAPHIC AD · DECORATION", 256, 175); a.T.t.needsUpdate = true; }
  const lamps = new THREE.InstancedMesh(track(new THREE.BoxGeometry(1.8, 0.35, 0.3)), track(new THREE.MeshBasicMaterial({ color: 0xffffff })), Object.keys(g.doors).length); lamps.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(lamps.count * 3).fill(0.2), 3); root.add(lamps); lamps.frustumCulled = false;
  const doorIds = Object.keys(g.doors); doorIds.forEach((id, i) => { const d = g.doors[id]; m4.compose(pv.set(d.x + d.nx * 0.3, PAD + 4.3, d.z + d.nz * 0.3), qa.setFromAxisAngle(Y, Math.atan2(d.nx, d.nz)), one); lamps.setMatrixAt(i, m4); });
  function paintLamps() { const work = {}; for (const p of sim.npcs) if (p.present && p.cur && (p.cur.id || p.work)) { const id = p.cur.id || p.work; if (p.inside || p.state === "working") work[id] = (work[id] || 0) + 1; } doorIds.forEach((id, i) => { const lvl = 0.12 + Math.min(1, (work[id] || 0) / 3) * 0.88; const dc = L.districts.find((d) => d.ids.includes(id))?.color || 0x27d7ff; col.setHex(dc).multiplyScalar(lvl); lamps.setColorAt(i, col); }); lamps.instanceColor.needsUpdate = true; }

  // ------------------------------------------------------------------ speech / thought bubbles (HTML overlay, limited, following their NPC)
  const bubbleBox = h("div", { class: "jc-bubbles", "aria-hidden": "true" }); stage.append(bubbleBox);
  const live = new Map(), pool = []; const proj = new THREE.Vector3();
  const bubbleEl = () => pool.pop() || h("div", { class: "jc-bubble" });
  function updateBubbles(far, dist) {
    const E = eff(); const wantAll = cfg.bubbles && cfg.fx.pedestrians ? sim.activeBubbles().filter((b) => b.kind === "speech" || cfg.thoughts) : [];
    const items = []; for (const b of wantAll) { const n = sim.state.byId[b.npc]; if (!n || !n.present || n.inside || n.alpha < 0.5) continue; proj.set(n.x, (n._y ?? PAD) + 2.6 * SCALE * n.outfit.scale + (n.pose === "sit" || n.pose === "type" ? -0.6 : 0.2), n.z); const d = camera.position.distanceTo(proj); if (d > 200 && n.id !== selected) continue; proj.project(camera); if (proj.z > 1 || Math.abs(proj.x) > 1.05 || Math.abs(proj.y) > 1.05) continue; items.push({ b, n, d: n.id === selected ? -1 : d, x: (proj.x * 0.5 + 0.5) * W, y: (-proj.y * 0.5 + 0.5) * Hh }); }
    items.sort((a, c) => a.d - c.d); const keep = new Set(items.slice(0, E.maxBubbles).map((i) => i.b));
    for (const [b, el] of live) if (!keep.has(b)) { el.classList.remove("show"); live.delete(b); setTimeout(() => { el.remove(); pool.push(el); }, 320); }
    for (const it of items.slice(0, E.maxBubbles)) { let el = live.get(it.b); if (!el) { el = bubbleEl(); el.className = `jc-bubble ${it.b.kind}`; el.textContent = it.b.text; el.style.maxWidth = `${Math.min(260, 90 + it.b.text.length * 3.2)}px`; bubbleBox.append(el); live.set(it.b, el); requestAnimationFrame(() => el.classList.add("show")); }
      const sc = Math.max(0.7, Math.min(1.25, 90 / Math.max(40, it.d < 0 ? 50 : it.d))); el.style.transform = `translate(${Math.round(it.x)}px, ${Math.round(it.y)}px) translate(-50%, -100%) scale(${sc.toFixed(2)})`; el.dataset.npc = it.n.id; }
  }

  // ------------------------------------------------------------------ selection, info panel, follow camera
  const ring = new THREE.Mesh(track(new THREE.TorusGeometry(1.5, 0.07, 6, 32)), track(new THREE.MeshBasicMaterial({ color: 0x27d7ff }))); ring.rotation.x = Math.PI / 2; ring.visible = false; root.add(ring);
  const panel = h("div", { class: "jc-npc", hidden: true }); stage.append(panel);
  const feedBox = h("div", { class: "jc-feed" }); stage.append(feedBox);
  function drawPanel() {
    const n = selected && sim.state.byId[selected]; if (!n) { panel.hidden = true; return; } panel.hidden = false;
    const st = !n.present ? "off site" : n.inside ? `inside ${n.workName}` : n.state;
    panel.replaceChildren(h("div", { class: "row", style: { gap: "8px" } }, h("b", {}, n.name), h("span", { style: { marginLeft: "auto" } }), h("button", { class: "btn sm", onclick: () => select(null), "aria-label": "Close" }, "✕")),
      h("div", { class: "muted" }, `${n.title} · ${n.dept}`), h("div", { class: "jc-npc-grid" }, h("small", {}, "Activity"), h("span", {}, n.activity), h("small", {}, "Destination"), h("span", {}, n.dest || "–"), h("small", {}, "Status"), h("span", {}, st), h("small", {}, "Working"), h("span", {}, n.state === "working" || n.inside ? "yes" : "no"),
        h("small", {}, "Personality"), h("span", {}, n.personality), h("small", {}, "Workplace"), h("span", {}, n.workName)),
      h("b", { class: "muted", style: { fontSize: "11px" } }, "RECENT CONVERSATIONS"), h("div", { class: "jc-npc-conv" }, n.recent.length ? n.recent.slice(-5).reverse().map((r) => h("div", {}, h("small", { class: "muted" }, r.said ? `to ${r.with}: ` : `${r.with}: `), `“${r.text}”`)) : h("small", { class: "muted" }, "No conversations yet")),
      h("div", { class: "row", style: { gap: "6px", marginTop: "6px" } }, h("button", { class: "btn sm primary", onclick: () => inspect(n.id) }, follow === n.id ? "Stop inspecting" : "Inspect"), h("small", { class: "muted" }, follow === n.id ? "camera follows this person" : "follow with the camera")));
  }
  function select(id) { selected = id; if (!id) { follow = null; ring.visible = false; } drawPanel(); hooks.onSelect?.(id); }
  const blocked = (x, z, m = 2.5) => { for (const id of Object.keys(pos)) { const fp = footprints[id], hw = fp.w / 2 + m; if (Math.abs(x - pos[id][0]) < hw && Math.abs(z - pos[id][1]) < hw) return true; } return false; };
  /** A camera position near the person with a clear line of sight: outside every building, preferring to look at them from the front. */
  function viewpoint(n, dist = 13, h = 9) {
    const base = n.heading + Math.PI; let best = null;
    for (const k of [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6]) for (const d of [dist, dist * 1.4, dist * 0.8]) {
      const a = base + k * 0.5, cx = n.x + Math.sin(a) * d, cz = n.z + Math.cos(a) * d; if (blocked(cx, cz)) continue;
      let clear = true; for (let t = 0.15; t < 1; t += 0.15) if (blocked(cx + (n.x - cx) * t, cz + (n.z - cz) * t, 0.6)) { clear = false; break; }
      if (clear) { best = [cx, h, cz]; break; }
    }
    return best || [n.x, 34, n.z + 1];                              // nothing clear nearby: look straight down from above
  }
  function inspect(id) {
    follow = follow === id ? null : id;
    if (follow) { const n = sim.state.byId[id]; const vp = viewpoint(n); controls.target.set(n.x, 3, n.z); camera.position.set(vp[0], vp[1], vp[2]); controls.update(); }
    drawPanel();
  }
  sim.on((ev, data) => { if (ev === "feed" && cfg.fx.feed) { const el = h("div", { class: "jc-feed-item" }, h("small", { class: "muted" }, `${String(Math.floor(sim.hour)).padStart(2, "0")}:${String(Math.floor((sim.hour % 1) * 60)).padStart(2, "0")}`), ` ${data}`); feedBox.prepend(el); requestAnimationFrame(() => el.classList.add("show")); while (feedBox.children.length > 3) feedBox.lastChild.remove(); setTimeout(() => { el.classList.remove("show"); setTimeout(() => el.remove(), 500); }, 8000); } });

  // ------------------------------------------------------------------ picking
  const ray = new THREE.Raycaster(), ptr = new THREE.Vector2();
  function pickNpc(ev) {
    if (!cfg.fx.pedestrians) return null; const r = canvas.getBoundingClientRect(); parts.torso.computeBoundingSphere(); parts.head.computeBoundingSphere();
    const tol = ev.pointerType === "touch" ? 16 : 5, offs = [[0, 0]]; for (let k = 0; k < 8; k++) offs.push([Math.cos((k * Math.PI) / 4) * tol, Math.sin((k * Math.PI) / 4) * tol]);   // people are tiny on a phone: a fingertip-sized target
    let best = null, bestOff = 1e9;
    for (const [ox, oy] of offs) { ptr.set(((ev.clientX + ox - r.left) / r.width) * 2 - 1, -((ev.clientY + oy - r.top) / r.height) * 2 + 1); ray.setFromCamera(ptr, camera);
      for (const k of ["torso", "head"]) { const hit = ray.intersectObject(parts[k], false)[0]; if (hit && hit.instanceId != null) { const o = Math.hypot(ox, oy); if (!best || o < bestOff - 0.01 || (Math.abs(o - bestOff) < 0.01 && hit.distance < best.distance)) { best = { distance: hit.distance, npc: sim.npcs[hit.instanceId] }; bestOff = o; } } } if (best && bestOff === 0) break; }
    return best && best.npc?.present && !best.npc.inside ? best : null;
  }

  // ------------------------------------------------------------------ main update
  let hourT = 0;
  let updMs = 0;
  function update(dt) {
    const t0 = performance.now(); update2(dt); updMs = updMs * 0.92 + (performance.now() - t0) * 0.08;
  }
  function update2(dt) {
    clock += dt; frameN++; const E = eff(); sim.cfg.maxBubbles = E.maxBubbles;
    const camDist = camera.position.distanceTo(controls.target), far = camDist > 230;
    if (cfg.fx.pedestrians) { let left = Math.min(dt, 0.5); while (left > 1e-6) { const st = Math.min(0.1, left); sim.update(st); left -= st; } } else sim.state.time += dt;      // city time follows real time even when the laptop renders slowly
    if (far && frameN % 2) { /* distant people update at half rate */ } else updateChars(dt, far);
    updateBubbles(far, camDist); updateCars(dt); if (frameN % 3 === 0) paintLights();
    if (E.screens) { screens.forEach((s) => (s.m.visible = true)); let n = 0; for (const s of screens) if (clock >= (s.next || 0) && n < 2) { drawScreen(s, clock); s.next = clock + 0.3; n++; } } else screens.forEach((s) => (s.m.visible = false));      // time-based, so they animate at any frame rate
    ads.forEach((a, i) => { a.m.visible = E.ads; if (E.ads) { a.m.rotation.y += dt * 0.25; a.m.position.y = 38 + Math.sin(clock + i) * 0.8; if (frameN % 30 === 0) drawAd(a, clock); } });
    if (frameN % 20 === 0) paintLamps();
    props.monitors.visible = true;
    const dl = daylight(sim.hour); if (Math.abs(dl - lastLight) > 0.004) { lastLight = dl; setLight(dl, sim.hour); }
    hourT -= dt; if (hourT <= 0) { hourT = 1; hooks.onClock?.(sim.hour, phaseOf(sim.hour)); }
    if (selected) { const n = sim.state.byId[selected]; if (n && n.present && !n.inside) { ring.visible = true; ring.position.set(n.x, (n._y ?? PAD) + 0.15, n.z); ring.scale.setScalar(1 + Math.sin(clock * 5) * 0.06); if (follow === selected) { if (frameN % 30 === 0 && blocked(camera.position.x, camera.position.z, 1.2)) { const vp = viewpoint(n); camera.position.set(vp[0], vp[1], vp[2]); } const dx = n.x - controls.target.x, dz = n.z - controls.target.z, dy = 3 - controls.target.y; controls.target.x += dx * 0.18; controls.target.z += dz * 0.18; controls.target.y += dy * 0.18; camera.position.x += dx * 0.18; camera.position.z += dz * 0.18; camera.position.y += dy * 0.18; } } else ring.visible = false; if (frameN % 15 === 0) drawPanel(); }
  }
  function resize(w, hh) { W = w; Hh = hh; }
  function setLow(v) { low = !!v; const E = eff(); if (sim.npcs.length !== E.pop) { sim.setPopulation(E.pop); paintOutfits(); hidden.clear(); } buildCars(); }
  function settingsChanged(key) {
    if (key === "population") { sim.setPopulation(eff().pop); paintOutfits(); hidden.clear(); if (selected && !sim.state.byId[selected]) select(null); }
    if (key === "conversation") { sim.dialogue.config.frequency = cfg.conversation; }
    if (key === "traffic" || key === "fx.vehicles") buildCars();
    if (key === "hour") sim.setHour(cfg.hour); if (key === "dayNight" || key === "dayLength") { sim.cfg.dayNight = cfg.dayNight; sim.cfg.dayLength = cfg.dayLength; if (!cfg.dayNight) sim.setHour(cfg.hour); }
    if (key === "speed") sim.cfg.speed = cfg.speed; if (key === "thoughts") sim.cfg.thoughts = cfg.thoughts; if (key === "reset") { sim.setPopulation(eff().pop); paintOutfits(); buildCars(); sim.setHour(cfg.hour); }
    paintLights();
  }
  buildCars(); paintLights(); paintLamps(); sim.setHour(cfg.hour); setLight(daylight(sim.hour), sim.hour);

  // ------------------------------------------------------------------ test / diagnostics hooks
  const api = {
    sim, npcs: () => sim.npcs.map((n) => ({ id: n.id, name: n.name, role: n.role, title: n.title, state: n.state, pose: n.pose, x: n.x, z: n.z, present: n.present, inside: n.inside, alpha: n.alpha, activity: n.activity })),
    npcScreen: (id) => { const n = sim.state.byId[id]; if (!n) return null; const r = canvas.getBoundingClientRect(); const v = new THREE.Vector3(n.x, (n._y ?? PAD) + 1.6 * SCALE * n.outfit.scale, n.z).project(camera); if (v.z > 1 || Math.abs(v.x) > 0.97 || Math.abs(v.y) > 0.97) return null; const x = r.left + (v.x * 0.5 + 0.5) * r.width, y = r.top + (-v.y * 0.5 + 0.5) * r.height; return document.elementFromPoint(x, y) === canvas ? { x, y } : null; },
    bubbles: () => [...live.entries()].map(([b, el]) => { const r = el.getBoundingClientRect(), n = sim.state.byId[b.npc]; return { npc: b.npc, kind: b.kind, text: b.text, x: r.left + r.width / 2, y: r.bottom, w: r.width, h: r.height, shown: el.classList.contains("show"), npcName: n?.name }; }),
    activeBubbleCount: () => live.size, clock: () => ({ hour: sim.hour, phase: phaseOf(sim.hour), daylight: daylight(sim.hour) }), setHour: (hr) => { cfg.hour = hr; sim.setHour(hr); }, fastForward: (sec, step = 0.1) => { for (let t = 0; t < sec; t += step) sim.update(step); },
    stats: () => ({ ...sim.stats(), cars: cars.length, carsMoving, carsHeld, bubbles: live.size, selected, follow, screens: screens.length, ads: ads.length, props: Object.keys(g.spots).length, lights: lampsMat.length }),
    pickAt: (x, y) => { const r = pickNpc({ clientX: x, clientY: y }); return r ? { id: r.npc.id, d: r.distance } : null; }, updateMs: () => updMs, simTime: () => sim.state.time, footprintCheck: () => { let n = 0; for (const p of sim.npcs) { if (!p.present || p.inside || p.alpha < 0.5) continue; for (const id of Object.keys(pos)) { const hw = footprints[id].w / 2 - 0.4; if (Math.abs(p.x - pos[id][0]) < hw && Math.abs(p.z - pos[id][1]) < hw) n++; } } return n; },
    screenHash: (i) => { const sc = screens[i]; if (!sc) return 0; const d = sc.T.x.getImageData(0, 0, 256, 128).data; let hsh = 0; for (let k = 0; k < d.length; k += 37) hsh = (hsh * 31 + d[k]) >>> 0; return hsh; }, adsVisible: () => ads.filter((a) => a.m.visible).length, screensVisible: () => screens.filter((a) => a.m.visible).length, visibleNpcs: () => sim.npcs.filter((p) => cfg.fx.pedestrians && p.present && !p.inside && p.alpha > 0.03).length,
    audioState: () => { let walking = 0; for (const n of sim.npcs) if (n.present && !n.inside && n.state !== "working" && Math.hypot(n.x - camera.position.x, n.z - camera.position.z) < 110 && (n.pose === "walk")) walking++; return { walking, talking: live.size, working: sim.stats().states.working || 0, traffic: carsMoving }; },
    lights: () => spokes.map((s) => sim.lightState(s.si)), select, inspect, selected: () => selected, followed: () => follow, feed: () => [...feedBox.children].map((e) => e.textContent), panelText: () => (panel.hidden ? "" : panel.innerText),
    panelVisible: () => !panel.hidden, ringVisible: () => ring.visible, cfg: () => JSON.parse(JSON.stringify(cfg)), charVisible: () => parts.torso.visible, partsVisible: () => ({ legs: parts.leg.visible, arms: parts.arm.visible }), generated: () => sim.dialogue.generatedCount(), librarySize: () => sim.dialogue.size(),
  };
  return {
    sim, api, update, resize, setLow, settingsChanged, pickNpc, select, inspect, selected: () => selected, follow: () => follow, setFacts: (f) => sim.setFacts(f), addDialogue: (list) => sim.dialogue.addGenerated(list),
    dispose() { for (const el of live.keys()) { /* bubbles are removed with their box */ } bubbleBox.remove(); panel.remove(); feedBox.remove(); scene.remove(root); root.traverse((o) => { o.geometry?.dispose?.(); }); disp.forEach((d) => d.dispose?.()); },
  };
}
