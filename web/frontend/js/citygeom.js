// City geometry batcher – builds many buildings into a handful of merged BufferGeometries (one per material slot) so a whole district costs a few draw calls.
// Primitives are authored in a building's own frame (x across the front, y up from the pad, z toward the street = "front") and are moved into the world by begin(x, y, z, yaw).
// Colours are baked as vertex colours; facade UVs are measured in metres so every storey and bay lines up on every building.
export const TILE_W = 16, TILE_H = 7.2;                     // world size of one facade texture tile (4 bays × 2 storeys)

/** opts.ao: bake a cheap contact-AO approximation into the vertex colours of vertical faces (darker near the
 * ground, fading out by opts.aoHeight) instead of a real-time SSAO pass – zero runtime cost, Ultra-tier only. */
export function createBatcher(opts = {}) {
  const ao = !!opts.ao, aoHeight = opts.aoHeight ?? 2.4, aoMin = opts.aoMin ?? 0.55;
  const slots = {}; let ox = 0, oy = 0, oz = 0, cs = 1, sn = 0, uOff = 0;
  const S = (n) => (slots[n] ||= { p: [], n: [], c: [], u: [], i: [], tris: 0 });
  const tx = (x, z) => x * cs + z * sn + ox, tz = (x, z) => -x * sn + z * cs + oz;                  // rotation about Y (same convention as THREE)
  const nx = (x, z) => x * cs + z * sn, nz = (x, z) => -x * sn + z * cs;
  const rgb = (c) => [((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255];
  /** One planar polygon (3 or 4 points, counter-clockwise seen from the normal side). uv: per-point [u, v] or null. */
  function poly(name, pts, nrm, color, uvs) {
    const s = S(name), base = s.p.length / 3, [r, g, b] = rgb(color), [a, bb, c] = [nx(nrm[0], nrm[2]), nrm[1], nz(nrm[0], nrm[2])];
    const vertical = ao && Math.abs(bb) < 0.5;                                                      // only darken walls, never floors/roofs
    pts.forEach((q, k) => { s.p.push(tx(q[0], q[2]), q[1] + oy, tz(q[0], q[2])); s.n.push(a, bb, c);
      const f = vertical ? aoMin + (1 - aoMin) * Math.min(1, Math.max(0, q[1]) / aoHeight) : 1; s.c.push(r * f, g * f, b * f);
      const t = uvs ? uvs[k] : [0, 0]; s.u.push(t[0], t[1]); });
    s.i.push(base, base + 1, base + 2); s.tris++; if (pts.length === 4) { s.i.push(base, base + 2, base + 3); s.tris++; }
  }
  const uvOf = (u, v) => [u / TILE_W + uOff, v / TILE_H];
  const api = {
    slots,
    /** Start a new building in the world: its local (0,0,0) is the middle of its front-bottom? No: the middle of its footprint at pad level. */
    begin(x, y, z, yaw = 0, seed = 0) { ox = x; oy = y; oz = z; cs = Math.cos(yaw); sn = Math.sin(yaw); uOff = (seed % 4) / 4; },
    /** Axis-aligned box (local frame), centre (cx, cy, cz), size w×h×d. o: {top, bottom, sides:false}. Facade UVs come from metres. */
    box(name, cx, cy, cz, w, h, d, color, o = {}) {
      const x0 = cx - w / 2, x1 = cx + w / 2, y0 = cy - h / 2, y1 = cy + h / 2, z0 = cz - d / 2, z1 = cz + d / 2;
      if (o.sides !== false) {
        poly(name, [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1], color, [uvOf(0, y0), uvOf(w, y0), uvOf(w, y1), uvOf(0, y1)]);
        poly(name, [[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0]], [0, 0, -1], color, [uvOf(0, y0), uvOf(w, y0), uvOf(w, y1), uvOf(0, y1)]);
        poly(name, [[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1]], [1, 0, 0], color, [uvOf(0, y0), uvOf(d, y0), uvOf(d, y1), uvOf(0, y1)]);
        poly(name, [[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0], color, [uvOf(0, y0), uvOf(d, y0), uvOf(d, y1), uvOf(0, y1)]);
      }
      if (o.top !== false) poly(o.topName || name, [[x0, y1, z1], [x1, y1, z1], [x1, y1, z0], [x0, y1, z0]], [0, 1, 0], o.topColor ?? color, [uvOf(0, 0), uvOf(w, 0), uvOf(w, d), uvOf(0, d)]);
      if (o.bottom) poly(name, [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], [0, -1, 0], color, [[0, 0], [1, 0], [1, 1], [0, 1]]);
    },
    /** Gable roof: ridge along local x (axis "x") or z. Sits on y0, spans w×d, rises by h. */
    gable(name, cx, y0, cz, w, d, h, color, axis = "x", o = {}) {
      const x0 = cx - w / 2, x1 = cx + w / 2, z0 = cz - d / 2, z1 = cz + d / 2, yt = y0 + h;
      if (axis === "x") { const k = h / (d / 2), l = Math.hypot(d / 2, h);
        poly(name, [[x0, y0, z1], [x1, y0, z1], [x1, yt, cz], [x0, yt, cz]], [0, d / 2 / l, h / l], color); poly(name, [[x1, y0, z0], [x0, y0, z0], [x0, yt, cz], [x1, yt, cz]], [0, d / 2 / l, -h / l], color);
        if (o.ends !== false) { poly(o.endName || name, [[x1, y0, z1], [x1, y0, z0], [x1, yt, cz]], [1, 0, 0], o.endColor ?? color); poly(o.endName || name, [[x0, y0, z0], [x0, y0, z1], [x0, yt, cz]], [-1, 0, 0], o.endColor ?? color); } void k;
      } else { const l = Math.hypot(w / 2, h);
        poly(name, [[x1, y0, z1], [x1, y0, z0], [cx, yt, z0], [cx, yt, z1]], [h / l, w / 2 / l, 0], color); poly(name, [[x0, y0, z0], [x0, y0, z1], [cx, yt, z1], [cx, yt, z0]], [-h / l, w / 2 / l, 0], color);
        if (o.ends !== false) { poly(o.endName || name, [[x0, y0, z1], [x1, y0, z1], [cx, yt, z1]], [0, 0, 1], o.endColor ?? color); poly(o.endName || name, [[x1, y0, z0], [x0, y0, z0], [cx, yt, z0]], [0, 0, -1], o.endColor ?? color); } }
    },
    /** Four-sided pyramid / hip roof (apex over (cx, cz); top may be a smaller flat ridge of size tw×td). */
    hip(name, cx, y0, cz, w, d, h, color, tw = 0, td = 0) {
      const x0 = cx - w / 2, x1 = cx + w / 2, z0 = cz - d / 2, z1 = cz + d / 2, a = tw / 2, b = td / 2, yt = y0 + h, ln = (dx, dy) => Math.hypot(dx, dy);
      const f = ln(d / 2 - b, h), s = ln(w / 2 - a, h);
      poly(name, [[x0, y0, z1], [x1, y0, z1], [cx + a, yt, cz + b], [cx - a, yt, cz + b]], [0, (d / 2 - b) / f, h / f], color); poly(name, [[x1, y0, z0], [x0, y0, z0], [cx - a, yt, cz - b], [cx + a, yt, cz - b]], [0, (d / 2 - b) / f, -h / f], color);
      poly(name, [[x1, y0, z1], [x1, y0, z0], [cx + a, yt, cz - b], [cx + a, yt, cz + b]], [h / s, (w / 2 - a) / s, 0], color); poly(name, [[x0, y0, z0], [x0, y0, z1], [cx - a, yt, cz + b], [cx - a, yt, cz - b]], [-h / s, (w / 2 - a) / s, 0], color);
      if (tw && td) poly(name, [[cx - a, yt, cz + b], [cx + a, yt, cz + b], [cx + a, yt, cz - b], [cx - a, yt, cz - b]], [0, 1, 0], color);
    },
    /** Upright cylinder / cone frustum around (cx, cz), from y0 up by h. */
    cyl(name, cx, y0, cz, rb, rt, h, color, seg = 12, o = {}) {
      const sl = Math.atan2(rb - rt, h), ny = Math.sin(sl), nr = Math.cos(sl), a0 = o.arc ?? Math.PI * 2;
      for (let k = 0; k < seg; k++) { const p = (k / seg) * a0, q = ((k + 1) / seg) * a0, c0 = Math.cos(p), s0 = Math.sin(p), c1 = Math.cos(q), s1 = Math.sin(q), m = (p + q) / 2;
        const u0 = (p / a0) * rb * 2, u1 = (q / a0) * rb * 2;
        poly(name, [[cx + c0 * rb, y0, cz + s0 * rb], [cx + c1 * rb, y0, cz + s1 * rb], [cx + c1 * rt, y0 + h, cz + s1 * rt], [cx + c0 * rt, y0 + h, cz + s0 * rt]], [Math.cos(m) * nr, ny, Math.sin(m) * nr], color, [uvOf(u0, y0), uvOf(u1, y0), uvOf(u1, y0 + h), uvOf(u0, y0 + h)]);
        if (rt > 0 && o.cap !== false) poly(name, [[cx, y0 + h, cz], [cx + c1 * rt, y0 + h, cz + s1 * rt], [cx + c0 * rt, y0 + h, cz + s0 * rt]], [0, 1, 0], o.capColor ?? color); }
    },
    /** Half sphere (dome) of radius r sitting on y0, squashed vertically by k. */
    dome(name, cx, y0, cz, r, color, k = 1, lat = 5, lon = 14) {
      for (let a = 0; a < lat; a++) for (let b = 0; b < lon; b++) { const p0 = (a / lat) * Math.PI / 2, p1 = ((a + 1) / lat) * Math.PI / 2, t0 = (b / lon) * Math.PI * 2, t1 = ((b + 1) / lon) * Math.PI * 2;
        const P = (p, t) => [cx + Math.cos(p) * Math.cos(t) * r, y0 + Math.sin(p) * r * k, cz + Math.cos(p) * Math.sin(t) * r], m = (p0 + p1) / 2, tm = (t0 + t1) / 2;
        poly(name, a === lat - 1 ? [P(p0, t0), P(p0, t1), P(p1, t1)] : [P(p0, t0), P(p0, t1), P(p1, t1), P(p1, t0)], [Math.cos(m) * Math.cos(tm), Math.sin(m), Math.cos(m) * Math.sin(tm)], color); }
    },
    /** Flat double-sided panel (signs, posters, screens) facing local +z at (cx, cy, cz); uv is [u0, v0, u1, v1] in the atlas. rotY turns it about its own centre. */
    panel(name, cx, cy, cz, w, h, color, uv = [0, 0, 1, 1], rotY = 0, both = true) {
      const c = Math.cos(rotY), s = Math.sin(rotY), P = (dx, dy) => [cx + dx * c, cy + dy, cz - dx * s];
      poly(name, [P(-w / 2, -h / 2), P(w / 2, -h / 2), P(w / 2, h / 2), P(-w / 2, h / 2)], [s * 0 + Math.sin(rotY), 0, Math.cos(rotY)], color, [[uv[0], uv[1]], [uv[2], uv[1]], [uv[2], uv[3]], [uv[0], uv[3]]]);
      if (both) poly(name, [P(w / 2, -h / 2), P(-w / 2, -h / 2), P(-w / 2, h / 2), P(w / 2, h / 2)], [-Math.sin(rotY), 0, -Math.cos(rotY)], color, [[uv[2], uv[1]], [uv[0], uv[1]], [uv[0], uv[3]], [uv[2], uv[3]]]);
    },
    /** Flat ground quad in the XZ plane (decals: road paint, crossings), centre cx,cz, size w (x) × d (z), at height y. */
    floor(name, cx, y, cz, w, d, color) { poly(name, [[cx - w / 2, y, cz + d / 2], [cx + w / 2, y, cz + d / 2], [cx + w / 2, y, cz - d / 2], [cx - w / 2, y, cz - d / 2]], [0, 1, 0], color, [uvOf(0, 0), uvOf(w, 0), uvOf(w, d), uvOf(0, d)]); },
    triangles() { return Object.values(slots).reduce((s, x) => s + x.tris, 0); },
    /** Turn every slot into a THREE.BufferGeometry. */
    bake(THREE) {
      const out = {};
      for (const [k, s] of Object.entries(slots)) { if (!s.i.length) continue; const g = new THREE.BufferGeometry();
        g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(s.p), 3)); g.setAttribute("normal", new THREE.BufferAttribute(new Float32Array(s.n), 3)); g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(s.c), 3)); g.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(s.u), 2));
        g.setIndex(new THREE.BufferAttribute(s.p.length / 3 > 65535 ? new Uint32Array(s.i) : new Uint16Array(s.i), 1)); g.computeBoundingSphere(); out[k] = g; }
      return out;
    },
    clear() { for (const k of Object.keys(slots)) delete slots[k]; },
  };
  return api;
}
