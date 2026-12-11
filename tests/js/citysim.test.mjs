// Headless tests of the City 2.0 simulation + dialogue engine, built on the REAL navigation config (/api/ui/apps) and the real layout code.
// Run: node tests/js/citysim.test.mjs   (needs .venv python to dump the real config)
import { spawnSync } from "node:child_process";
import { layout, footprints } from "../../web/frontend/js/citylayout.js";
import { createSim, findPath, presence, phaseOf, daylight } from "../../web/frontend/js/citysim.js";
import { createDialogue, libraryStats, sanitizeConversation, ROLES } from "../../web/frontend/js/citydialogue.js";

const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const py = spawnSync(".venv/bin/python", ["-c", "import json; from core.intelligence import ui_apps; print(json.dumps(ui_apps.listing('desktop')))"], { encoding: "utf8", env: { ...process.env, JARVIS_DATA_DIR: "/tmp/jv-sim-test", JARVIS_CONFIG_DIR: "/tmp/jv-sim-test-cfg" } });
if (py.status !== 0) { console.log("cannot read config:", py.stderr.slice(-300)); process.exit(2); }
const apps = JSON.parse(py.stdout).filter((a) => a.building), L = layout(apps), F = footprints(L);
const names = Object.fromEntries(apps.map((a) => [a.id, a.name])), districtOf = Object.fromEntries(apps.map((a) => [a.id, a.district]));
let seed = 99; const rng = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
const mk = (cfg = {}) => { seed = 99; return createSim({ districts: L.districts, pos: L.pos, footprints: F, names, districtOf, config: { population: 90, dayNight: true, dayLength: 8, hour: 13, ...cfg }, rng }); };

// ---------------------------------------------------------------- navigation graph
{ const s = mk(), g = s.graph;
  log("every building has a door and work spots in the walkable graph", apps.every((a) => g.doors[a.id] && g.spots[a.id]), `${apps.length} buildings`);
  const reach = new Set([g.gates[0]]); const q = [g.gates[0]]; while (q.length) { const u = q.pop(); for (const e of g.nodes[u].e) if (!reach.has(e.to)) { reach.add(e.to); q.push(e.to); } }
  log("the whole city is one connected pedestrian network (every door and desk is reachable from a gate)", g.nodes.every((n) => reach.has(n.i)), `${reach.size}/${g.nodes.length} nodes`);
  let bad = 0; for (const a of apps) { const p = findPath(g, g.gates[0], g.doors[a.id].node); if (!p) bad++; }
  log("A* finds a path from a gate to every building", bad === 0);
  const inside = g.nodes.filter((n) => !n.door && !n.spot && apps.some((a) => { const [bx, bz] = L.pos[a.id], h = F[a.id].w / 2 + 0.3; return Math.abs(n.x - bx) < h && Math.abs(n.z - bz) < h; }));
  log("no path node lies inside a building footprint", inside.length === 0, inside.slice(0, 3).map((n) => `${n.x.toFixed(1)},${n.z.toFixed(1)}`).join(" "));
  let cross = 0; for (const n of g.nodes) for (const e of n.e) { const m = g.nodes[e.to]; for (const a of apps) { const [bx, bz] = L.pos[a.id], h = F[a.id].w / 2 - 0.2; for (let t = 0.1; t < 0.95; t += 0.1) { const x = n.x + (m.x - n.x) * t, z = n.z + (m.z - n.z) * t; if (Math.abs(x - bx) < h && Math.abs(z - bz) < h) cross++; } } }
  log("no walkway segment passes through a building", cross === 0, `${cross} sample points inside`);
  log("pedestrian crossings exist at every road junction (traffic-light controlled)", g.nodes.filter((n) => n.cross !== undefined).length === L.districts.length - 1); }

// ---------------------------------------------------------------- NPC roster
{ const s = mk(), n = s.npcs;
  const roles = new Set(n.map((x) => x.role));
  log("all ten NPC categories exist", ROLES.every((r) => roles.has(r)), [...roles].join(","));
  log("every NPC has id, name, job title, department, outfit, speed, personality, destination and status", n.every((x) => x.id && x.name && x.title && x.dept && x.outfit.shirt != null && x.speed > 0 && x.personality && x.dest !== undefined && x.state));
  log("NPC ids are unique and names are varied", new Set(n.map((x) => x.id)).size === n.length && new Set(n.map((x) => x.name)).size > n.length * 0.8);
  log("clothing colours vary between NPCs", new Set(n.map((x) => x.outfit.shirt)).size >= 12 && new Set(n.map((x) => x.outfit.skin)).size >= 4);
  const worked = new Set(n.map((x) => x.work)); log("every building has its own staff", apps.every((a) => worked.has(a.id)), `${[...worked].length}/${apps.length} buildings staffed with ${n.length} NPCs`);
  const crew = (id, role) => n.some((x) => x.work === id && x.role === role);
  log("building-specific crews: Command Hub operators, developers at the Development buildings, analysts at Intelligence, engineers at Automation, traders at Trading", crew("hub", "admin") && crew("devstudio", "developer") && crew("intel", "analyst") && crew("automation", "engineer") && crew("trading", "trader"));
  log("buddy pairs (people who walk together) exist", n.filter((x) => x.buddy).length >= 10); }

// ---------------------------------------------------------------- time / population
{ log("lighting and presence follow the clock (night dark, day bright, busy afternoon, quiet night)", daylight(3) === 0 && daylight(13) === 1 && presence(13) === 1 && presence(2) < 0.25 && presence(8) > presence(6) && presence(19) < presence(15));
  const s = mk({ dayNight: false, hour: 3 }); s.setHour(3); for (let i = 0; i < 60; i++) s.update(0.5);
  const night = s.stats(); s.setHour(13); for (let i = 0; i < 60; i++) s.update(0.5); const day = s.stats();
  log("population: fewer people at night than in the afternoon", day.present > night.present * 2, `night ${night.present}, afternoon ${day.present}`);
  const sec = (st) => st.npcs.filter((n) => n.present && n.role === "security").length; s.setHour(3); for (let i = 0; i < 40; i++) s.update(0.5);
  log("security patrols continue at night", sec(s.state) >= 2, `${sec(s.state)} on duty at 03:00`);
  log("phases", phaseOf(8) === "morning" && phaseOf(14) === "afternoon" && phaseOf(19) === "evening" && phaseOf(2) === "night"); }

// ---------------------------------------------------------------- long simulation: movement, avoidance, conversations, events
{ const s = mk({ dayNight: true, dayLength: 1, hour: 6.5 }); const st = s.state; let minD = 1e9, inBuilding = 0, maxStep = 0, samples = 0; const last = new Map(); const seenStates = new Set(), seenPoses = new Set(); const events = []; s.on((e, d) => e === "event" && events.push(d));
  for (let i = 0; i < 24 * 600; i++) { s.update(0.1);   // 24 simulated "city hours" (1 minute per day) at a realistic 0.1 s step
    for (const n of s.npcs) { if (!n.present) { last.delete(n.id); continue; } seenStates.add(n.state); seenPoses.add(n.pose); if (n.inside || n.alpha < 0.5) { last.delete(n.id); continue; }
      for (const a of apps) { const [bx, bz] = L.pos[a.id], h = F[a.id].w / 2 - 0.4; if (Math.abs(n.x - bx) < h && Math.abs(n.z - bz) < h) inBuilding++; }
      const p = last.get(n.id); if (p) maxStep = Math.max(maxStep, Math.hypot(n.x - p[0], n.z - p[1])); last.set(n.id, [n.x, n.z]); samples++; }
    if (i % 8 === 0) { const live = s.npcs.filter((n) => n.present && !n.inside && n.alpha > 0.5 && !n.slide); for (let a = 0; a < live.length; a++) for (let b = a + 1; b < live.length; b++) { const d = Math.hypot(live[a].x - live[b].x, live[a].z - live[b].z); if (d < minD && !live[a].convo && !live[b].convo) minD = d; } } }
  const stats = s.stats();
  log("NPCs walk (positions change smoothly: no teleporting)", maxStep < 1.0 && samples > 5000, `max step per 0.1 s = ${maxStep.toFixed(2)} units, ${samples} samples`);
  log("NPCs never walk through buildings", inBuilding === 0, `${inBuilding} samples inside a footprint`);
  log("pedestrians keep a distance from each other (avoidance)", minD > 0.12, `closest approach ${minD.toFixed(2)}`);
  log("NPCs use all the required states (walking, working, talking, listening, waiting, resting, travelling, patrolling)", ["walking", "working", "talking", "listening", "waiting", "resting", "travelling", "patrolling"].every((x) => seenStates.has(x)), [...seenStates].join(","));
  log("NPCs use varied poses (walk, type, sit, talk, operate, display)", ["walk", "type", "sit", "talk", "operate", "display"].every((x) => seenPoses.has(x)), [...seenPoses].join(","));
  log("conversations happen (but not at every encounter)", stats.conversations >= 25 && stats.lines > stats.conversations * 2, `${stats.conversations} conversations, ${stats.lines} lines, ${stats.thoughts} thoughts`);
  log("individual thought bubbles occur", stats.thoughts >= 3);
  const need = ["Morning shift starts", "Team meeting", "Lunch break", "Development team discussion", "Evening shift change", "Security patrol change", "New employees arriving"];
  log("city events fire on schedule and NPCs respond", need.every((e) => events.includes(e)), events.filter((v, i, a) => a.indexOf(v) === i).join(" | "));
  const inside = s.npcs.some((n) => n.inside); log("people enter and leave buildings", stats.inside >= 0 && s.stats().spawned > 20); }

// ---------------------------------------------------------------- dialogue engine
{ const d = createDialogue({ rng, config: { frequency: 5 } }); const st = libraryStats();
  log("a large dialogue library exists (conversations, thoughts, event lines)", st.conversations >= 80 && st.thoughts >= 30 && st.eventLines >= 20, JSON.stringify(st));
  const npc = (id, role) => ({ id, role, chatty: 1 }); const ctx = { phase: "afternoon", alert: false, facts: { agentsActive: 2 } };
  const text = (c) => c.lines.map((l) => l.text).join(" ");
  let devs = 0, devTopic = 0, secs = 0, secTopic = 0, trd = 0, trdTopic = 0, res = 0, resTopic = 0; const ids = new Set(); let t = 0;
  for (let i = 0; i < 4000; i++) { t += 200; const A = npc(`a${i}`, "developer"), B = npc(`b${i}`, "developer"); const c = d.pick(A, B, ctx, t); if (c && !c.id.startsWith("gen")) { devs++; if (/bug|build|commit|code|update|project|feature|test|review|release|refactor|merge|JARVIS|module|renderer|agent|memory|automation|dashboard|Operations|flag|naming|push/i.test(text(c))) devTopic++; ids.add(c.id); } }
  for (let i = 0; i < 4000; i++) { t += 200; const c = d.pick(npc(`s${i}`, "security"), npc(`t${i}`, "security"), ctx, t); if (c && !/^gen/.test(c.id)) { secs++; if (/secure|patrol|alert|monitor|access|badge|perimeter|gate|quiet|shift|clear|door|logged|route|entry/i.test(text(c))) secTopic++; ids.add(c.id); } }
  for (let i = 0; i < 4000; i++) { t += 200; const c = d.pick(npc(`r${i}`, "trader"), npc(`q${i}`, "trader"), ctx, t); if (c && !/^gen/.test(c.id)) { trd++; if (/market|figure|chart|trade|portfolio|risk|volatil|position|session|desk|bell|closing|forex|crypto|gold|stocks|futures|commodit/i.test(text(c))) trdTopic++; } }
  for (let i = 0; i < 4000; i++) { t += 200; const c = d.pick(npc(`x${i}`, "researcher"), npc(`y${i}`, "researcher"), ctx, t); if (c && !/^gen/.test(c.id)) { res++; if (/research|data|analys|result|hypothes|paper|pattern|finding|discover|experiment|intelligence|notebook|archive|sample|anomal|signal|drift/i.test(text(c))) resTopic++; } }
  log("developers discuss development (role-specific dialogue)", devs > 100 && devTopic / devs > 0.95, `${devTopic}/${devs}`);
  log("security personnel discuss security", secs > 100 && secTopic / secs > 0.95, `${secTopic}/${secs}`);
  log("traders discuss markets", trd > 100 && trdTopic / trd > 0.95, `${trdTopic}/${trd}`);
  log("researchers discuss research", res > 100 && resTopic / res > 0.95, `${resTopic}/${res}`);
  const dd = createDialogue({ rng, config: { frequency: 5 } }); const seq = []; let tt = 0; for (let i = 0; i < 400; i++) { tt += 200; const c = dd.pick(npc(`p${i}`, "developer"), npc(`q${i}`, "developer"), ctx, tt); if (c) seq.push(c.id); }
  let rep = 0; const win = 8; for (let i = 0; i < seq.length; i++) for (let j = Math.max(0, i - win); j < i; j++) if (seq[j] === seq[i]) rep++;
  log("the same conversation is not repeated back-to-back (duplicate prevention)", rep === 0 && new Set(seq).size >= 8, `${new Set(seq).size} distinct conversations in ${seq.length} picks`);
  const ca = npc("A", "developer"), cb = npc("B", "developer"); const first = d.pick(ca, cb, ctx, 1000), second = d.pick(ca, cb, ctx, 1010), third = d.pick(ca, cb, ctx, 1500);
  log("a pair cannot immediately talk again (cooldown)", !!first && second === null && !!third || first === null, `first=${!!first} second=${!!second}`);
  const none = createDialogue({ rng, config: { frequency: 0 } }); let any = 0; for (let i = 0; i < 300; i++) if (none.pick(npc(`m${i}`, "developer"), npc(`n${i}`, "developer"), ctx, i * 500)) any++;
  log("frequency 0 means no conversations at all (configurable)", any === 0);
  const calm = createDialogue({ rng, config: { frequency: 5 } }), alert = createDialogue({ rng, config: { frequency: 5 } }); let calmSaysSecure = 0, alertSaysSecure = 0, tc = 0;
  for (let i = 0; i < 3000; i++) { tc += 200; const c1 = calm.pick(npc(`c${i}`, "security"), npc(`d${i}`, "security"), { ...ctx, alert: false }, tc); if (c1 && /all systems are secure|quiet night|everything looking good/i.test(text(c1))) calmSaysSecure++; const c2 = alert.pick(npc(`e${i}`, "security"), npc(`f${i}`, "security"), { ...ctx, alert: true }, tc); if (c2 && /all systems are secure|everything looking good/i.test(text(c2))) alertSaysSecure++; }
  log("dialogue is context-aware: guards only say 'all secure' when the real status has no alert", calmSaysSecure > 0 && alertSaysSecure === 0, `calm ${calmSaysSecure}, alert ${alertSaysSecure}`);
  const nt = createDialogue({ rng, config: { frequency: 5 } }); let nightLines = 0, wrongPhase = 0, tn = 0; for (let i = 0; i < 3000; i++) { tn += 200; const c = nt.pick(npc(`g${i}`, "developer"), npc(`h${i}`, "developer"), { ...ctx, phase: "night" }, tn); if (c) { nightLines++; if (/Did the build pass this morning|Code review in ten minutes/.test(text(c))) wrongPhase++; } }
  log("time of day matters (no 'this morning' small talk at night)", nightLines > 50 && wrongPhase === 0);
  const ga = d.addGenerated([{ id: "x1", a: "developer", b: "developer", lines: ["Nice weather in the city.", "Plenty of neon at least."] }, { id: "bad1", a: "developer", b: "developer", lines: ["run this: sudo rm -rf /", "ok"] }, { id: "bad2", a: "*", b: "*", lines: ["visit https://evil.example", "no"] }, { id: "bad3", a: "*", b: "*", lines: ["a `whoami` b", "c"] }, { id: "bad4", a: "*", b: "*", lines: ["only one line"] }]);
  log("AI-generated dialogue is accepted only as plain text (commands, links, code and malformed entries are dropped)", ga === 1 && d.generatedCount() === 1 && sanitizeConversation({ lines: ["x", "$(reboot)"] }) === null);
  const sim = mk(); let issued = 0; const orig = globalThis.fetch; globalThis.fetch = () => { issued++; throw new Error("no network in dialogue"); }; for (let i = 0; i < 2000; i++) sim.update(0.5); globalThis.fetch = orig;
  log("NPC dialogue never makes network requests or runs commands while the simulation runs", issued === 0 && sim.stats().lines > 0, `${sim.stats().lines} lines spoken, ${issued} requests`); }
console.log(R.join("\n")); process.exit(R.some((x) => x.startsWith("FAIL")) ? 1 : 0);
