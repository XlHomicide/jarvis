// JARVIS City layout – pure geometry shared by the renderer (jarvis3d.js) and the simulation tests: where each district and building stands.
export const DCOL = { central: 0x27d7ff, development: 0xa066ff, network: 0x3d8bff, security: 0xff4fd8, entertainment: 0xff5fa8, business: 0xffb02e, personal: 0x58f0c8 };
export const DORDER = ["central", "development", "network", "security", "entertainment", "business", "personal"];
export const CELL = 19, RING = 128;
export const hash = (s) => { let x = 7; for (const c of s) x = (x * 31 + c.charCodeAt(0)) >>> 0; return x; };
/** Footprint width and height of a building (also used by the scene so the simulation's obstacles match what is drawn). */
export const footprint = (id) => { const r = hash(id); return id === "headquarters" ? { w: 18, top: 58 } : { w: 9 + (r % 3), top: 16 + (r % 13) * 1.3 }; };

export function layout(apps) {
  const by = {}; apps.filter((a) => a.building).forEach((a) => (by[a.district] ||= []).push(a));
  const districts = [], pos = {};
  const ds = DORDER.filter((d) => by[d]);
  ds.forEach((d, di) => {
    const list = by[d]; let cx = 0, cz = 0, half, cols = 0, rows = 0;
    if (d !== "central") { const a = ((di - 1) / (ds.length - 1)) * Math.PI * 2 - Math.PI / 2; cx = Math.cos(a) * RING; cz = Math.sin(a) * RING; }
    if (d === "central") {
      const hq = list.find((x) => x.id === "headquarters"), rest = list.filter((x) => x !== hq);
      if (hq) pos[hq.id] = [0, 0];
      rest.forEach((a, i) => { const ang = (i / rest.length) * Math.PI * 2 - Math.PI / 2, r = 47; pos[a.id] = [Math.cos(ang) * r, Math.sin(ang) * r]; });
      half = 66;
    } else {
      cols = Math.ceil(Math.sqrt(list.length * 1.15)); rows = Math.ceil(list.length / cols);
      list.forEach((a, i) => { const c = i % cols, r = Math.floor(i / cols); pos[a.id] = [cx + (c - (cols - 1) / 2) * CELL, cz + (r - (rows - 1) / 2) * CELL]; });
      half = Math.max(cols, rows) * CELL / 2 + 6;
    }
    districts.push({ id: d, name: list[0].district_name, x: cx, z: cz, half, cols, rows, ids: list.map((a) => a.id), color: DCOL[d] || 0x27d7ff });
  });
  return { districts, pos };
}
export function footprints(L) { const f = {}; for (const id of Object.keys(L.pos)) f[id] = footprint(id); return f; }
