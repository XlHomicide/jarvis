// Civic pedestrian network – extends the simulation's navigation graph (citysim.js buildGraph) with every sidewalk, crossing, door and interior of the civic city.
// Pure logic. Interiors are real places: each venue has aisle nodes and named spots (seats, shelves, counters, desks, machines, cinema posters…) that both the simulation
// (people walk there and stop there) and the renderer (it draws the furniture at the same positions) read from the same data.
import { KINDS, insideLot } from "./citymap.js";

const GRID = 3.4;
/** Interior layout of one venue in its own frame (x across the front, z toward the street = +z). Returns aisle nodes, links, named spots and furniture props. */
export function interiorSpec(lot) {
  const w = lot.w, d = lot.d, hw = w / 2 - 1.5, hd = d / 2 - 1.5, fz = d / 2 - 1.1, nodes = [], links = [], spots = [], props = [], kind = lot.inter;
  const N = (id, lx, lz, y = 0) => nodes.push({ id, lx, lz, y }), L = (a, b) => links.push([a, b]);
  N("E", 0, fz); N("H", 0, 0); L("E", "H");
  const xs = []; for (let x = -hw; x <= hw + 0.01; x += GRID) xs.push(Math.round(x * 10) / 10); if (!xs.includes(0)) xs.push(0); xs.sort((a, b) => a - b);
  xs.forEach((x, i) => { if (x !== 0) N(`m${x}`, x, 0); if (i) { const p = xs[i - 1]; L(p === 0 ? "H" : `m${p}`, x === 0 ? "H" : `m${x}`); } });
  const zs = []; for (let z = -hd; z <= fz + 0.01; z += GRID) zs.push(Math.round(z * 10) / 10);
  zs.forEach((z) => { if (Math.abs(z) < 0.6 || z >= fz - 0.6) return; N(`c${z}`, 0, z); });
  const col = [...zs.filter((z) => !(Math.abs(z) < 0.6 || z >= fz - 0.6)).map((z) => `c${z}`), "H", "E"].sort((a, b) => { const za = a === "H" ? 0 : a === "E" ? fz : +a.slice(1), zb = b === "H" ? 0 : b === "E" ? fz : +b.slice(1); return za - zb; });
  for (let i = 1; i < col.length; i++) L(col[i - 1], col[i]);
  const near = (lx, lz) => { let b = null, bd = 1e9; for (const n of nodes) { const q = (n.lx - lx) ** 2 + (n.lz - lz) ** 2; if (q < bd) { bd = q; b = n.id; } } return b; };
  const spot = (id, type, lx, lz, face, pose, o = {}) => { const nb = near(lx, lz); N(id, lx, lz); L(id, nb); spots.push({ id, type, lx, lz, face, pose, ...o }); };
  const prop = (type, lx, lz, sx, sy, sz, ry = 0, o = {}) => props.push({ type, lx, lz, sx, sy, sz, ry, ...o });
  const BACK = Math.PI;                                                       // facing the back wall (-z)
  const table = (id, lx, lz, seats = 2, r = 0.55) => { prop("table", lx, lz, r * 2, 0.9, r * 2); const a = seats === 2 ? [Math.PI / 2, -Math.PI / 2] : [0, Math.PI / 2, Math.PI, -Math.PI / 2]; a.forEach((ang, k) => { const sx = lx + Math.sin(ang) * (r + 0.55), sz = lz + Math.cos(ang) * (r + 0.55); spot(`${id}s${k}`, "seat", sx, sz, ang + Math.PI, "sit", { table: id }); prop("chair", sx, sz, 0.55, 0.5, 0.55, ang + Math.PI); }); };
  const counter = (id, lx, lz, cw, o = {}) => { prop("counter", lx, lz, cw, 1.1, 0.9); spot(`${id}c`, "counter", lx, lz + 1.5, BACK, "stand", { counter: id }); spot(`${id}w`, "staff", lx, lz - 1.1, 0, "stand", { staff: true }); };
  if (kind === "shop") { for (const k of [-1, 0, 1]) { prop("shelf", k * w / 3, -d / 2 + 1.0, 3.2, 2.2, 0.8); spot(`b${k}`, "browse", k * w / 3, -d / 2 + 2.3, BACK, "display"); } prop("shelf", -w / 4, -1.4, 3, 1.6, 0.7); spot("b9", "browse", -w / 4, 0.4, BACK, "display"); counter("k", w / 4, fz - 3.2, 3.4); }
  else if (kind === "market") { for (const k of [-1, 0, 1]) { prop("shelf", k * w / 3, -1.6, 2.6, 1.8, 3.6); spot(`m${k}`, "browse", k * w / 3 + 1.7, -1.6, -Math.PI / 2, "display"); spot(`n${k}`, "browse", k * w / 3 - 1.7, -1.6, Math.PI / 2, "display"); } for (const k of [-1, 1]) prop("shelf", k * w / 3, -d / 2 + 1.0, 4, 2, 0.8); counter("a", -w / 4, fz - 3.2, 3); counter("b", w / 4, fz - 3.2, 3); }
  else if (kind === "cafe") { table("t1", -w / 4, 1.8); table("t2", w / 4, 1.8); table("t3", -w / 4, -1.7); counter("k", w / 4, -d / 2 + 2.2, 3.6); }
  else if (kind === "dining") { table("t1", -w / 4, 2.2, 4); table("t2", w / 4, 2.2, 4); table("t3", -w / 4, -2.2, 2); table("t4", w / 4, -2.2, 2); counter("k", 0, -d / 2 + 1.6, 5); }
  else if (kind === "court") { table("f1", -4.5, 3.2, 4, 0.7); table("f2", 4.5, 3.2, 4, 0.7); table("f3", -4.5, -3.2, 4, 0.7); table("f4", 4.5, -3.2, 4, 0.7); counter("k", -w / 2 + 2, -d / 2 + 1.4, 4); counter("j", w / 2 - 2, -d / 2 + 1.4, 4); }
  else if (kind === "lobby") { counter("r", 0, fz - 3.4, 4.2); for (const k of [-1, 1]) for (const j of [0, 1]) { const lx = k * w / 4, lz = -d / 2 + 2.0 + j * 0; if (j) continue; prop("desk", lx, lz, 3.0, 0.8, 1.4); prop("screen", lx, lz - 0.3, 1.0, 0.7, 0.08); spot(`d${k}`, "desk", lx, lz + 1.2, BACK, "type"); } prop("desk", 0, -d / 2 + 2.0, 3.0, 0.8, 1.4); spot("d0", "desk", 0, -d / 2 + 3.2, BACK, "type"); prop("screen", 0, -d / 2 + 1.7, 1.0, 0.7, 0.08);
    table("mt", w / 4, 1.7, 4, 0.9); spot("pr", "tool", -w / 3, 1.8, Math.PI / 2, "operate"); prop("machine", -w / 3 - 0.9, 1.8, 0.9, 1.2, 0.9); }
  else if (kind === "foyer") { counter("t", w / 4, fz - 3.0, 3.6); for (const k of [-1, 0]) { prop("poster", k * w / 3, -d / 2 + 0.5, 2.4, 3, 0.1, 0, { glow: true }); spot(`p${k}`, "browse", k * w / 3, -d / 2 + 2.0, BACK, "display"); } prop("couch", -w / 4, 2.0, 3, 0.8, 1.2); spot("s1", "seat", -w / 4 - 0.6, 2.0, 0, "sit"); spot("s2", "seat", -w / 4 + 0.6, 2.0, 0, "sit"); prop("poster", w / 4, -d / 2 + 0.5, 2.4, 3, 0.1, 0, { glow: true }); spot("p1", "browse", w / 4, -d / 2 + 2.0, BACK, "display"); }
  else if (kind === "lanes") { for (const k of [-1.5, -0.5, 0.5, 1.5]) { prop("lane", k * w / 4.6, -2.2, 1.6, 0.12, d - 5.2); spot(`l${k}`, "lane", k * w / 4.6, fz - 3.2, BACK, "stand"); } counter("k", 0, fz - 1.6, 4); }
  else if (kind === "arcade") { for (const k of [-1.5, -0.5, 0.5, 1.5]) { prop("cabinet", k * w / 4.4, -d / 2 + 1.1, 1.1, 1.8, 0.9, 0, { glow: true }); spot(`a${k}`, "operate", k * w / 4.4, -d / 2 + 2.4, BACK, "operate"); } prop("cabinet", -w / 3, 0.6, 1.0, 1.8, 1.0, Math.PI / 2, { glow: true }); spot("a9", "operate", -w / 3 + 1.4, 0.6, -Math.PI / 2, "operate"); counter("k", w / 4, fz - 2.8, 3); }
  else if (kind === "gym") { for (const k of [-1.5, -0.5, 0.5, 1.5]) { prop("machine", k * w / 4.4, -d / 2 + 1.3, 1.1, 1.4, 1.8); spot(`g${k}`, "operate", k * w / 4.4, -d / 2 + 2.9, BACK, "operate"); } prop("mat", -w / 4, 2.2, 3, 0.1, 2); spot("y1", "display", -w / 4, 2.2, 0, "display"); counter("k", w / 3, fz - 2.8, 3); }
  else if (kind === "yard") { for (const k of [-1, 0, 1]) { prop("machine", k * w / 3.2, -d / 2 + 1.8, 2.6, 2.4, 2.4); spot(`o${k}`, "operate", k * w / 3.2, -d / 2 + 3.9, BACK, "operate"); } prop("pallet", -w / 4, 2.0, 2.4, 1.4, 2.4); spot("p1", "display", -w / 4 + 1.9, 2.0, -Math.PI / 2, "display"); prop("pallet", w / 4, 2.0, 2.4, 1.4, 2.4); }
  else if (kind === "garden") { for (const k of [-1, 1]) { prop("planter", k * w / 3, -2.2, 2.6, 0.9, 5); spot(`g${k}`, "browse", k * w / 3 + (k < 0 ? 1.9 : -1.9), -2.2, k < 0 ? -Math.PI / 2 : Math.PI / 2, "display"); } spot("bn", "seat", 0, -d / 2 + 2.4, 0, "sit"); prop("bench", 0, -d / 2 + 2.4, 2.2, 0.5, 0.6); }
  const index = Object.fromEntries(nodes.map((n, i) => [n.id, i]));
  return { nodes, links, spots, props, index };
}

/** The mall: two floors, a central food court, shop units, escalators. Local frame like interiorSpec (front = +z). */
export function mallSpec(lot) {
  const w = lot.w, d = lot.d, nodes = [], links = [], spots = [], props = [], units = [], F2 = 7.2;
  const N = (id, lx, lz, y = 0) => nodes.push({ id, lx, lz, y }), L = (a, b) => links.push([a, b]);
  const xsA = [-22, -16.5, -11, -5.5, 0, 5.5, 11, 16.5, 22];
  for (const [fl, y] of [[0, 0], [1, F2]]) for (const sz of [-1, 1]) { const z = 4.6 * sz; xsA.forEach((x, i) => { N(`f${fl}L${sz}_${x}`, x, z, y); if (i) L(`f${fl}L${sz}_${xsA[i - 1]}`, `f${fl}L${sz}_${x}`); }); L(`f${fl}L-1_-22`, `f${fl}L1_-22`); L(`f${fl}L-1_22`, `f${fl}L1_22`);
    for (const x of [-11, 0, 11]) L(`f${fl}L-1_${x}`, `f${fl}L1_${x}`); }
  // entrance and hall
  N("E", 0, d / 2 - 1.2); N("H", 0, 9.6); L("E", "H"); L("H", "f0L1_0");
  // escalators: up at the east end (lane z=+4.6), down at the west end (lane z=-4.6); each ramp is a real edge (its y changes along it)
  N("eUb", 15.5, 4.6, 0); N("eUt", 22, 4.6, F2); L("f0L1_16.5", "eUb"); L("eUb", "eUt"); L("eUt", "f1L1_22");
  N("eDt", -22, -4.6, F2); N("eDb", -15.5, -4.6, 0); L("f1L-1_-22", "eDt"); L("eDt", "eDb"); L("eDb", "f0L-1_-16.5");
  props.push({ type: "escalator", lx: 19.5, lz: 4.6, sx: 9.6, sy: F2, sz: 1.6, ry: 0, up: 1 }, { type: "escalator", lx: -19.5, lz: -4.6, sx: 9.6, sy: F2, sz: 1.6, ry: 0, up: -1 });
  // shop units on both floors: doors open onto the lanes; people "enter" a unit (they disappear inside it and re-emerge)
  const backX = [-19.5, -6.5, 6.5, 19.5], frontX = [-21, -11, 11, 21];
  [[0, 0], [1, F2]].forEach(([fl, y]) => { backX.forEach((x) => units.push({ id: `u${fl}b${x}`, lx: x, lz: -11, y, node: `f${fl}L-1_${x === -19.5 ? -22 : x === -6.5 ? -5.5 : x === 6.5 ? 5.5 : 22}`, floor: fl, row: "back", w: 12.4, d: 9 }));
    frontX.forEach((x) => units.push({ id: `u${fl}f${x}`, lx: x, lz: 11.5, y, node: `f${fl}L1_${x === -21 ? -22 : x === -11 ? -11 : x === 11 ? 11 : 22}`, floor: fl, row: "front", w: 9.8, d: 9 })); });
  // food court in the atrium (ground floor) and seating on the gallery
  let ti = 0; for (const [tx, tz] of [[-9, 0], [-3, 0], [3, 0], [9, 0]]) { ti++; const id = `ft${ti}`; props.push({ type: "table", lx: tx, lz: tz, sx: 1.3, sy: 0.9, sz: 1.3, ry: 0 }); [[0, 1.3], [0, -1.3], [1.3, 0], [-1.3, 0]].forEach(([dx, dz], k) => { const sid = `${id}s${k}`; N(sid, tx + dx, tz + dz, 0); L(sid, `f0L${dz > 0 || (dz === 0 && k % 2 === 0) ? 1 : -1}_${xsA.reduce((b, x) => (Math.abs(x - (tx + dx)) < Math.abs(b - (tx + dx)) ? x : b), 0)}`); spots.push({ id: sid, type: "seat", lx: tx + dx, lz: tz + dz, face: Math.atan2(-dx, -dz), pose: "sit", table: id, y: 0, floor: 0 }); props.push({ type: "chair", lx: tx + dx * 1.15, lz: tz + dz * 1.15, sx: 0.55, sy: 0.5, sz: 0.55, ry: Math.atan2(-dx, -dz) }); }); }
  for (const [bx, fl] of [[-9, 1], [0, 1], [9, 1]]) { const sid = `gb${bx}`; N(sid, bx, 3.4, F2); L(sid, `f1L1_${bx === -9 ? -11 : bx === 9 ? 11 : 0}`); spots.push({ id: sid, type: "seat", lx: bx, lz: 3.4, face: Math.PI, pose: "sit", y: F2, floor: fl }); props.push({ type: "bench", lx: bx, lz: 3.4, sx: 2.2, sy: 0.5, sz: 0.6, ry: 0, y: F2 }); }
  for (const [bx, fl, nm] of [[-14, 0, "d0"], [14, 0, "d1"]]) { const sid = `dir${nm}`; N(sid, bx, 3.2, 0); L(sid, `f0L1_${bx < 0 ? -16.5 : 16.5}`); spots.push({ id: sid, type: "browse", lx: bx, lz: 3.2, face: 0, pose: "display", y: 0, floor: 0 }); }
  props.push({ type: "planter", lx: -15, lz: 0, sx: 2, sy: 0.7, sz: 2, ry: 0 }, { type: "planter", lx: 15, lz: 0, sx: 2, sy: 0.7, sz: 2, ry: 0 }, { type: "planter", lx: 0, lz: 0, sx: 1.6, sy: 2.4, sz: 1.6, ry: 0 });
  const index = Object.fromEntries(nodes.map((n, i) => [n.id, i]));
  return { nodes, links, spots, props, units, index, F2 };
}

/** Add the whole civic city to the simulation's graph `g`. Returns the venue registry. */
export function extendGraph(g, C, { rng = Math.random } = {}) {
  const N = g.nodes, key = new Map(), venues = {};
  const add = (x, z, o = {}) => { const n = { i: N.length, x, z, y: 0, e: [], ...o }; N.push(n); return n.i; };
  const link = (a, b, o = {}) => { if (a === b || N[a].e.some((e) => e.to === b)) return; const d = Math.hypot(N[a].x - N[b].x, N[a].z - N[b].z); N[a].e.push({ to: b, d, road: false, ...o }); N[b].e.push({ to: a, d, road: false, ...o }); };
  const unlink = (a, b) => { N[a].e = N[a].e.filter((e) => e.to !== b); N[b].e = N[b].e.filter((e) => e.to !== a); };
  for (const w of C.walk.nodes) key.set(w.key, add(w.x, w.z, { civ: w.district || "ring", ringside: w.ringside, sw: true }));
  const first = key.size ? Math.min(...key.values()) : 0;
  for (const l of C.walk.links) { const a = key.get(l.a), b = key.get(l.b); if (a === undefined || b === undefined) continue; link(a, b, l.xw ? { xw: l.xw } : {}); }
  /** Insert a node on the nearest plain sidewalk link (or reuse its end) so that `idx` is connected to the sidewalk network. */
  function attach(idx, maxD = 14) {
    let best = null; const p = N[idx];
    for (let i = first; i < N.length; i++) { const a = N[i]; if (!a.sw) continue; for (const e of a.e) { if (e.xw || e.to < i || !N[e.to].sw) continue; const b = N[e.to]; const dx = b.x - a.x, dz = b.z - a.z, L2 = dx * dx + dz * dz; if (L2 < 1) continue;
        let t = ((p.x - a.x) * dx + (p.z - a.z) * dz) / L2; t = Math.max(0, Math.min(1, t)); const qx = a.x + dx * t, qz = a.z + dz * t, dd = Math.hypot(p.x - qx, p.z - qz); if (!best || dd < best.dd) best = { a: i, b: e.to, t, qx, qz, dd }; } }
    if (!best || best.dd > maxD) return false;
    const L = Math.hypot(N[best.b].x - N[best.a].x, N[best.b].z - N[best.a].z);
    if (best.t * L < 1.2) link(idx, best.a); else if ((1 - best.t) * L < 1.2) link(idx, best.b); else { const m = add(best.qx, best.qz, { civ: N[best.a].civ, ringside: N[best.a].ringside, sw: true }); unlink(best.a, best.b); link(best.a, m); link(m, best.b); link(idx, m); }
    return true;
  }
  // ---- JARVIS connectors: join the connector sidewalks to the district lattice
  for (const c of C.connectors) for (const k of c.ends) { const from = key.get(k); let best = -1, bd = 1e9; for (const n of N) { if (n.lat !== c.id) continue; const dd = Math.hypot(n.x - N[from].x, n.z - N[from].z); if (dd < bd) { bd = dd; best = n.i; } } if (best >= 0) link(from, best); }
  const cs = (yaw) => [Math.cos(yaw), Math.sin(yaw)];
  const toWorld = (lot, lx, lz) => { const [c, s] = cs(lot.yaw); return [lot.x + lx * c + lz * s, lot.z - lx * s + lz * c]; };
  const worldFace = (lot, f) => f + lot.yaw;
  // ---- venues: door, interior nodes, spots
  for (const lot of C.lotList) {
    const V = { id: lot.id, lot, name: lot.name, kind: lot.kind, cat: lot.cat, district: lot.district, jobs: lot.jobs, cap: lot.cap, open: lot.open, spots: {}, staff: [], seats: [], browse: [], desks: [], machines: [], props: [], units: [], inside: 0 };
    const doorN = add(lot.door.x, lot.door.z, { civ: lot.district, door: lot.id }); V.door = doorN; V.doorPos = [lot.door.x, lot.door.z]; if (lot.district !== "park") attach(doorN);
    const ownsInterior = !!lot.inter && lot.cat !== "home";
    if (lot.kind === "mall") {
      const S = mallSpec(lot), ids = {}; V.mall = true; V.F2 = S.F2;
      for (const n of S.nodes) { const [x, z] = toWorld(lot, n.lx, n.lz); ids[n.id] = add(x, z, { civ: lot.district, interior: lot.id, y: n.y, floor: n.y > 0 ? 1 : 0 }); }
      for (const [a, b] of S.links) { const ea = N[ids[a]], eb = N[ids[b]]; link(ids[a], ids[b], ea.y !== eb.y ? { ramp: true } : {}); }
      link(doorN, ids.E);
      for (const sp of S.spots) { const [x, z] = toWorld(lot, sp.lx, sp.lz); const o = { id: sp.id, type: sp.type, x, z, ry: worldFace(lot, sp.face), pose: sp.pose, node: ids[sp.id], y: sp.y || 0, table: sp.table, floor: sp.floor }; V.spots[sp.id] = o; if (sp.type === "seat") V.seats.push(o); else V.browse.push(o); }
      for (const u of S.units) { const [x, z] = toWorld(lot, u.lx, u.lz); V.units.push({ id: u.id, x, z, y: u.y, node: ids[u.node], floor: u.floor, row: u.row, w: u.w, d: u.d, lx: u.lx, lz: u.lz, name: `${lot.name} shop ${V.units.length + 1}` }); }
      V.props = S.props.map((p) => { const [x, z] = toWorld(lot, p.lx, p.lz); return { ...p, x, z, ry: (p.ry || 0) + lot.yaw }; }); V.entry = ids.E; V.hall = ids.H; V.interior = true;
    } else if (ownsInterior) {
      const S = interiorSpec(lot), ids = {};
      for (const n of S.nodes) { const [x, z] = toWorld(lot, n.lx, n.lz); ids[n.id] = add(x, z, { civ: lot.district, interior: lot.id }); }
      for (const [a, b] of S.links) link(ids[a], ids[b]);
      link(doorN, ids.E);
      for (const sp of S.spots) { const [x, z] = toWorld(lot, sp.lx, sp.lz); const o = { ...sp, x, z, ry: worldFace(lot, sp.face), node: ids[sp.id], y: 0 }; V.spots[sp.id] = o; if (sp.type === "seat") V.seats.push(o); else if (sp.type === "browse" || sp.type === "counter" || sp.type === "lane") V.browse.push(o); else if (sp.type === "desk") V.desks.push(o); else if (sp.type === "operate" || sp.type === "tool") V.machines.push(o); else if (sp.staff) V.staff.push(o); }
      V.props = S.props.map((p) => { const [x, z] = toWorld(lot, p.lx, p.lz); return { ...p, x, z, ry: (p.ry || 0) + lot.yaw }; }); V.entry = ids.E; V.hall = ids.H; V.interior = true;
      // outdoor terrace for cafés and restaurants: tables on the forecourt in front of the door
      if (lot.inter === "cafe" || lot.inter === "dining") for (const k of [-1, 1]) { const tx = k * lot.w / 3.4, tz = lot.d / 2 + 1.6; const [x, z] = toWorld(lot, tx, tz); const id = `terr${k}`; const sn = add(x, z, { civ: lot.district, terrace: lot.id }); V.props.push({ type: "table", lx: tx, lz: tz, x, z, sx: 1.0, sy: 0.9, sz: 1.0, ry: 0, outdoor: true }, { type: "umbrella", lx: tx, lz: tz, x, z, sx: 2.6, sy: 2.6, sz: 2.6, ry: 0, outdoor: true });
        link(sn, doorN); V.spots[id] = { id, type: "seat", x, z, ry: lot.yaw + Math.PI, pose: "sit", node: sn, y: 0, outdoor: true, table: id }; V.seats.push(V.spots[id]); }
    } else if (lot.kind === "foodcourt") { /* open-air food court is handled as inter "court" above */ }
    // a point just outside the door for people who "enter" (and disappear into) buildings that have no walkable interior (homes, tower lobbies beyond the ground floor)
    const stand = add(lot.door.x + lot.door.nx * 1.6, lot.door.z + lot.door.nz * 1.6, { civ: lot.district, standby: lot.id }); link(stand, doorN); V.stand = stand;
    venues[lot.id] = V;
  }
  // ---- parks: paths through the four open blocks of the park district, benches and meeting places
  const park = C.districts.find((d) => d.kind === "park"); const parkVenues = [];
  if (park) {
    for (const blk of [...C.ponds, ...C.gardens, ...C.plazas].filter((b) => b.type)) {
      const cx = blk.x, cz = blk.z, U = park.U, V = park.V, wloc = (u, v) => [cx + U[0] * u + V[0] * v, cz + U[1] * u + V[1] * v];
      const solid = blk.type === "garden" || blk.type === "meadow";                  // a building stands in the middle: the paths run round it
      const R = blk.ring || 9, ring = [[-R, -R], [R, -R], [R, R], [-R, R]].map(([u, v]) => add(...wloc(u, v), { civ: park.id, park: blk.type })); ring.forEach((n, i) => link(n, ring[(i + 1) % 4]));
      const mids = [[0, -R], [R, 0], [0, R], [-R, 0]].map(([u, v], i) => { const m = add(...wloc(u, v), { civ: park.id, park: blk.type }); link(ring[i], m); link(m, ring[(i + 1) % 4]); return m; });
      const centre = solid ? mids[0] : add(cx, cz, { civ: park.id, park: blk.type, meet: `park-${blk.type}` }); if (!solid) { mids.forEach((m) => link(m, centre)); }
      for (const [u, v] of [[-17, 0], [17, 0], [0, -17], [0, 17]]) { if (blk.type === "plaza" && v < 0) continue; const e = add(...wloc(u, v), { civ: park.id, park: blk.type }); let tgt = centre, bd = 1e9; if (solid || Math.abs(u) + Math.abs(v) > 0) for (const m of mids) { const dd = Math.hypot(N[m].x - N[e].x, N[m].z - N[e].z); if (dd < bd) { bd = dd; tgt = m; } } link(e, tgt); attach(e, 40); }
      const bn = []; ring.forEach((n, i) => { const o = [[-1, -1], [1, -1], [1, 1], [-1, 1]][i], b = add(...wloc(o[0] * 11, o[1] * 11), { civ: park.id, bench: true, park: blk.type }); link(b, n); bn.push(b); g.benches.push({ node: b, x: N[b].x, z: N[b].z, ry: Math.atan2(-U[0] * o[0] - V[0] * o[1], -U[1] * o[0] - V[1] * o[1]), park: true }); });
      g.meetSpots[`park-${blk.type}`] = centre; for (const v of Object.values(venues)) if (v.lot.district === park.id && Math.hypot(v.doorPos[0] - cx, v.doorPos[1] - cz) < 30) { let bn2 = ring[0], bd = 1e9; for (const r of ring) { const dd = Math.hypot(N[r].x - v.doorPos[0], N[r].z - v.doorPos[1]); if (dd < bd) { bd = dd; bn2 = r; } } link(v.door, bn2); } parkVenues.push({ id: `park-${blk.type}`, type: blk.type, node: centre, x: cx, z: cz, benches: bn });
    }
  }
  // ---- sidewalk benches
  for (const b of C.benches) { if (insideLot(C, b.x, b.z, 0.5)) continue; const n = add(b.x, b.z, { civ: b.district, bench: true }); if (attach(n, 6)) g.benches.push({ node: n, x: b.x, z: b.z, ry: b.ry, civic: true }); }
  const meet = {}; for (const D of C.districts) { const b = C.benches.find((q) => q.district === D.id && !insideLot(C, q.x, q.z, 0.5)); if (!b) continue; const n = add(b.x + 0.8, b.z + 0.8, { civ: D.id, meet: D.id }); if (attach(n, 6)) { meet[D.id] = n; g.meetSpots[D.id] = n; } }
  // bus stops on the ring sidewalk: a waiting spot that people can use
  for (const b of C.busStops) { const n = key.get(b.node); if (n !== undefined) { N[n].busStop = b.id; b.sim = n; } }
  return { venues, parks: parkVenues, firstCivic: first, venueList: Object.values(venues), toWorld };
}
export const homesOf = (venues) => Object.values(venues).filter((v) => v.cat === "home");
export const workplacesOf = (venues) => Object.values(venues).filter((v) => v.jobs > 0);
export { KINDS };
