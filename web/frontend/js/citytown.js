// City town layer – turns the district pads into a proper town: pedestrian streets with kerbs, a road network (ring road + spokes) with lane markings and zebra crossings,
// street lamps, trees (five vegetation styles), planters and flower beds, a central park with a fountain, and per-theme decorations (neon tubes, lanterns, torii gates,
// rooftop gardens, solar fields, containers and stacks, a marina). Everything is instanced and rebuilt/recoloured live by apply(theme); it never changes buildings'
// positions, routes or NPCs, and nothing here is pickable.
import { CELL } from "./citylayout.js";
import { getTheme } from "./citythemes.js";

const PAD = 0.75;
export function createTown({ THREE, scene, L, footprints, pos, graph, tops, padMats, bodyMats, groundMat, mobile = false }) {
  const disp = []; const track = (o) => { disp.push(o); return o; };
  const root = new THREE.Group(); root.name = "town"; scene.add(root);
  const noPick = (o) => { o.raycast = () => {}; return o; };
  const M = (c, o = {}) => track(new THREE.MeshStandardMaterial({ color: c, roughness: 0.8, metalness: 0.1, ...o })), B = (c, o = {}) => track(new THREE.MeshBasicMaterial({ color: c, ...o }));
  const box = track(new THREE.BoxGeometry(1, 1, 1)), cyl = track(new THREE.CylinderGeometry(0.5, 0.5, 1, 10)), sph = track(new THREE.SphereGeometry(0.5, 10, 8));
  const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), Yax = new THREE.Vector3(0, 1, 0), v3 = new THREE.Vector3(), sc = new THREE.Vector3();
  const mats = { walk: M(0x333344), kerb: B(0x27d7ff), asphalt: M(0x111118), mark: B(0xe8e8f0), lamp: B(0xffe9b0), pole: M(0x2a2a40), trunk: M(0x4a3420), leaf: M(0x2f8a3a), flower: B(0xff4fd8), planter: M(0x3a3a48), grass: M(0x2e6a36), stone: M(0x8a8f94), water: new THREE.MeshStandardMaterial({ color: 0x2a6a9a, emissive: 0x2a6a9a, emissiveIntensity: 0.5, roughness: 0.2, transparent: true, opacity: 0.85 }), roof: M(0x3f9a4a), solar: M(0x1a3a7a, { emissive: 0x2a5ab0, emissiveIntensity: 0.35 }), gate: M(0xd8202a, { emissive: 0xff2030, emissiveIntensity: 0.4 }), container: M(0xc04a2a), stack: M(0x555560), boat: M(0xf0f0f0) };
  track(mats.water);
  const inst = (geo, mat, list, parent = root) => { const m = new THREE.InstancedMesh(geo, mat, Math.max(1, list.length)); list.forEach((x, i) => m.setMatrixAt(i, x)); m.count = list.length; m.instanceMatrix.needsUpdate = true; m.frustumCulled = false; noPick(m); parent.add(m); return m; };
  const mk = (x, y, z, ry, sx, sy, sz) => new THREE.Matrix4().compose(v3.set(x, y, z), q.setFromAxisAngle(Yax, ry), sc.set(sx, sy, sz));
  const groups = {}; const grp = (n) => (groups[n] ||= (() => { const g = new THREE.Group(); g.name = n; root.add(g); return g; })());

  // ---------------------------------------------------------------- geometry of the pedestrian streets (the same lattice the NPCs walk on)
  const N = graph.nodes, segs = [], blockers = [], junctions = [];
  for (const n of N) { if (n.door || n.spot) blockers.push([n.x, n.z]); if (n.lat && n.e.filter((e) => N[e.to].lat === n.lat).length >= 3) junctions.push([n.x, n.z]); }
  for (const n of N) for (const e of n.e) { const m = N[e.to]; if (n.i < m.i && n.lat && m.lat && n.lat === m.lat && !e.road) segs.push([n.x, n.z, m.x, m.z]); }
  const walks = [], kerbs = [];
  for (const [x1, z1, x2, z2] of segs) { const dx = x2 - x1, dz = z2 - z1, len = Math.hypot(dx, dz) + 0.4, ry = Math.atan2(dx, dz), cx = (x1 + x2) / 2, cz = (z1 + z2) / 2, px = -dz / (len - 0.4), pz = dx / (len - 0.4);
    walks.push(mk(cx, PAD + 0.04, cz, ry, 5.2, 0.08, len)); for (const s of [-1, 1]) kerbs.push(mk(cx + px * 2.7 * s, PAD + 0.1, cz + pz * 2.7 * s, ry, 0.22, 0.2, len)); }
  inst(box, mats.walk, walks, grp("streets")); const kerbMesh = inst(box, mats.kerb, kerbs, grp("kerbs"));

  // ---------------------------------------------------------------- roads: ring road + spokes with lane markings, kerbs and zebra crossings
  const RING = 70, ringW = 7;
  const ringMesh = noPick(new THREE.Mesh(track(new THREE.RingGeometry(RING - ringW / 2, RING + ringW / 2, 120).rotateX(-Math.PI / 2)), mats.asphalt)); ringMesh.position.y = PAD + 0.07; grp("roads").add(ringMesh);
  for (const r of [RING - ringW / 2, RING + ringW / 2]) { const wall = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(r, r, PAD + 0.07, 96, 1, true)), mats.stone)); wall.position.y = (PAD + 0.07) / 2; grp("roads").add(wall); }
  const dashes = [], marks = [], spokeDefs = L.districts.filter((d) => d.id !== "central").map((d) => ({ ang: Math.atan2(d.z, d.x), dist: Math.hypot(d.x, d.z), half: d.half, d }));
  for (let i = 0; i < 64; i++) { const a = (i / 64) * Math.PI * 2; if (spokeDefs.some((s) => Math.abs(Math.atan2(Math.sin(a - s.ang), Math.cos(a - s.ang))) < 0.09)) continue; dashes.push(mk(Math.cos(a) * RING, PAD + 0.13, Math.sin(a) * RING, -a + Math.PI / 2, 0.25, 0.04, 3.2)); }
  const spokeBoxes = [], spokeKerbs = [], pavements = [];
  for (const s of spokeDefs) { const r0 = RING + ringW / 2, r1 = s.dist - s.half + 6, len = r1 - r0, cx = Math.cos(s.ang) * (r0 + len / 2), cz = Math.sin(s.ang) * (r0 + len / 2), ry = -s.ang + Math.PI / 2, tx = -Math.sin(s.ang), tz = Math.cos(s.ang);
    spokeBoxes.push(mk(cx, 0.2, cz, ry, 6.6, 0.1, len)); for (const side of [-1, 1]) { pavements.push(mk(cx + tx * 4.6 * side, 0.24, cz + tz * 4.6 * side, ry, 2.2, 0.16, len)); spokeKerbs.push(mk(cx + tx * 3.4 * side, 0.26, cz + tz * 3.4 * side, ry, 0.2, 0.2, len)); }
    for (let k = 0; k < len / 5; k++) { const rr = r0 + 2.5 + k * 5; dashes.push(mk(Math.cos(s.ang) * rr, 0.27, Math.sin(s.ang) * rr, ry, 0.22, 0.04, 2.6)); }
    for (let k = -3; k <= 3; k++) marks.push(mk(Math.cos(s.ang) * RING + tx * k * 1.0, PAD + 0.14, Math.sin(s.ang) * RING + tz * k * 1.0, ry, 0.55, 0.04, ringW - 0.8)); }       // zebra crossing where the spoke meets the ring road
  inst(box, mats.asphalt, spokeBoxes, grp("roads")); inst(box, mats.walk, pavements, grp("roads")); inst(box, mats.kerb, spokeKerbs, grp("kerbs")); inst(box, mats.mark, dashes, grp("roads")); inst(box, mats.mark, marks, grp("roads"));

  // ---------------------------------------------------------------- placement helpers: trees and lamps sit beside the walkways, away from doors, junctions and buildings
  const inBuilding = (x, z, m = 1.6) => { for (const id of Object.keys(pos)) { const h = footprints[id].w / 2 + m; if (Math.abs(x - pos[id][0]) < h && Math.abs(z - pos[id][1]) < h) return true; } return false; };
  const near = (list, x, z, r) => list.some(([a, b]) => Math.abs(a - x) < r && Math.abs(b - z) < r && Math.hypot(a - x, b - z) < r);
  const sample = (step, off, phase, seedMul) => { const out = []; let acc = phase; for (const [x1, z1, x2, z2] of segs) { const dx = x2 - x1, dz = z2 - z1, len = Math.hypot(dx, dz); if (len < 1) continue; const ux = dx / len, uz = dz / len;
      for (let d = step / 2 + ((acc * seedMul) % step); d < len - 2; d += step) for (const side of [-1, 1]) { const x = x1 + ux * d - uz * off * side, z = z1 + uz * d + ux * off * side; if (!inBuilding(x, z) && !near(blockers, x, z, 4.2) && !near(junctions, x, z, 3.4)) out.push([x, z]); } acc += len; }
    const seen = new Set(); return out.filter(([x, z]) => { const k = `${Math.round(x / 2)},${Math.round(z / 2)}`; if (seen.has(k)) return false; seen.add(k); return true; }); };
  const treePts = sample(mobile ? 22 : 12, 3.5, 1, 7).slice(0, mobile ? 260 : 620), lampPts = sample(mobile ? 36 : 22, 3.1, 5, 3).slice(0, mobile ? 90 : 220);
  for (const s of spokeDefs) for (let r = RING + 8; r < s.dist - s.half; r += 16) for (const side of [-1, 1]) { const x = Math.cos(s.ang) * r - Math.sin(s.ang) * 6.6 * side, z = Math.sin(s.ang) * r + Math.cos(s.ang) * 6.6 * side; treePts.push([x, z, 0.12]); }
  // central park: ring of trees and flower beds on the lawn between Headquarters and the inner promenade
  const parkTrees = []; for (let k = 0; k < 20; k++) { const a = (k / 20) * Math.PI * 2 + 0.15, r = k % 2 ? 19 : 25.5; const x = Math.cos(a) * r, z = Math.sin(a) * r; if (Math.abs(x) < 4 && z > 0) continue; if (Math.hypot(x + 15, z + 8) < 6) continue; parkTrees.push([x, z]); }
  const beds = []; for (let k = 0; k < 14; k++) { const a = (k / 14) * Math.PI * 2 + 0.4, r = 15; const x = Math.cos(a) * r, z = Math.sin(a) * r; if (Math.abs(x) < 4 && z > 0) continue; if (Math.hypot(x + 15, z + 8) < 6) continue; beds.push([x, z, a]); }
  const grass = noPick(new THREE.Mesh(track(new THREE.CircleGeometry(27.5, 48).rotateX(-Math.PI / 2)), mats.grass)); grass.position.y = PAD + 0.02; grp("park").add(grass);
  inst(box, mats.planter, beds.map(([x, z, a]) => mk(x, PAD + 0.3, z, a, 2.2, 0.5, 1.1)), grp("park")); inst(sph, mats.flower, beds.flatMap(([x, z, a]) => [-0.6, 0, 0.6].map((o) => mk(x + Math.cos(a + 1.57) * o, PAD + 0.62, z + Math.sin(a + 1.57) * o, 0, 0.5, 0.35, 0.5))), grp("park"));
  const fountain = new THREE.Group(); const basin = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(3.4, 3.7, 0.7, 24)), mats.stone)); basin.position.y = PAD + 0.35; const wat = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(3, 3, 0.1, 24)), mats.water)); wat.position.y = PAD + 0.62; const pil = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(0.4, 0.6, 1.8, 10)), mats.stone)); pil.position.y = PAD + 1.2; fountain.add(basin, wat, pil);
  const jets = new THREE.InstancedMesh(track(new THREE.SphereGeometry(0.16, 6, 5)), B(0xbfefff, { transparent: true, opacity: 0.8 }), 36); jets.frustumCulled = false; noPick(jets); fountain.add(jets); fountain.position.set(-15, 0, -8); grp("park").add(fountain);

  // ---------------------------------------------------------------- vegetation (rebuilt per theme style), lamps and planters
  let trunkMesh = null, canopyMesh = null; const STY = { round: { g: () => new THREE.IcosahedronGeometry(1.7, 1), th: 2.2, up: 1.6, s: [1, 0.9, 1] }, cherry: { g: () => new THREE.SphereGeometry(1.9, 10, 7), th: 2.0, up: 1.5, s: [1.15, 0.8, 1.15] }, palm: { g: () => new THREE.ConeGeometry(2.6, 0.9, 6), th: 4.6, up: 0.5, s: [1, 1, 1] }, neon: { g: () => new THREE.OctahedronGeometry(1.6, 0), th: 2.4, up: 1.4, s: [1, 1.15, 1] }, eco: { g: () => new THREE.IcosahedronGeometry(2.0, 1), th: 3.0, up: 1.9, s: [1, 1.2, 1] }, pine: { g: () => new THREE.ConeGeometry(1.5, 4.4, 7), th: 1.2, up: 2.4, s: [1, 1, 1] } };
  function buildTrees(style, density, height) {
    if (trunkMesh) { root.remove(trunkMesh, canopyMesh); trunkMesh.dispose(); canopyMesh.geometry.dispose(); canopyMesh.dispose(); }
    const S = STY[style] || STY.round, all = [...treePts.map(([x, z, y]) => [x, z, y ?? PAD + 0.06]), ...parkTrees.map(([x, z]) => [x, z, PAD + 0.06])]; const keep = all.filter((_, i) => (i * 0.618) % 1 < Math.min(1, density)); const tr = [], cr = []; const th = S.th * height;
    keep.forEach(([x, z, y], i) => { const k = 0.85 + ((i * 7919) % 100) / 330, a = (i * 2.4) % 6.28; tr.push(mk(x, y + th / 2, z, a, 0.42 * k, th, 0.42 * k)); cr.push(mk(x, y + th + S.up * 0.5, z, a, S.s[0] * k, S.s[1] * k, S.s[2] * k)); });
    trunkMesh = inst(cyl, mats.trunk, tr, grp("trees")); canopyMesh = inst(S.g(), mats.leaf, cr, grp("trees")); }
  const lampPole = inst(cyl, mats.pole, lampPts.map(([x, z]) => mk(x, PAD + 2.0, z, 0, 0.14, 4, 0.14)), grp("lamps")); let lampHead = inst(sph, mats.lamp, lampPts.map(([x, z]) => mk(x, PAD + 4.1, z, 0, 0.55, 0.55, 0.55)), grp("lamps"));
  const planters = inst(box, mats.planter, treePts.filter((_, i) => i % 3 === 0).map(([x, z]) => mk(x + 0.9, PAD + 0.25, z, 0, 0.9, 0.5, 0.9)), grp("trees")); const bloom = inst(sph, mats.flower, treePts.filter((_, i) => i % 3 === 0).map(([x, z]) => mk(x + 0.9, PAD + 0.62, z, 0, 0.7, 0.4, 0.7)), grp("trees"));

  // ---------------------------------------------------------------- theme decorations
  (function () { const g = grp("gates"); for (const s of spokeDefs) { const r = s.dist - s.half + 2, x = Math.cos(s.ang) * r, z = Math.sin(s.ang) * r, ry = -s.ang + Math.PI / 2; const gg = new THREE.Group(); for (const o of [-4.2, 4.2]) { const p = noPick(new THREE.Mesh(box, mats.gate)); p.scale.set(0.8, 7.5, 0.8); p.position.set(o, 3.75, 0); gg.add(p); } for (const [y, w] of [[7.6, 11.5], [6.4, 9.4]]) { const b = noPick(new THREE.Mesh(box, mats.gate)); b.scale.set(w, 0.7, 1); b.position.set(0, y, 0); gg.add(b); } gg.position.set(x, 0.2, z); gg.rotation.y = ry; g.add(gg); } })();
  (function () { const g = grp("rooftopGardens"), roofs = [], bushes = []; for (const id of Object.keys(pos)) { const w = footprints[id].w, t = (tops[id] || footprints[id].top) + PAD; roofs.push(mk(pos[id][0], t + 0.3, pos[id][1], 0, w * 0.9, 0.5, w * 0.9)); for (let k = 0; k < 3; k++) bushes.push(mk(pos[id][0] + (k - 1) * w * 0.28, t + 1.1, pos[id][1] + ((k * 37) % 3 - 1) * w * 0.2, 0, 1.6, 1.4, 1.6)); } inst(box, mats.roof, roofs, g); inst(sph, mats.leaf, bushes, g); })();
  (function () { const g = grp("solar"), pan = []; for (const d of L.districts) { if (d.id === "central") continue; const dir = Math.atan2(d.z, d.x); for (const [sx, sz] of [[1, 1], [-1, 1], [1, -1]]) for (let k = 0; k < 4; k++) pan.push(mk(d.x + sx * (d.half - 5), PAD + 0.9, d.z + sz * (d.half - 5) + k * 2.2 - 3, 0, 5, 0.12, 1.8)); } const m = inst(box, mats.solar, pan, g); })();
  (function () { const g = grp("containers"), cont = [], stk = [], cols = [0xc04a2a, 0x2a6ac0, 0xd8a020, 0x3a8a4a]; for (const d of L.districts) { if (d.id === "central") continue; const out = Math.atan2(d.z, d.x); for (let k = 0; k < 4; k++) for (let l = 0; l < 2 + (k % 2); l++) cont.push([mk(d.x + Math.cos(out) * (d.half + 8 + k * 7) + Math.sin(out) * 6, PAD * 0 + 1.4 + l * 2.8, d.z + Math.sin(out) * (d.half + 8 + k * 7) - Math.cos(out) * 6, out, 6, 2.6, 2.6), cols[(k + l) % 4]]); stk.push(mk(d.x + Math.cos(out) * (d.half + 16), 14, d.z + Math.sin(out) * (d.half + 16), 0, 4.4, 28, 4.4)); }
    const cm = new THREE.InstancedMesh(box, track(new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.7 })), cont.length); const col = new THREE.Color(); cont.forEach(([m, c], i) => { cm.setMatrixAt(i, m); cm.setColorAt(i, col.setHex(c)); }); cm.frustumCulled = false; noPick(cm); g.add(cm); inst(cyl, mats.stack, stk, g); const glow = inst(sph, B(0xff8a2e), stk.map((m) => { const p = new THREE.Vector3().setFromMatrixPosition(m); return mk(p.x, 28.5, p.z, 0, 3.6, 1.6, 3.6); }), g); })();
  (function () { const g = grp("marina"), piers = [], boats = [], masts = []; for (const d of L.districts) { if (d.id === "central") continue; const out = Math.atan2(d.z, d.x); if (Math.cos(out) < 0.2) continue; for (let k = 0; k < 3; k++) { const bx = d.x + Math.cos(out) * (d.half + 10), bz = d.z + Math.sin(out) * (d.half + 10) + (k - 1) * 14; piers.push(mk(bx, 0.3, bz, out, 18, 0.5, 2)); for (const side of [-1, 1]) { boats.push(mk(bx + Math.cos(out) * 4, 0.7, bz + side * 4, out, 7, 1.1, 2.4)); masts.push(mk(bx + Math.cos(out) * 4, 4, bz + side * 4, 0, 0.2, 7, 0.2)); } } } inst(box, mats.stone, piers, g); inst(box, mats.boat, boats, g); inst(cyl, mats.boat, masts, g); })();
  const jetState = { t: 0 };

  // ---------------------------------------------------------------- applying a theme (live, no rebuild of the city)
  let current = null;
  function apply(id) {
    const T = getTheme(id), p = T.palette; current = T.id;
    mats.walk.color.setHex(p.walk); mats.kerb.color.setHex(p.kerb); mats.asphalt.color.setHex(p.asphalt); mats.lamp.color.setHex(p.lamp); mats.flower.color.setHex(p.flower); mats.grass.color.setHex(p.grass); mats.water.color.setHex(p.water); mats.water.emissive.setHex(p.water); mats.leaf.color.setHex(T.trees.leaf); mats.leaf.emissive.setHex(T.trees.leaf); mats.leaf.emissiveIntensity = T.trees.leafEmissive; mats.trunk.color.setHex(T.trees.trunk);
    mats.stone.color.setHex(T.id === "coastal" ? 0xd8cfb0 : 0x8a8f94); mats.gate.color.setHex(T.id === "japanese" ? 0xd8202a : 0xd8202a); mats.roof.color.setHex(p.grass);
    padMats.forEach((m) => { m.color.setHex(p.pad); m.emissiveIntensity = p.padEmissive; }); groundMat.color.setHex(p.ground);
    bodyMats().forEach((m) => { m.color.setHex(p.body); m.emissive.setHex(p.window); });
    buildTrees(T.trees.style, T.trees.density * (mobile ? 0.6 : 1), T.trees.height);
    lampHead.material.color.setHex(p.lamp); const D = T.decor;
    groups.gates.visible = D.includes("gates"); groups.rooftopGardens.visible = D.includes("rooftopGardens"); groups.solar.visible = D.includes("solar"); groups.containers.visible = D.includes("containers") || D.includes("stacks"); groups.marina.visible = D.includes("marina");
    kerbMesh.material.color.setHex(p.kerb);
    return T; }
  function update(dt) { jetState.t += dt; const J = jets.count = 36; for (let i = 0; i < J; i++) { const ph = (jetState.t * 0.9 + i / J) % 1, a = (i / J) * 6.28 * 3, r = 0.9 * Math.sin(ph * Math.PI) * (0.4 + (i % 3) * 0.3), y = 4 * ph * (1 - ph) * 3.2; m4.compose(v3.set(Math.cos(a) * r, PAD + 1.9 + y, Math.sin(a) * r), q.identity(), sc.set(1, 1, 1)); jets.setMatrixAt(i, m4); } jets.instanceMatrix.needsUpdate = true; }
  const api = { theme: () => current, counts: () => ({ walkSegments: segs.length, trees: canopyMesh ? canopyMesh.count : 0, lamps: lampPts.length, spokes: spokeDefs.length, crossings: marks.length / 7, groups: Object.fromEntries(Object.entries(groups).map(([k, g]) => [k, g.visible])), flowerBeds: beds.length }), colours: () => ({ walk: mats.walk.color.getHex(), asphalt: mats.asphalt.color.getHex(), leaf: mats.leaf.color.getHex(), grass: mats.grass.color.getHex(), pad: padMats[0]?.color.getHex(), ground: groundMat.color.getHex(), lamp: mats.lamp.color.getHex(), body: bodyMats()[0]?.color.getHex() }), treeStyle: () => (canopyMesh ? canopyMesh.geometry.type : null), pickable: () => 0 };
  return { root, apply, update, api, dispose() { scene.remove(root); disp.forEach((d) => d.dispose?.()); } };
}
