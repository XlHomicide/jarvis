// Civic town renderer – draws citymap.js's civic map (ring road + spokes, sidewalks, zebra crossings, lamps,
// trees, benches and every shop/home/office/industrial/park lot) using citygeom.js's batcher, so a few hundred
// lots and several kilometres of road/sidewalk cost a handful of draw calls. Exteriors only for this pass:
// interiors (citywalk.js's interiorSpec/mallSpec) are drawn once NPCs actually use them, in a later phase.
import { createBatcher } from "./citygeom.js";
import { PAD } from "./citymap.js";
import { getTheme } from "./citythemes.js";

const FAC_OF = { retail: "shop", food: "shop", fun: "shop", mall: "shop", office: "glass", industrial: "ind", home: "apt", park: "shop" };

function buildLot(b, lot, style) {
  const w = lot.w, d = lot.d, h = lot.h, seed = Math.abs(lot.seed);
  const wall = style.wall[seed % style.wall.length];
  b.begin(lot.x, PAD, lot.z, lot.yaw, seed);
  const doorZ = d / 2;
  if (lot.cat === "home" && lot.kind !== "apartment" && lot.kind !== "restower") {
    b.box("home", 0, h * 0.62 / 2, 0, w, h * 0.62, d, wall);
    b.gable("home", 0, h * 0.62, 0, w * 1.05, d * 1.05, Math.max(1.4, h * 0.3), style.roof, "x");
    b.box("glass", 0, Math.min(h, 2.6) * 0.5, doorZ - 0.08, w * 0.5, Math.min(h, 2.6) * 0.55, 0.12, style.glass, { top: false, bottom: false, sides: true });
  } else if (lot.cat === "park") {
    b.cyl("park", 0, 0, 0, w * 0.42, w * 0.46, h * 0.68, wall, 10);
    b.dome("park", 0, h * 0.68, 0, w * 0.44, style.roof2, 0.55);
  } else if (lot.cat === "industrial") {
    b.box("ind", 0, h / 2, 0, w, h, d, wall);
    b.gable("ind", 0, h, 0, w * 1.02, d * 1.02, Math.max(1.2, h * 0.14), style.roof, "z");
    b.box("door", 0, h * 0.3, doorZ - 0.05, w * 0.4, h * 0.55, 0.1, 0x14161a);
  } else {
    const kind = lot.cat === "office" ? "glass" : "shop";
    b.box("body", 0, h / 2, 0, w, h, d, wall);
    if (style.roofKind !== "flat") b.hip("roof", 0, h, 0, w * 1.02, d * 1.02, Math.max(1, h * 0.1), style.roof); else b.box("roof", 0, h + 0.15, 0, w * 1.02, 0.3, d * 1.02, style.roof2);
    const bandH = Math.min(h - 0.6, lot.cat === "office" ? h * 0.92 : 2.6);
    b.box(kind, 0, bandH / 2 + 0.3, doorZ - 0.1, w * (lot.cat === "office" ? 0.88 : 0.72), bandH, 0.1, style.glass, { top: false, bottom: false, sides: true });
    if (lot.cat !== "office" && lot.cat !== "mall") b.box("awn", 0, 2.75, doorZ + 0.45, w * 0.82, 0.16, 0.95, style.awn[seed % style.awn.length]);
  }
}

function road(b, name, x1, z1, x2, z2, w, color, y = PAD + 0.05) {
  const len = Math.hypot(x2 - x1, z2 - z1); if (len < 0.5) return;
  b.begin((x1 + x2) / 2, y, (z1 + z2) / 2, Math.atan2(x2 - x1, z2 - z1), 0);
  b.floor(name, 0, 0, 0, w, len, color);
}

function matFor(THREE, name) {
  if (name === "asphalt") return new THREE.MeshStandardMaterial({ color: 0x14161c, roughness: 0.9 });
  if (name === "walk") return new THREE.MeshStandardMaterial({ color: 0x33344a, roughness: 0.85 });
  if (name === "mark") return new THREE.MeshBasicMaterial({ color: 0xe8e8f0 });
  if (name === "pole") return new THREE.MeshStandardMaterial({ color: 0x2a2a40, roughness: 0.6, metalness: 0.4 });
  if (name === "lamp") return new THREE.MeshStandardMaterial({ color: 0xffe9b0, emissive: 0xffe9b0, emissiveIntensity: 1.6 });
  if (name === "trunk") return new THREE.MeshStandardMaterial({ color: 0x4a3420, roughness: 0.9 });
  if (name === "leaf") return new THREE.MeshStandardMaterial({ color: 0x2f8a3a, roughness: 0.8 });
  if (name === "bench" || name === "stop") return new THREE.MeshStandardMaterial({ color: 0x8a8f94, roughness: 0.6, metalness: 0.3 });
  if (name === "glass") return new THREE.MeshStandardMaterial({ color: 0xffffff, vertexColors: true, roughness: 0.25, metalness: 0.6, transparent: true, opacity: 0.82 });
  return new THREE.MeshStandardMaterial({ color: 0xffffff, vertexColors: true, roughness: 0.75 });
}

export function createCivicTown({ THREE, scene, civicMap: C }) {
  const root = new THREE.Group(); root.name = "civic-town"; scene.add(root);
  const meshes = {}; let ultra = false, themeNow = "cyberpunk";

  function build(themeId) {
    themeNow = themeId;
    const theme = getTheme(themeId), b = createBatcher({ ao: ultra });
    for (const e of C.roads.edges) { const A = C.roads.nodes[e.a], Bn = C.roads.nodes[e.b]; road(b, "asphalt", A.x, A.z, Bn.x, Bn.z, e.w || C.ROAD_W, theme.palette.asphalt); }
    const seenWalk = new Set();
    for (const l of C.walk.links) { if (l.xw) continue; const k = [l.a, l.b].sort().join("|"); if (seenWalk.has(k)) continue; seenWalk.add(k);
      const A = C.walk.nodes.find((n) => n.key === l.a), Bn = C.walk.nodes.find((n) => n.key === l.b); if (!A || !Bn) continue;
      road(b, "walk", A.x, A.z, Bn.x, Bn.z, C.SW * 0.9, theme.palette.walk, PAD + 0.06); }
    for (const l of C.walk.links) { if (!l.xw) continue; const A = C.walk.nodes.find((n) => n.key === l.a), Bn = C.walk.nodes.find((n) => n.key === l.b); if (!A || !Bn) continue;
      road(b, "mark", A.x, A.z, Bn.x, Bn.z, C.SW * 0.9, 0xe8e8f0, PAD + 0.08); }
    for (const [x, z] of C.lamps) { b.begin(x, PAD, z, 0, 0); b.cyl("pole", 0, 0, 0, 0.1, 0.1, 3.6, 0x2a2a40, 6); b.box("lamp", 0, 3.75, 0, 0.5, 0.3, 0.5, theme.palette.lamp); }
    for (const [x, z] of C.trees) { b.begin(x, PAD, z, 0, 0); b.cyl("trunk", 0, 0, 0, 0.18, 0.22, 1.6, theme.trees.trunk, 6); b.dome("leaf", 0, 1.5, 0, 1.3, theme.trees.leaf, 1); }
    for (const bn of C.benches) { b.begin(bn.x, PAD, bn.z, bn.ry, 0); b.box("bench", 0, 0.45, 0, 1.6, 0.1, 0.5, 0x8a8f94); }
    for (const bs of C.busStops) { b.begin(bs.x, PAD, bs.z, bs.ry, 0); b.box("stop", 0, 1.1, 0, 0.1, 2.2, 1.6, theme.palette.neon, { sides: true, top: false }); }
    for (const lot of C.lotList) buildLot(b, lot, theme.style);
    const geos = b.bake(THREE);
    for (const [name, geo] of Object.entries(geos)) {
      if (meshes[name]) { meshes[name].geometry.dispose(); meshes[name].geometry = geo; }
      else { const m = new THREE.Mesh(geo, matFor(THREE, name)); m.raycast = () => {}; meshes[name] = m; root.add(m); }
      meshes[name].castShadow = meshes[name].receiveShadow = ultra;                                 // Ultra tier only – see citysettings.js
    }
    for (const name of Object.keys(meshes)) if (!geos[name]) { root.remove(meshes[name]); meshes[name].geometry.dispose(); meshes[name].material.dispose(); delete meshes[name]; }
    return b.triangles();
  }
  let triangles = build("cyberpunk");
  return {
    root, apply(themeId) { triangles = build(themeId); },
    /** Ultra tier on/off: rebuilds with baked AO and turns on shadow casting/receiving (shadow map setup itself
     * lives in jarvis3d.js, which owns the renderer and the sun light). */
    setUltra(v) { ultra = !!v; triangles = build(themeNow); },
    setEnvMap(tex) { if (meshes.glass) { meshes.glass.material.envMap = tex || null; meshes.glass.material.envMapIntensity = tex ? 1.1 : 0; meshes.glass.material.needsUpdate = true; } },
    counts: () => ({ lots: C.lotList.length, triangles, meshes: Object.keys(meshes).length }),
    dispose() { scene.remove(root); for (const m of Object.values(meshes)) { m.geometry.dispose(); m.material.dispose(); } },
  };
}
