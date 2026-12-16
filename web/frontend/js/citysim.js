// City simulation – NPCs, pathfinding, conversations, events and the day/night clock for JARVIS City. Pure logic (no DOM, no renderer), so it can be
// tested headlessly; jarvis3d.js + citychars.js draw it. Environmental simulation only: NPC dialogue is text for speech bubbles and can never run a command.
import { createDialogue } from "./citydialogue.js";
import { buildCivicMap } from "./citymap.js";
import { extendGraph } from "./citywalk.js";

export const DEFAULTS = { population: 70, speed: 1, conversation: 1, bubbles: true, thoughts: true, maxBubbles: 6, traffic: 60, quality: "auto", dayNight: true, dayLength: 8, hour: 14,
  env: "night", theme: "cyberpunk", fx: { pedestrians: true, vehicles: true, lights: true, screens: true, ads: true, feed: true, skyline: true, atmosphere: true, aircraft: true, rain: false }, sound: { on: false, footsteps: true, voices: true, office: true, vehicles: true, ambience: true } };
export const phaseOf = (h) => (h >= 5 && h < 12 ? "morning" : h >= 12 && h < 17.5 ? "afternoon" : h >= 17.5 && h < 21 ? "evening" : "night");
const sstep = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
/** Fraction of the day staff that is on site at this hour (0.15 at night = security and operations only). */
export const presence = (h) => (h < 5 ? 0.18 : h < 7 ? 0.18 + 0.4 * sstep(5, 7, h) : h < 9 ? 0.58 + 0.42 * sstep(7, 9, h) : h < 17 ? 1 : h < 20 ? 1 - 0.8 * sstep(17, 20, h) : 0.2);
/** 0 = deep night … 1 = full day – drives lighting. */
export const daylight = (h) => (h < 5 ? 0 : h < 8 ? sstep(5, 8, h) : h < 17 ? 1 : h < 20.5 ? 1 - sstep(17, 20.5, h) : 0);

const ROLE_BUILDINGS = {
  developer: ["devstudio", "aidev", "evolution", "terminal", "github", "registry", "modules", "updates"], engineer: ["automation", "system", "network", "modules", "perfmon", "diagnostics", "database", "remote", "vpn", "tor"],
  researcher: ["research", "osint", "intel", "memory", "forensics", "media"], security: ["security", "cyber", "threat", "forensics", "hub", "headquarters", "mobile"],
  admin: ["headquarters", "approvals", "settings", "tasks", "calendar", "notifications", "dashboard", "briefing", "chat", "calls"], trader: ["trading", "market"],
  analyst: ["intel", "dashboard", "perfmon", "research", "trading", "operations"], aitech: ["agentnet", "agents", "assistant", "operations", "voice", "hub", "files", "automation"],
};
const BUILDING_CREW = { hub: ["Command Operator", "admin"], headquarters: ["Operations Director", "admin"], devstudio: ["Software Engineer", "developer"], aidev: ["AI Developer", "developer"], evolution: ["Platform Developer", "developer"],
  intel: ["Intelligence Analyst", "analyst"], research: ["Research Scientist", "researcher"], automation: ["Automation Engineer", "engineer"], trading: ["Floor Trader", "trader"], market: ["Market Analyst", "analyst"],
  agentnet: ["AI Technician", "aitech"], agents: ["Agent Supervisor", "aitech"], security: ["Security Officer", "security"], cyber: ["Security Analyst", "security"], system: ["Systems Engineer", "engineer"], terminal: ["Systems Developer", "developer"],
  operations: ["Operations Technician", "aitech"], modules: ["Integration Engineer", "engineer"], downloads: ["Data Engineer", "engineer"], vpn: ["Network Engineer", "engineer"], network: ["Network Engineer", "engineer"], tor: ["Privacy Engineer", "engineer"], remote: ["Remote Operations Engineer", "engineer"] };
const TITLES = { developer: ["Software Engineer", "Backend Developer", "Frontend Developer", "Tools Developer", "QA Engineer"], engineer: ["Systems Engineer", "Network Engineer", "Hardware Engineer", "Automation Engineer"],
  researcher: ["Research Scientist", "Data Scientist", "Research Fellow"], security: ["Security Officer", "Patrol Officer", "Access Control Officer"], admin: ["Administrator", "Office Manager", "Coordinator"], trader: ["Floor Trader", "Junior Trader", "Risk Trader"],
  analyst: ["Intelligence Analyst", "Data Analyst", "Market Analyst"], visitor: ["Visitor", "Guest Engineer", "Delegate"], maintenance: ["Maintenance Technician", "Facilities Worker", "Electrician"], aitech: ["AI Technician", "Agent Supervisor", "Model Operator"] };
const DEPT = { central: "Command", development: "Development", network: "Network Operations", security: "Security & Intelligence", entertainment: "Media", business: "Trading & Business", personal: "Personal Services" };
const NAMES1 = ["Ava", "Kai", "Mira", "Noah", "Zoe", "Leo", "Ines", "Ravi", "Tess", "Omar", "Lena", "Jin", "Sara", "Theo", "Nia", "Eli", "Maya", "Finn", "Yuki", "Dara", "Hugo", "Iris", "Jax", "Kira", "Luca", "Mona", "Niko", "Orla", "Pia", "Quin", "Rex", "Suri", "Tomas", "Uma", "Vik", "Wren", "Xan", "Yara", "Zane", "Alma"];
const NAMES2 = ["Okafor", "Lindqvist", "Tanaka", "Moreau", "Singh", "Kowalski", "Reyes", "Haddad", "Novak", "Ito", "Brandt", "Costa", "Varga", "Mbeki", "Ortega", "Petrov", "Larsen", "Khan", "Silva", "Duarte", "Weiss", "Nakamura", "Adler", "Quinn", "Rossi", "Hale", "Idris", "Park", "Fox", "Vale"];
const SHIRT = { developer: [0x7a4dff, 0x5b3dd6, 0x3b2a8f], engineer: [0xff8a2e, 0xe0701a, 0x2a6df4], researcher: [0xe8f3ff, 0x58f0c8, 0xbfe9ff], security: [0x142046, 0x0d2a6b, 0x1a1a3a], admin: [0x3d8bff, 0x7f93b0, 0x294a8a], trader: [0xff4fd8, 0x4a1a6b, 0x1a1a2a],
  analyst: [0x1fb59a, 0x58f0c8, 0x2a6a8a], visitor: [0xffb02e, 0xff5fa8, 0x2fe39b, 0xffffff], maintenance: [0xffd21e, 0xff9d00], aitech: [0x27d7ff, 0xffffff, 0x2a4ac8] };
const PANTS = [0x15183a, 0x23284f, 0x2a2a3a, 0x111a30, 0x3a2a48], SKIN = [0xf1c9a5, 0xd9a07a, 0xb97a52, 0x8a5a3a, 0x5e3a26, 0xffdcc0], HAIR = [0x1a1210, 0x3a2418, 0x6a4a2a, 0xc8a050, 0x8a8a96, 0xd03a8a, 0x2a6aff];
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

// ------------------------------------------------------------------ small priority queue + A*
class Heap { constructor() { this.a = []; } push(k, v) { const a = this.a; a.push([k, v]); let i = a.length - 1; while (i > 0) { const p = (i - 1) >> 1; if (a[p][0] <= a[i][0]) break; [a[p], a[i]] = [a[i], a[p]]; i = p; } }
  pop() { const a = this.a, top = a[0], last = a.pop(); if (a.length) { a[0] = last; let i = 0; for (;;) { let l = 2 * i + 1, r = l + 1, m = i; if (l < a.length && a[l][0] < a[m][0]) m = l; if (r < a.length && a[r][0] < a[m][0]) m = r; if (m === i) break; [a[m], a[i]] = [a[i], a[m]]; i = m; } } return top; } get size() { return this.a.length; } }

export function buildGraph({ districts, pos, footprints, cell = 19 }) {
  const nodes = [], key = new Map(); const spokes = []; const doors = {}, spots = {}, benches = [], meetSpots = {};
  const add = (x, z, o = {}) => { const k = `${Math.round(x * 4)},${Math.round(z * 4)}`; if (key.has(k)) { const n = nodes[key.get(k)]; Object.assign(n, o); return n.i; } const n = { i: nodes.length, x, z, e: [], ...o }; nodes.push(n); key.set(k, n.i); return n.i; };
  const link = (a, b, road = false) => { if (a === b || nodes[a].e.some((e) => e.to === b)) return; const d = Math.hypot(nodes[a].x - nodes[b].x, nodes[a].z - nodes[b].z); nodes[a].e.push({ to: b, d, road }); nodes[b].e.push({ to: a, d, road }); };
  const chain = (list, road = false) => { list.sort((p, q) => p.v - q.v); for (let i = 1; i < list.length; i++) link(list[i - 1].n, list[i].n, road); };
  const buildingNode = (id, nx, nz, w) => { const [bx, bz] = pos[id]; const x = bx + nx * (w / 2 + 1.4), z = bz + nz * (w / 2 + 1.4); doors[id] = { x, z, nx, nz, node: add(x, z, { door: id }) };
    const tx = -nz, tz = nx;                                            // tangent along the building front
    const spot = (name, off, out, pose) => { const sx = x + tx * off + nx * out, sz = z + tz * off + nz * out; const n = add(sx, sz, { spot: id }); link(n, doors[id].node); return { x: sx, z: sz, ry: Math.atan2(-nx, -nz), node: n, pose }; };
    spots[id] = { desks: [spot("d1", -3.6, 1.6, "type"), spot("d2", 3.6, 1.6, "type")], stand: spot("s", 0, 3.2, "stand"), tool: spot("t", 5.8, 2.4, "operate"), meet: spot("m", -6, 3, "meet") }; return doors[id].node; };
  for (const d of districts) {
    if (d.id === "central") {
      const RI = 30, RO = 64, K = 48, inner = [], outer = [];
      for (let k = 0; k < K; k++) { const a = (k / K) * Math.PI * 2; inner.push(add(Math.cos(a) * RI, Math.sin(a) * RI, { ring: "inner" })); outer.push(add(Math.cos(a) * RO, Math.sin(a) * RO, { ring: "outer" })); }
      for (let k = 0; k < K; k++) { link(inner[k], inner[(k + 1) % K]); link(outer[k], outer[(k + 1) % K]); }
      const ids = d.ids.filter((x) => x !== "headquarters"); const nearest = (ring, x, z) => ring.reduce((b, n) => (Math.hypot(nodes[n].x - x, nodes[n].z - z) < Math.hypot(nodes[b].x - x, nodes[b].z - z) ? n : b), ring[0]);
      ids.forEach((id, i) => { const a = (i / ids.length) * Math.PI * 2 - Math.PI / 2, w = footprints[id].w; const dn = buildingNode(id, -Math.cos(a), -Math.sin(a), w); link(dn, nearest(inner, nodes[dn].x, nodes[dn].z));
        const am = ((i + 0.5) / ids.length) * Math.PI * 2 - Math.PI / 2, ii = nearest(inner, Math.cos(am) * RI, Math.sin(am) * RI), oo = nearest(outer, Math.cos(am) * RO, Math.sin(am) * RO), mid = add(Math.cos(am) * 47, Math.sin(am) * 47); link(ii, mid); link(mid, oo); });
      if (footprints.headquarters) { const dn = buildingNode("headquarters", 0, 1, footprints.headquarters.w); link(dn, nearest(inner, 0, 30)); }
      for (let k = 0; k < 12; k++) { const a = (k / 12) * Math.PI * 2 + 0.13, n = add(Math.cos(a) * 24, Math.sin(a) * 24, { bench: true }); link(n, nearest(inner, Math.cos(a) * 30, Math.sin(a) * 30)); benches.push({ node: n, x: nodes[n].x, z: nodes[n].z, ry: a + Math.PI }); }
      const mp = add(0, -22, { meet: "central" }); link(mp, nearest(inner, 0, -30)); meetSpots.central = mp; d.nav = { inner, outer };
    } else {
      const cols = d.cols, rows = d.rows, xl = [], zl = [];
      for (let c = 0; c <= cols; c++) xl.push(d.x + (c - cols / 2) * cell); for (let r = 0; r <= rows; r++) zl.push(d.z + (r - rows / 2) * cell);
      const centresX = d.ids.map((id) => pos[id][0]), centresZ = d.ids.map((id) => pos[id][1]);
      const xs = [...new Set([...xl, ...centresX].map((v) => Math.round(v * 4) / 4))], zs = [...new Set([...zl, ...centresZ].map((v) => Math.round(v * 4) / 4))];
      for (const z of zl) chain(xs.map((x) => ({ v: x, n: add(x, z, { lat: d.id }) })));
      for (const x of xl) chain(zs.map((z) => ({ v: z, n: add(x, z, { lat: d.id }) })));
      for (const id of d.ids) { const dn = buildingNode(id, 0, 1, footprints[id].w), [bx, bz] = pos[id]; const zline = zl.reduce((b, z) => (Math.abs(z - (bz + cell / 2)) < Math.abs(b - (bz + cell / 2)) ? z : b), zl[0]); link(dn, add(bx, zline)); }
      const mid = add(Math.round(d.x / 0.25) * 0.25, zl.reduce((b, z) => (Math.abs(z - d.z) < Math.abs(b - d.z) ? z : b), zl[0]), { meet: d.id }); meetSpots[d.id] = mid;
      const bx0 = xl[0] + 2.2; for (let r = 0; r < rows; r++) { const n = add(bx0, d.z + (r - rows / 2 + 0.5) * cell, { bench: true }); link(n, add(xl[0], d.z + (r - rows / 2 + 0.5) * cell)); benches.push({ node: n, x: nodes[n].x, z: nodes[n].z, ry: Math.PI / 2 }); }
    }
  }
  const central = districts.find((d) => d.id === "central");
  districts.filter((d) => d.id !== "central").forEach((d, si) => {
    const ang = Math.atan2(d.z, d.x), dir = [Math.cos(ang), Math.sin(ang)], dist = Math.hypot(d.x, d.z), r0 = 64, r1 = dist - d.half - 2, prev = [];
    const nearestOuter = central.nav.outer.reduce((b, n) => (Math.hypot(nodes[n].x - dir[0] * 64, nodes[n].z - dir[1] * 64) < Math.hypot(nodes[b].x - dir[0] * 64, nodes[b].z - dir[1] * 64) ? n : b), central.nav.outer[0]);
    let last = nearestOuter; const steps = Math.max(2, Math.round((r1 - r0) / 16));
    for (let s = 1; s <= steps; s++) { const r = r0 + ((r1 - r0) * s) / steps, n = add(dir[0] * r, dir[1] * r, { road: true, ...(s === 1 ? { cross: si } : {}), spoke: si }); link(last, n, true); last = n; prev.push(n); }
    const ex = d.x - dir[0] * (d.half - 6), ez = d.z - dir[1] * (d.half - 6); let best = null; for (const n of nodes) { if (n.lat !== d.id) continue; const q = Math.hypot(n.x - ex, n.z - ez); if (!best || q < best.q) best = { n: n.i, q }; }
    link(last, best.n, true); spokes.push({ si, ang, node: prev[0], dir, last, gate: prev[Math.floor(prev.length / 2)] });
  });
  return { nodes, doors, spots, benches, meetSpots, spokes, gates: spokes.map((s) => s.gate) };
}
export function findPath(g, from, to) {
  if (from === to) return [from];
  const N = g.nodes, dist = new Float64Array(N.length).fill(Infinity), prev = new Int32Array(N.length).fill(-1), h = new Heap(), goal = N[to];
  dist[from] = 0; h.push(0, from);
  while (h.size) { const [, u] = h.pop(); if (u === to) break; for (const e of N[u].e) { const nd = dist[u] + e.d; if (nd < dist[e.to]) { dist[e.to] = nd; prev[e.to] = u; h.push(nd + Math.hypot(N[e.to].x - goal.x, N[e.to].z - goal.z), e.to); } } }
  if (prev[to] < 0) return null; const p = [to]; while (p[0] !== from) p.unshift(prev[p[0]]); return p;
}

// ------------------------------------------------------------------ the simulation
export function createSim({ districts, pos, footprints, names = {}, districtOf = {}, config = {}, rng: rngIn, cell = 19, facts = {} }) {
  let seed = 1234567; const rng = rngIn || (() => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296));
  const cfg = { ...DEFAULTS, ...config, fx: { ...DEFAULTS.fx, ...(config.fx || {}) }, sound: { ...DEFAULTS.sound, ...(config.sound || {}) } };
  const g = buildGraph({ districts, pos, footprints, cell });
  const civicMap = buildCivicMap({ districts, pos });
  const civic = extendGraph(g, civicMap, { rng });
  const dialogue = createDialogue({ rng, config: { frequency: cfg.conversation } });
  const ids = Object.keys(pos);
  const S = { time: 0, hour: cfg.hour, day: 0, npcs: [], convos: [], bubbles: [], feed: [], listeners: [], facts, stats: { conversations: 0, thoughts: 0, events: 0, spawned: 0, lines: 0 }, firedKey: new Set(), selected: null, nextRandom: 60 };
  const pick = (a) => a[Math.floor(rng() * a.length)];
  const nodeAt = (x, z) => { let b = 0, bd = Infinity; for (const n of g.nodes) { const d = (n.x - x) ** 2 + (n.z - z) ** 2; if (d < bd) { bd = d; b = n.i; } } return b; };
  const emit = (ev, data) => S.listeners.forEach((f) => { try { f(ev, data); } catch { /* a listener must never stop the simulation */ } });
  const announce = (msg) => { S.feed.push({ t: S.time, msg }); if (S.feed.length > 12) S.feed.shift(); emit("feed", msg); };

  // ---- roster
  function mkNpc(role, workId, title, i, buddyOf = null) {
    const d = districtOf[workId] || "central", shirts = SHIRT[role] || SHIRT.visitor;
    const night = role === "security" || role === "aitech" || workId === "hub" || workId === "operations";
    const n = { id: `npc${i}`, name: `${pick(NAMES1)} ${pick(NAMES2)}`, role, title: title || pick(TITLES[role]), dept: role === "visitor" ? "Visitor" : role === "maintenance" ? "Facilities" : DEPT[d] || "Command", work: workId, workName: names[workId] || workId,
      outfit: { shirt: pick(shirts), pants: role === "security" ? 0x0c1230 : pick(PANTS), skin: pick(SKIN), hair: role === "security" ? 0x10162f : role === "maintenance" ? 0xffd21e : pick(HAIR), helmet: role === "maintenance" || role === "security", scale: 0.92 + rng() * 0.18 },
      speed: (1.5 + rng() * 0.7), chatty: 0.25 + rng() * 0.75, personality: pick(["friendly", "focused", "chatty", "calm", "curious", "serious"]), threshold: night ? rng() * 0.15 : rng() * 0.92 + 0.08,
      x: 0, z: 0, heading: rng() * 6.28, present: false, alpha: 0, inside: false, state: "idle", activity: "off site", dest: "–", pose: "stand", phase: rng() * 6.28, lane: (rng() - 0.5) * 2.2, tasks: [], cur: null, path: null, seg: 0, t: 0, wait: 0, recent: [], frozen: false, convo: null, thought: 0, buddy: buddyOf, follower: !!buddyOf, node: 0, say: null, task_t: 0, lastAt: -1e9, spotPose: null, spotRy: 0, sitY: 0 };
    return n;
  }
  function buildRoster(count) {
    S.npcs = []; let i = 0; const present = (id) => ids.includes(id);
    const crew = [...ids].filter((id) => BUILDING_CREW[id]); const rolesFor = (id) => Object.entries(ROLE_BUILDINGS).filter(([, b]) => b.includes(id)).map(([r]) => r);
    for (const id of ids) { if (S.npcs.length >= count) break; const c = BUILDING_CREW[id]; const n = c ? mkNpc(c[1], id, c[0], i++) : mkNpc((rolesFor(id)[0] ? pick(rolesFor(id)) : "admin"), id, null, i++); n.anchor = true; S.npcs.push(n); }
    const weights = [["developer", 14], ["engineer", 14], ["researcher", 8], ["security", 12], ["admin", 9], ["trader", 8], ["analyst", 8], ["visitor", 10], ["maintenance", 7], ["aitech", 10]];
    const tw = weights.reduce((s, w) => s + w[1], 0);
    while (S.npcs.length < count) { let r = rng() * tw, role = "admin"; for (const [k, w] of weights) { r -= w; if (r <= 0) { role = k; break; } } const pool = (ROLE_BUILDINGS[role] || ids).filter(present); S.npcs.push(mkNpc(role, role === "maintenance" || role === "visitor" ? pick(ids) : pick(pool.length ? pool : ids), null, i++)); }
    S.npcs.length = Math.min(S.npcs.length, count);
    const free = S.npcs.filter((n) => !n.buddy && !n.anchor); for (const n of free) { if (n.buddy || n.follower || rng() > 0.55) continue; const m = free.find((o) => o !== n && !o.buddy && !o.follower && o.role === n.role); if (m) { m.buddy = n.id; m.follower = true; n.buddy = m.id; m.work = n.work; m.workName = n.workName; m.dept = n.dept; m.threshold = n.threshold; m.speed = n.speed; m.lane = n.lane + (n.lane > 0 ? -0.9 : 0.9); } }
    S.byId = Object.fromEntries(S.npcs.map((n) => [n.id, n]));
  }
  const gate = () => pick(g.gates);
  function place(n, node, alpha = 0) { const N = g.nodes[node]; n.x = N.x + (rng() - 0.5) * 5; n.z = N.z + (rng() - 0.5) * 5; n.node = node; n.alpha = alpha; n.present = true; n.justPlaced = true; n.inside = false; n.path = null; n.cur = null; n.tasks = []; n.state = "walking"; S.stats.spawned++; }

  // ---- tasks / planning
  const go = (n, node, label) => { n.tasks.push({ type: "goto", node, label }); };
  const doorOf = (id) => g.doors[id]?.node;
  function planWork(n) {
    const id = n.work, sp = g.spots[id], r = rng(), role = n.role; const night = phaseOf(S.hour) === "night";
    if (role === "security") { const d = districts[Math.floor(rng() * districts.length)]; const route = [...g.nodes.filter((x) => x.lat === d.id || x.ring === "inner")].sort(() => rng() - 0.5).slice(0, 4).map((x) => x.i); n.tasks.push({ type: "patrol", route, label: `patrolling the ${DEPT[d.id] || d.id} area` }); return; }
    if (role === "visitor") { const t = pick(ids); n.tasks.push({ type: "goto", node: g.spots[t].stand.node, label: `sightseeing near ${names[t] || t}` }, { type: "idle", dur: 6 + rng() * 10, pose: "stand", label: `admiring ${names[t] || t}` }); if (rng() < 0.45) n.tasks.push({ type: "enter", id: t, dur: 15 + rng() * 25, label: `visiting ${names[t] || t}` }); return; }
    if (role === "maintenance") { const t = pick(ids); n.tasks.push({ type: "spot", id: t, spot: "tool", dur: 14 + rng() * 22, pose: "operate", label: `repairing equipment at ${names[t] || t}` }); return; }
    if (r < 0.34) n.tasks.push({ type: "enter", id, dur: 18 + rng() * 40, label: `working inside ${n.workName}` });
    else if (r < 0.62) n.tasks.push({ type: "spot", want: "desk", id, spot: pick(["desk0", "desk1"]), dur: 16 + rng() * 34, pose: "type", label: `typing at a workstation outside ${n.workName}` });
    else if (r < 0.74 && (role === "engineer" || role === "aitech")) n.tasks.push({ type: "spot", id, spot: "tool", dur: 12 + rng() * 22, pose: "operate", label: `operating equipment at ${n.workName}` });
    else if (r < 0.84) n.tasks.push({ type: "spot", id, spot: "stand", dur: 10 + rng() * 18, pose: "display", label: `reviewing a display at ${n.workName}` });
    else { const t = pick(ids); n.tasks.push({ type: "goto", node: doorOf(t), label: `walking to ${names[t] || t}` }, { type: "idle", dur: 3 + rng() * 5, pose: "stand", label: `chatting near ${names[t] || t}` }); }
    if (night && rng() < 0.5) n.tasks.push({ type: "idle", dur: 8 + rng() * 10, pose: "stand", label: "taking a breather" });
  }
  function nextTask(n) {
    const leader = n.follower ? S.byId[n.buddy] : null;
    if (leader?.present && !leader.inside && !n.tasks.length) {                      // a buddy does not plan its own day: it waits for its colleague and then walks the same route
      n.tasks.push({ type: "idle", dur: 1.2, pose: "stand", label: `waiting for ${leader.name}` });
    } else if (!n.tasks.length) {
      planWork(n);
      const f = !n.follower && n.buddy ? S.byId[n.buddy] : null;
      if (f?.present && !f.inside && !f.convo && f.cur?.type !== "leave") f.tasks = n.tasks.map((t) => ({ ...t, route: t.route ? [...t.route] : t.route }));   // the pair shares destinations
    }
    n.cur = n.tasks.shift(); n.task_t = 0; n.t = 0; n.path = null; n.wait = 0;
    const c = n.cur;
    if (c.type === "goto") startPath(n, c.node, c.label); else if (c.type === "enter") startPath(n, doorOf(c.id), `heading to ${names[c.id] || c.id}`); else if (c.type === "spot") { const sp = g.spots[c.id]; const all = { desk0: sp.desks[0], desk1: sp.desks[1], stand: sp.stand, tool: sp.tool, meet: sp.meet }; let name = c.spot; if (S.occ[`${c.id}:${name}`] && S.occ[`${c.id}:${name}`] !== n.id) { name = Object.keys(all).find((k) => k !== "meet" && !S.occ[`${c.id}:${k}`]); if (!name) { n.cur = { type: "enter", id: c.id, dur: c.dur, label: `working inside ${names[c.id] || c.id}` }; startPath(n, doorOf(c.id), `heading to ${names[c.id] || c.id}`); return; } } c.spot = name; c.key = `${c.id}:${name}`; S.occ[c.key] = n.id; c.target = all[name]; c.pose = name === "tool" ? "operate" : name === "stand" ? "display" : "type"; startPath(n, c.target.node, `heading to ${names[c.id] || c.id}`); }
    else if (c.type === "sit") { if (S.occ[`bench:${c.node}`] && S.occ[`bench:${c.node}`] !== n.id) { const free = g.benches.find((b) => !S.occ[`bench:${b.node}`]); if (!free) { n.cur = null; return; } c.node = free.node; c.ry = free.ry; } S.occ[`bench:${c.node}`] = n.id; c.key = `bench:${c.node}`; startPath(n, c.node, "heading to a bench"); } else if (c.type === "meet") startPath(n, c.node, c.label); else if (c.type === "leave") startPath(n, gate(), "heading home");
    else if (c.type === "patrol") { c.i = 0; startPath(n, c.route[0], c.label); }
    else if (c.type === "idle") { n.state = c.type === "follow" ? "walking" : "waiting"; n.activity = c.label || n.activity; n.pose = c.pose || "stand"; }
  }
  function startPath(n, to, label) { const from = nodeAt(n.x, n.z); const p = findPath(g, from, to) || [from, to]; n.pre = { x: n.x, z: n.z }; n.ox = 0; n.oz = 0; n.path = p; n.seg = -1; n.t = 0; n.state = n.cur?.type === "patrol" ? "patrolling" : n.cur?.type === "leave" || n.cur?.type === "meet" ? "travelling" : "walking"; n.activity = label || n.activity; n.dest = names[g.nodes[to]?.door || g.nodes[to]?.spot] || n.cur?.label || `node ${to}`; n.pose = "walk"; }
  function arrive2(n, N) { arrive(n, N); }
  function arrive(n, Nn) {
    const c = n.cur; if (!c) return;
    const N = Nn || g.nodes[n.path[n.path.length - 1]]; n.node = N.i; n.path = null;
    if (c.type === "enter") { n.inside = true; n.state = "working"; n.activity = c.label; n.pose = "stand"; n.dest = n.workName; c.left = c.dur; S.byBuilding[c.id] = (S.byBuilding[c.id] || 0) + 1; }
    else if (c.type === "spot") { n.state = "working"; n.activity = c.label; n.pose = c.pose; n.dest = names[c.id] || c.id; n.heading = c.target.ry; n.slide = { x: c.target.x, z: c.target.z }; c.left = c.dur; }
    else if (c.type === "sit") { const b = g.benches.find((q) => q.node === c.node); if (b) n.slide = { x: b.x, z: b.z }; n.state = "resting"; n.activity = "resting on a bench"; n.pose = "sit"; n.heading = c.ry; c.left = c.dur; }
    else if (c.type === "meet") { n.state = "waiting"; n.activity = c.label; n.pose = "meet"; const k = (S.meetN = (S.meetN || 0) + 1), a = k * 2.399, r = 1.3 + 0.45 * Math.sqrt(k % 14); n.slide = { x: N.x + Math.cos(a) * r, z: N.z + Math.sin(a) * r }; c.left = c.dur; }
    else if (c.type === "leave") { n.present = false; n.alpha = 0; n.cur = null; n.state = "idle"; n.activity = "off site"; return; }
    else if (c.type === "patrol") { c.i++; if (c.i < c.route.length) { startPath(n, c.route[c.i], c.label); return; } n.state = "patrolling"; n.pose = "stand"; c.left = 2; }
    else { n.state = "waiting"; c.left = c.dur || 1; }
  }
  const finish = (n) => { const c = n.cur; if (c?.key && S.occ[c.key] === n.id) delete S.occ[c.key]; if (c?.type === "enter") { n.inside = false; S.byBuilding[c.id] = Math.max(0, (S.byBuilding[c.id] || 1) - 1); const d = g.doors[c.id]; n.x = d.x + (rng() - 0.5) * 1.6; n.z = d.z + (rng() - 0.5) * 1.6; n.node = d.node; } n.cur = null; n.pose = "stand"; n.path = null; };

  // ---- conversations
  const ctxFor = (a, b) => { const bld = a.cur?.id || a.work, dn = districtOf[bld]; return { hour: S.hour, phase: phaseOf(S.hour), district: dn, building: bld, event: S.activeEvent && S.time < S.activeEvent.until ? S.activeEvent.name : null, alert: !!S.facts.alert, facts: S.facts }; };
  function startConvo(a, b, conv, moving) {
    const c = { a, b, lines: conv.lines, i: 0, until: 0, id: conv.id, moving, started: S.time }; S.convos.push(c); a.convo = c; b.convo = c; S.stats.conversations++;
    if (!moving) { a.frozen = b.frozen = true; a.pose = b.pose = "talk"; a.wasState = a.state; b.wasState = b.state; }
    nextLine(c);
  }
  function nextLine(c) {
    const L = c.lines[c.i]; if (!L) return endConvo(c);
    const sp = L.speaker ? c.b : c.a, li = L.speaker ? c.a : c.b; sp.state = "talking"; li.state = "listening"; if (!c.moving) { sp.pose = "talk"; li.pose = "listen"; }
    const dur = 1.8 + L.text.length * 0.05 + rng() * 0.5; c.until = S.time + dur; S.bubbles.push({ npc: sp.id, text: L.text, kind: "speech", start: S.time, until: S.time + dur, conv: c });
    sp.recent.push({ with: li.name, text: L.text, said: true, at: S.time }); li.recent.push({ with: sp.name, text: L.text, said: false, at: S.time }); if (sp.recent.length > 8) sp.recent.shift(); if (li.recent.length > 8) li.recent.shift(); S.stats.lines++;
  }
  function endConvo(c) { for (const n of [c.a, c.b]) { n.convo = null; n.frozen = false; n.state = n.wasState || (n.cur ? "walking" : "idle"); n.pose = n.cur && (n.cur.type === "spot" || n.cur.type === "sit") && !n.path ? n.cur.pose || "stand" : n.path ? "walk" : "stand"; } S.convos = S.convos.filter((x) => x !== c); }
  function tryConversations() {
    if (S.convos.length >= Math.max(1, Math.floor(cfg.maxBubbles / 1.5))) return;
    const cells = new Map(); const live = S.npcs.filter((n) => n.present && !n.inside && n.alpha > 0.8 && !n.convo);
    for (const n of live) { const k = `${Math.floor(n.x / 5)},${Math.floor(n.z / 5)}`; (cells.get(k) || cells.set(k, []).get(k)).push(n); }
    for (const a of live) {
      if (a.convo) continue; const cx = Math.floor(a.x / 5), cz = Math.floor(a.z / 5);
      for (let dx = -1; dx <= 1; dx++) for (let dz = -1; dz <= 1; dz++) for (const b of cells.get(`${cx + dx},${cz + dz}`) || []) {
        if (b === a || b.convo || a.convo || Math.hypot(a.x - b.x, a.z - b.z) > (a.buddy === b.id ? 3.2 : 4.5)) continue;
        const walking = (n) => n.state === "walking" || n.state === "patrolling" || n.state === "travelling"; const buddies = a.buddy === b.id;
        if (buddies && walking(a) && walking(b)) { const conv = dialogue.pick(a, b, ctxFor(a, b), S.time); if (conv) { startConvo(a, b, conv, true); return; } continue; }
        if (a.frozen || b.frozen) continue; const conv = dialogue.pick(a, b, ctxFor(a, b), S.time); if (!conv) continue;
        startConvo(a, b, conv, false); a.heading = Math.atan2(b.x - a.x, b.z - a.z); b.heading = Math.atan2(a.x - b.x, a.z - b.z); return;
      }
    }
  }
  function maybeThought(n) {
    if (!cfg.thoughts || n.convo || n.inside || !n.present || n.alpha < 0.8 || S.time < n.thought) return;
    n.thought = S.time + 30 + rng() * 60; if (rng() > 0.35 || S.bubbles.length >= cfg.maxBubbles) return;
    S.bubbles.push({ npc: n.id, text: dialogue.thought(n, ctxFor(n, n)), kind: "thought", start: S.time, until: S.time + 3.4 }); S.stats.thoughts++;
  }

  // ---- events
  const EVENTS = [
    { h: 7, name: "Morning shift starts", run: () => arrivals(0.35) }, { h: 8, name: "Security patrol change", run: () => group((n) => n.role === "security", "plaza", 25, "patrol briefing") },
    { h: 9.25, name: "New employees arriving", run: () => newHires(3) }, { h: 10.5, name: "Team meeting", run: () => group((n) => n.role === "admin" || n.role === "analyst", "meeting", 35, "attending a team meeting") },
    { h: 12.5, name: "Lunch break", run: () => lunch(0.55) }, { h: 15, name: "Development team discussion", run: () => group((n) => n.role === "developer", "meeting", 35, "in a development team discussion") },
    { h: 16, name: "Security patrol change", run: () => group((n) => n.role === "security", "plaza", 25, "patrol briefing") }, { h: 18, name: "Evening shift change", run: () => evening() },
    { h: 22, name: "Security patrol change", run: () => group((n) => n.role === "security", "plaza", 25, "night patrol briefing") },
  ];
  function fire(name, run) { S.stats.events++; S.activeEvent = { name, until: S.time + 60 }; announce(name); try { run(); } catch (e) { console.error(e); } const speaker = S.npcs.find((n) => n.present && !n.inside && n.alpha > 0.8 && !n.convo); const l = dialogue.eventLine(name); if (speaker && l && cfg.bubbles) S.bubbles.push({ npc: speaker.id, text: l, kind: "speech", start: S.time, until: S.time + 3.5 }); emit("event", name); }
  function interrupt(n, tasks) { if (!n.present || n.inside) return; if (n.convo) endConvo(n.convo); if (n.cur?.key && S.occ[n.cur.key] === n.id) delete S.occ[n.cur.key]; n.tasks = tasks; n.cur = null; n.path = null; }
  function arrivals(frac) { for (const n of S.npcs) if (!n.present && n.threshold < presence(S.hour) && rng() < frac) spawn(n); }
  function lunch(frac) { const bs = g.benches; for (const n of S.npcs) if (n.present && !n.inside && n.role !== "security" && rng() < frac) { const b = pick(bs); interrupt(n, [{ type: "sit", node: b.node, ry: b.ry, dur: 25 + rng() * 25 }]); } }
  function group(filter, where, dur, label) { const members = S.npcs.filter((n) => n.present && !n.inside && filter(n)); if (!members.length) return; const sp = where === "plaza" ? g.meetSpots.central : g.meetSpots[districtOf[members[0].work]] ?? g.meetSpots.central; for (const n of members) interrupt(n, [{ type: "meet", node: sp, dur, label }]); }
  function evening() { for (const n of S.npcs) if (n.present && n.threshold > presence(21) && !n.inside) interrupt(n, [{ type: "leave" }]); }
  function newHires(k) { const pool = S.npcs.filter((n) => !n.present && n.role === "visitor"); for (let i = 0; i < k && i < pool.length; i++) { const n = pool[i]; spawn(n); n.title = "New Employee"; n.tasks = [{ type: "goto", node: doorOf("headquarters") || gate(), label: "reporting to Headquarters" }, { type: "idle", dur: 10, pose: "stand", label: "waiting to be welcomed" }]; } }
  function maintenanceOp() { const crew = S.npcs.filter((n) => n.present && !n.inside && n.role === "maintenance"); if (!crew.length) return; const t = pick(ids); S.activeEvent = { name: "Maintenance operation", until: S.time + 60 }; fireMaint(crew, t); }
  function fireMaint(crew, t) { S.stats.events++; announce(`Maintenance operation at ${names[t] || t}`); for (const n of crew.slice(0, 3)) interrupt(n, [{ type: "spot", id: t, spot: "tool", dur: 30 + rng() * 20, pose: "operate", label: `maintenance operation at ${names[t] || t}` }]); emit("event", "Maintenance operation"); }

  /** Send one on-duty NPC to visibly handle a REAL event that already happened (a tool call, a file operation…).
   * Never invents work: if nobody is present and free, it does nothing and returns null. `excludeIds` lets the
   * caller avoid re-picking an NPC it already has a carried-object visual attached to. */
  function dispatch(buildingId, { label, excludeIds } = {}) {
    if (!g.doors[buildingId]) return null;
    const skip = excludeIds && excludeIds.length ? new Set(excludeIds) : null;
    const pool = S.npcs.filter((n) => n.present && !n.inside && !n.convo && n.cur?.type !== "leave" && (!skip || !skip.has(n.id)));
    if (!pool.length) return null;
    const n = pool.find((x) => x.work === buildingId) || pick(pool);
    interrupt(n, [{ type: "goto", node: doorOf(buildingId), label: label || `heading to ${names[buildingId] || buildingId}` },
                  { type: "idle", dur: 2.4 + rng() * 1.6, pose: "stand", label: label || n.activity }]);
    announce(label || `${n.name} is handling a task at ${names[buildingId] || buildingId}`);
    return n.id;
  }

  function spawn(n) { const gt = gate(); place(n, gt, 0); n.tasks = []; n.activity = "arriving for work"; n.state = "walking"; }
  function syncPopulation() {
    const f = presence(S.hour); const want = (n) => n.threshold <= f && !(n.role === "visitor" && (S.hour < 8 || S.hour > 20));
    let moved = 0;
    for (const n of S.npcs) { if (!n.present && want(n) && moved < 4) { spawn(n); moved++; } else if (n.present && !want(n) && !n.inside && n.cur?.type !== "leave" && moved < 4 && !n.convo) { interrupt(n, [{ type: "leave" }]); moved++; } }
  }

  // ---- lights (traffic)
  const LIGHT_CYCLE = 16;
  const lightState = (si) => { const t = (S.time + si * 2.7) % LIGHT_CYCLE; return t < 7 ? "green" : t < 8 ? "amber" : t < 15 ? "red" : "amber"; };   // for cars on the spoke; pedestrians cross on red

  // ---- main update
  S.byBuilding = {}; S.occ = {};
  function update(dt) {
    dt = Math.min(dt, 0.25); S.time += dt;
    if (cfg.dayNight) { const prev = S.hour; S.hour = (S.hour + dt * (24 / (cfg.dayLength * 60))) % 24; if (S.hour < prev) { S.day++; S.firedKey.clear(); } for (const e of EVENTS) { const k = `${S.day}:${e.h}`; if (!S.firedKey.has(k) && S.hour >= e.h && (S.hour - e.h) < 1.2) { S.firedKey.add(k); fire(e.name, e.run); } } }
    else S.hour = cfg.hour;
    S.syncT = (S.syncT || 0) - dt; if (S.syncT <= 0) { S.syncT = 1; syncPopulation(); }
    if (S.time > S.nextRandom) { S.nextRandom = S.time + 150 + rng() * 150; if (rng() < 0.7) maintenanceOp(); }
    S.convT = (S.convT || 0) - dt; if (S.convT <= 0 && cfg.bubbles !== undefined) { S.convT = 0.6; if (cfg.conversation > 0) tryConversations(); }
    // conversations progress
    for (const c of [...S.convos]) { if (!c.a.present || !c.b.present) { endConvo(c); continue; } if (S.time >= c.until) { c.i++; nextLine(c); } if (!c.moving) { c.a.heading = Math.atan2(c.b.x - c.a.x, c.b.z - c.a.z); c.b.heading = Math.atan2(c.a.x - c.b.x, c.a.z - c.b.z); } }
    S.bubbles = S.bubbles.filter((b) => S.time < b.until + 0.6);
    // spatial hash for separation
    const cells = new Map(); for (const n of S.npcs) if (n.present && !n.inside) { const k = `${Math.floor(n.x / 3)},${Math.floor(n.z / 3)}`; (cells.get(k) || cells.set(k, []).get(k)).push(n); }
    const x0 = new Map(); for (const n of S.npcs) if (n.present && !n.inside) x0.set(n, [n.x, n.z]);
    for (const n of S.npcs) {
      if (!n.present) continue; n.phase += dt * 6;
      n.alpha = clamp(n.alpha + (n.inside ? -dt * 3 : dt * 1.5), 0, 1);
      if (n.inside) { n.cur.left -= dt; if (n.cur.left <= 0) { finish(n); } continue; }
      if (n.convo && n.convo.moving === false) continue;
      maybeThought(n);
      if (!n.cur) { nextTask(n); }
      const c = n.cur; if (!c) continue;
      if (n.path) { // walking along the path; segment -1 is the approach from where the NPC really stands to the first node (so a new path never makes anyone jump)
        const N = g.nodes; const a = n.seg < 0 ? n.pre : N[n.path[n.seg]], b = N[n.path[n.seg + 1]];
        if (!b) { arrive(n); continue; }
        const road = n.seg >= 0 && N[n.path[n.seg]].e.find((e) => e.to === b.i)?.road; const len = Math.hypot(b.x - a.x, b.z - a.z) || 1;
        const crossSeg = n.seg >= 0 && ((a.ring === "outer" && b.cross !== undefined) || (b.ring === "outer" && a.cross !== undefined)), sIdx = crossSeg ? (b.cross !== undefined ? b.cross : a.cross) : -1;
        if (crossSeg && n.t < 0.02 && lightState(sIdx) === "green") { n.wait += dt; n.state = "waiting"; n.pose = "stand"; n.activity = "waiting to cross the road"; separate(n, dt, cells); continue; }   // cars have the green: pedestrians wait
        if (n.state === "waiting" && n.activity === "waiting to cross the road") { n.state = c.type === "leave" || c.type === "meet" ? "travelling" : c.type === "patrol" ? "patrolling" : "walking"; n.activity = c.label || "walking"; }
        const sp = n.speed * cfg.speed * (c.type === "leave" || c.type === "meet" ? 1.15 : 1);
        const hx = Math.sin(n.heading), hz = Math.cos(n.heading); let slow = 1;
        for (let dx = -1; dx <= 1 && slow === 1; dx++) for (let dz = -1; dz <= 1; dz++) for (const o of cells.get(`${Math.floor(n.x / 3) + dx},${Math.floor(n.z / 3) + dz}`) || []) { if (o === n || o.inside) continue; const rx = o.x - n.x, rz = o.z - n.z, d = Math.hypot(rx, rz); if (d < 1.5 && (rx * hx + rz * hz) / (d || 1) > 0.6 && (o.frozen || o.speed < n.speed)) { slow = 0.35; break; } }
        n.t += (sp * slow * dt) / len; n.pose = "walk";
        if (n.t >= 1) { n.seg++; n.t = 0; n.node = b.i; if (n.seg >= n.path.length - 1) { n.path = null; n.x = b.x; n.z = b.z; arrive2(n, b); continue; } }
        const A = n.seg < 0 ? n.pre : N[n.path[n.seg]], B = N[n.path[n.seg + 1]]; const px = A.x + (B.x - A.x) * n.t, pz = A.z + (B.z - A.z) * n.t, ll = Math.hypot(B.x - A.x, B.z - A.z) || 1;
        const want = road ? n.lane + (n.lane > 0 ? 1.4 : -1.4) : n.lane * 0.45; let wx = (-(B.z - A.z) / ll) * want, wz = ((B.x - A.x) / ll) * want;     // the pavement side of this segment
        let ux = 0, uz = 0; for (let dx = -1; dx <= 1; dx++) for (let dz = -1; dz <= 1; dz++) for (const o of cells.get(`${Math.floor(n.x / 3) + dx},${Math.floor(n.z / 3) + dz}`) || []) { if (o === n || o.inside) continue; const rx = n.x - o.x, rz = n.z - o.z, d = Math.hypot(rx, rz); if (d < 1.2) { const w = (1.2 - d) * 2.2; if (d > 0.02) { ux += (rx / d) * w; uz += (rz / d) * w; } else { const sgn = n.id < o.id ? 1 : -1; ux += (-(B.z - A.z) / ll) * w * sgn; uz += ((B.x - A.x) / ll) * w * sgn; } } }
        const um = Math.hypot(ux, uz); if (um > 2.2) { ux = (ux / um) * 2.2; uz = (uz / um) * 2.2; } wx += ux; wz += uz;                                   // sidestep people who are too close
        n.ox = (n.ox || 0) + clamp(wx - (n.ox || 0), -2.6 * dt, 2.6 * dt); n.oz = (n.oz || 0) + clamp(wz - (n.oz || 0), -2.6 * dt, 2.6 * dt);        // eased, so corners and road changes never make anyone jump
        const tx = px + n.ox, tz = pz + n.oz; if (Math.hypot(tx - n.x, tz - n.z) > 0.004) n.heading = Math.atan2(tx - n.x, tz - n.z); n.x = tx; n.z = tz;
      } else if (c.left !== undefined) { if (n.slide) { const dx = n.slide.x - n.x, dz = n.slide.z - n.z, d = Math.hypot(dx, dz); if (d < 0.05) n.slide = null; else { const st = Math.min(d, 2 * dt); n.x += (dx / d) * st; n.z += (dz / d) * st; n.heading = Math.atan2(dx, dz); n.pose = "walk"; } separate(n, dt, cells); } else { separate(n, dt, cells); } c.left -= dt; if (c.left <= 0) finish(n); }
      else if (c.type === "idle" || c.type === "patrol") { c.left = c.left ?? c.dur ?? 1; c.left -= dt; n.activity = c.label || n.activity; if (c.left <= 0) finish(n); }
    }
    capSteps(x0, dt);
  }
  function capSteps(x0, dt) { const cap = 4.2 * dt; for (const [n, p] of x0) { if (!n.present || n.inside || n.justPlaced) { n.justPlaced = false; continue; } const dx = n.x - p[0], dz = n.z - p[1], d = Math.hypot(dx, dz); if (d > cap) { n.x = p[0] + (dx / d) * cap; n.z = p[1] + (dz / d) * cap; } } }
  function separate(n, dt, cells) { for (let dx = -1; dx <= 1; dx++) for (let dz = -1; dz <= 1; dz++) for (const o of cells.get(`${Math.floor(n.x / 3) + dx},${Math.floor(n.z / 3) + dz}`) || []) { if (o === n || o.inside) continue; const rx = n.x - o.x, rz = n.z - o.z, d = Math.hypot(rx, rz); if (d < 0.8) { const q = d > 0.001 ? (0.8 - d) * 3 * dt : 0.02; n.x += (d > 0.001 ? rx / d : Math.cos(n.phase)) * q; n.z += (d > 0.001 ? rz / d : Math.sin(n.phase)) * q; } } }
  function setHour(h) { S.hour = ((h % 24) + 24) % 24; cfg.hour = S.hour; S.syncT = 0; for (let i = 0; i < 40; i++) { S.syncT = 0; syncPopulation(); } for (const n of S.npcs) if (n.present && n.alpha < 1) n.alpha = 1; }

  buildRoster(cfg.population);
  return {
    cfg, graph: g, civicMap, civic, dialogue, state: S, get npcs() { return S.npcs; }, get hour() { return S.hour; }, update, setHour, setPopulation(n) { cfg.population = n; const old = S.npcs; buildRoster(n); for (const o of old) if (o.present) { /* roster rebuilt: previous NPCs leave instantly */ } setHour(S.hour); },
    lightState, lights: g.spokes.map((s) => ({ si: s.si, node: g.nodes[s.node], dir: s.dir })), on(fn) { S.listeners.push(fn); return () => { S.listeners = S.listeners.filter((f) => f !== fn); }; }, setFacts(f) { Object.assign(S.facts, f); },
    announce, dispatch, activeBubbles: () => S.bubbles.filter((b) => S.time >= b.start && S.time < b.until), nodeAt, maintenanceOp,
    phase: () => phaseOf(S.hour), daylight: () => daylight(S.hour), occupancy: (id) => S.byBuilding[id] || 0,
    stats: () => ({ ...S.stats, present: S.npcs.filter((n) => n.present).length, inside: S.npcs.filter((n) => n.inside).length, total: S.npcs.length, states: S.npcs.reduce((m, n) => (n.present && (m[n.state] = (m[n.state] || 0) + 1), m), {}) }),
  };
}
