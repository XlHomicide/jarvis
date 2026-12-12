// Binds real JARVIS backend events to the living city: when a tool/agent actually runs or a file operation actually
// happens, one on-duty NPC (picked by citysim.js's dispatch(), never invented) visibly carries a small object to the
// relevant building. Every dispatch is triggered by a real, already-published backend event – nothing here plays
// before the event arrives, and nothing here is shown for ambient/background NPC activity (citylife.js), which is
// left untouched and is never mistaken for a real operation.
import { bus } from "./api.js";

// tool name -> a more specific building than its own agent's (most tools fall back to `agent:${agent}`)
const TOOL_BUILDING = { terminal_run: "terminal" };
// agent key -> what kind of object its workers carry
const AGENT_CARRY = { files: "folder", system: "code", research: "document", developer: "code", repos: "code",
  aidev: "code", trading: "report", market: "report", network: "network", security: "shield", cyber: "shield",
  osint: "document", forensics: "document", threat: "shield", database: "record", media: "package",
  mobile: "package", automation: "code", discord: "code", modules: "package", vpn: "network", personal: "document",
  interface: "document" };
const CARRY_SIZE = { folder: [0.7, 0.5, 0.08], code: [0.6, 0.42, 0.06], document: [0.5, 0.65, 0.04],
  report: [0.55, 0.4, 0.05], network: [0.4, 0.4, 0.4], shield: [0.5, 0.55, 0.08], record: [0.45, 0.45, 0.3],
  package: [0.5, 0.5, 0.5] };
const CARRY_COLOR = { folder: 0xffd24d, code: 0x27d7ff, document: 0xe6f3ff, report: 0xff4fd8, network: 0x58f0c8,
  shield: 0xff3b4e, record: 0xa066ff, package: 0xffb02e };
const MAX_CONCURRENT = 4, VISIBLE_MS = 9000;

export function createCityTasks({ THREE, scene, life, cfg }) {
  const root = new THREE.Group(); root.name = "tasks"; scene.add(root);
  const geoms = {}, geo = (k) => (geoms[k] ||= new THREE.BoxGeometry(...(CARRY_SIZE[k] || CARRY_SIZE.package)));
  const mats = {}, mat = (k) => (mats[k] ||= new THREE.MeshStandardMaterial({ color: CARRY_COLOR[k] || 0x27d7ff, emissive: CARRY_COLOR[k] || 0x27d7ff, emissiveIntensity: 0.55, metalness: 0.3, roughness: 0.5 }));
  const active = new Map();   // npcId -> { mesh, until }

  const buildingFor = (agent, tool) => TOOL_BUILDING[tool] || `agent:${agent}`;
  function spawnCarried(npcId, kind) {
    if (active.has(npcId) || active.size >= MAX_CONCURRENT) return;
    const mesh = new THREE.Mesh(geo(kind), mat(kind)); mesh.frustumCulled = false; mesh.visible = false; root.add(mesh);
    active.set(npcId, { mesh, until: performance.now() + VISIBLE_MS });
  }
  function startTask(agent, tool, label) {
    if (!cfg.fx.pedestrians) return;                       // the simulation itself is paused when this is off
    const building = buildingFor(agent, tool);
    if (!life.sim.graph.doors[building]) return;            // nothing drawn for this building right now – skip quietly
    const npcId = life.sim.dispatch(building, { label, excludeIds: [...active.keys()] });
    if (npcId) spawnCarried(npcId, AGENT_CARRY[agent] || "package");
  }

  const offStart = bus.on("agent.start", (d) => { if (d?.agent && d?.tool) startTask(d.agent, d.tool, `heading to handle ${d.tool.replace(/_/g, " ")}`); });
  const offFiles = bus.on("files.op", (d) => { if (d?.op && d.op !== "undo") startTask("files", `file_${d.op}`, `${d.op === "recycle" ? "recycling" : `${d.op}ing`} a file`); });

  function update() {
    const now = performance.now();
    for (const [npcId, t] of [...active]) {
      const n = life.sim.state.byId[npcId];
      if (!n || !n.present || now > t.until) { root.remove(t.mesh); t.mesh.geometry.dispose?.(); active.delete(npcId); continue; }
      t.mesh.visible = true;
      const off = 0.55, h = n.heading;
      t.mesh.position.set(n.x + Math.sin(h) * off, (n._y ?? 0.75) + 1.15, n.z + Math.cos(h) * off);
      t.mesh.rotation.y = h;
    }
  }
  return { update, counts: () => ({ active: active.size }), dispose() { offStart(); offFiles(); for (const [, t] of active) root.remove(t.mesh); scene.remove(root); } };
}
