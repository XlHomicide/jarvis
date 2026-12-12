// Civic city map – pure geometry and data (no renderer, no DOM) for everything around the JARVIS districts: an outer ring boulevard, nine civic districts
// (shopping, mall, residential ×2, business, technology, entertainment, park & waterfront, industrial), their streets, blocks, lots, sidewalks, crossings,
// bus stops, parking bays, benches, trees and lamps. citybuildings.js draws it, citywalk.js and cityroads.js turn it into the pedestrian and vehicle networks.
// Every lot, street and crossing is data here; nothing in this file is random between runs.
export const RING_R = 206, ROAD_W = 10, SW = 6.5, HALF = 48, PERI = 46.5, LOT0 = 16.5, LOT1 = 35.5, DIST_R = 292, PAD = 0.75;
const hash = (s) => { let x = 7; for (const c of String(s)) x = (x * 31 + c.charCodeAt(0)) >>> 0; return x; };

/** What each kind of lot is. cat drives behaviour; w×d is the footprint, h the roof height; jobs = staff positions; open = opening hours; cap = residents. */
export const KINDS = {
  // retail
  convenience: { label: "Convenience Store", cat: "retail", w: 12, d: 11, h: 6, jobs: 2, open: [6, 23], inter: "shop" }, supermarket: { label: "Supermarket", cat: "retail", w: 15, d: 14, h: 7, jobs: 4, open: [7, 22], inter: "market" },
  clothing: { label: "Clothing Store", cat: "retail", w: 12, d: 11, h: 6, jobs: 3, open: [9, 20], inter: "shop" }, techstore: { label: "Technology Store", cat: "retail", w: 12, d: 11, h: 6.5, jobs: 3, open: [9, 20], inter: "shop" },
  electronics: { label: "Electronics Shop", cat: "retail", w: 13, d: 12, h: 6.5, jobs: 3, open: [9, 20], inter: "shop" }, furniture: { label: "Furniture Shop", cat: "retail", w: 15, d: 13, h: 7, jobs: 3, open: [9, 19], inter: "shop" },
  phoneshop: { label: "Phone Shop", cat: "retail", w: 10, d: 10, h: 6, jobs: 2, open: [9, 20], inter: "shop" }, retail: { label: "General Store", cat: "retail", w: 12, d: 12, h: 6, jobs: 2, open: [9, 20], inter: "shop" },
  // food and drink
  coffee: { label: "Coffee Shop", cat: "food", w: 10, d: 10, h: 5.5, jobs: 3, open: [6, 19], inter: "cafe" }, cafe: { label: "Cafe", cat: "food", w: 11, d: 10, h: 5.5, jobs: 3, open: [7, 22], inter: "cafe" },
  restaurant: { label: "Restaurant", cat: "food", w: 13, d: 12, h: 6, jobs: 4, open: [11, 23], inter: "dining" }, fastfood: { label: "Fast Food", cat: "food", w: 12, d: 11, h: 6, jobs: 3, open: [8, 24], inter: "dining" },
  bakery: { label: "Bakery", cat: "food", w: 10, d: 10, h: 5.5, jobs: 2, open: [6, 17], inter: "cafe" }, bar: { label: "Bar", cat: "food", w: 12, d: 11, h: 6, jobs: 3, open: [16, 26], inter: "dining" },
  foodcourt: { label: "Food Court", cat: "food", w: 15, d: 14, h: 5, jobs: 4, open: [10, 22], inter: "court", open_air: true },
  // entertainment and sport
  cinema: { label: "Cinema", cat: "fun", w: 15, d: 15, h: 11, jobs: 4, open: [12, 25], inter: "foyer" }, bowling: { label: "Bowling Alley", cat: "fun", w: 15, d: 14, h: 8, jobs: 3, open: [12, 25], inter: "lanes" },
  arcade: { label: "Arcade", cat: "fun", w: 13, d: 12, h: 6.5, jobs: 2, open: [11, 25], inter: "arcade" }, entcentre: { label: "Entertainment Centre", cat: "fun", w: 15, d: 15, h: 12, jobs: 4, open: [11, 25], inter: "foyer" },
  gym: { label: "Gym", cat: "fun", w: 14, d: 13, h: 7, jobs: 3, open: [5, 23], inter: "gym" }, sports: { label: "Sports Centre", cat: "fun", w: 15, d: 15, h: 11, jobs: 3, open: [7, 22], inter: "gym" },
  // homes
  apartment: { label: "Apartment Block", cat: "home", w: 12, d: 12, h: 22, floors: 6, cap: 10 }, house: { label: "Modern House", cat: "home", w: 11, d: 11, h: 8, floors: 2, cap: 3 },
  townhouse: { label: "Townhouses", cat: "home", w: 14, d: 10, h: 11, floors: 3, cap: 6 }, restower: { label: "Residential Tower", cat: "home", w: 11, d: 11, h: 52, floors: 16, cap: 22 },
  localshop: { label: "Local Shop", cat: "retail", w: 10, d: 10, h: 5.5, jobs: 2, open: [7, 21], inter: "shop" },
  // offices and technology
  skyscraper: { label: "Office Tower", cat: "office", w: 12, d: 12, h: 74, jobs: 12, open: [7, 20], inter: "lobby" }, corphq: { label: "Corporate Headquarters", cat: "office", w: 14, d: 14, h: 62, jobs: 14, open: [7, 20], inter: "lobby" },
  bizcentre: { label: "Business Centre", cat: "office", w: 14, d: 13, h: 28, jobs: 8, open: [7, 20], inter: "lobby" }, finance: { label: "Financial Offices", cat: "office", w: 12, d: 12, h: 68, jobs: 12, open: [7, 20], inter: "lobby" },
  conference: { label: "Conference Centre", cat: "office", w: 15, d: 14, h: 15, jobs: 6, open: [8, 21], inter: "lobby" }, techoffice: { label: "Technology Offices", cat: "office", w: 13, d: 13, h: 30, jobs: 10, open: [7, 21], inter: "lobby" },
  research: { label: "Research Building", cat: "office", w: 14, d: 13, h: 17, jobs: 8, open: [7, 21], inter: "lobby" }, engineering: { label: "Engineering Building", cat: "office", w: 15, d: 13, h: 14, jobs: 8, open: [7, 20], inter: "lobby" },
  datacentre: { label: "Data Centre", cat: "office", w: 14, d: 12, h: 12, jobs: 5, open: [0, 24], inter: "lobby" },
  // industry
  warehouse: { label: "Warehouse", cat: "industrial", w: 15, d: 15, h: 11, jobs: 6, open: [6, 22], inter: "yard" }, factory: { label: "Factory", cat: "industrial", w: 15, d: 14, h: 15, jobs: 8, open: [5, 23], inter: "yard" },
  logistics: { label: "Logistics Centre", cat: "industrial", w: 15, d: 15, h: 11, jobs: 7, open: [0, 24], inter: "yard" },
  // parks and public
  greenhouse: { label: "Botanical Gardens", cat: "park", w: 15, d: 15, h: 9, jobs: 2, open: [8, 20], inter: "garden" }, pavilion: { label: "Park Pavilion", cat: "park", w: 10, d: 10, h: 6, jobs: 0, open: [0, 24] },
  mall: { label: "Galleria Shopping Mall", cat: "mall", w: 52, d: 34, h: 15, jobs: 24, open: [9, 22], inter: "mall" },
};
export const FAVOURITE_CATS = ["food", "retail", "fun", "park", "mall"];

const NAMES = {
  convenience: ["QuickMart", "Corner Stop", "24/7 Express"], supermarket: ["FreshWay Market", "Grand Grocer", "Harvest Hall"], clothing: ["Thread & Co", "Urban Wear", "Atelier Nine"], techstore: ["Byte Shop", "Circuit House", "TechNova"],
  electronics: ["Volt Electronics", "Gadget Hub", "Ampere & Sons"], furniture: ["Home Haven", "Form & Frame", "Nest Furniture"], phoneshop: ["Signal Phones", "CellPoint", "Ring Ring"], retail: ["City General", "Everything Store", "Bazaar"],
  coffee: ["Bean There", "Roast Lab", "Daily Grind"], cafe: ["Cafe Lumen", "The Terrace", "Cafe Aurora"], restaurant: ["Saffron Kitchen", "Blue Plate", "Ember Grill"], fastfood: ["Burger Rocket", "Quick Bites", "Wrap Star"],
  bakery: ["Golden Crust", "Rise Bakery", "Flour & Fire"], bar: ["The Neon Fox", "Last Orders", "Copper Tap"], foodcourt: ["Plaza Food Court", "Street Eats"], cinema: ["Starlight Cinema", "Orbit Screens"], bowling: ["Strike Zone", "Pin Palace"],
  arcade: ["Pixel Arcade", "Level Up"], entcentre: ["Fun Factory", "Entertainment Centre"], gym: ["PulseFit Gym", "Iron Works"], sports: ["City Sports Centre", "Arena Sports"], apartment: ["Park View Apartments", "Skyline Court", "Linden Flats", "Meridian Court"],
  house: ["Garden House", "Willow House", "Oak House", "Maple House"], townhouse: ["Terrace Row", "Mews Houses", "Brook Terrace"], restower: ["Horizon Tower", "Skyline Residences", "Aurora Tower"], localshop: ["Local Grocer", "Corner Deli", "Neighbourhood Shop"],
  skyscraper: ["Apex Tower", "Zenith Tower", "Meridian Tower", "Atlas Tower"], corphq: ["Orion Corporation", "Helix Group HQ", "Nova Industries HQ"], bizcentre: ["Capital Business Centre", "Union Business Centre"], finance: ["Sterling Financial", "Bluechip Bank"],
  conference: ["Summit Conference Centre", "Congress Hall"], techoffice: ["Quantum Labs", "Datastream Offices", "Photon Tech", "Cobalt Software"], research: ["Helix Research", "Frontier Research Institute"], engineering: ["Forge Engineering", "Kinetic Engineering"],
  datacentre: ["CoreData Centre", "Vault Data"], warehouse: ["Atlas Warehouse", "Depot 7", "Stockroom 12", "Cargo Store"], factory: ["Ironworks Factory", "Assembly Works", "Foundry 9"], logistics: ["Swiftline Logistics", "Hub Freight"],
  greenhouse: ["Botanical Gardens"], pavilion: ["Park Pavilion"], mall: ["Galleria Mall"],
};

// ---------------------------------------------------------------- district templates: 4 blocks ((+,+) (−,+) (+,−) (−,−)) × 4 lots (near/near, far/near, near/far, far/far)
const T = (a, b, c, d) => [a, b, c, d];
export const TEMPLATES = {
  shopping: { name: "Shopping District", ang: 30, color: 0xffb02e, blocks: [T("convenience", "supermarket", "clothing", "techstore"), T("electronics", "furniture", "phoneshop", "retail"), T("coffee", "restaurant", "bakery", "fastfood"), T("foodcourt", "bar", "cafe", "clothing")] },
  mall: { name: "Galleria Mall District", ang: 0, color: 0xff5fa8, mall: true },
  residentialA: { name: "Residential District", ang: 150, color: 0x58f0c8, blocks: [T("apartment", "house", "townhouse", "localshop"), T("house", "house", "townhouse", "house"), T("restower", "apartment", "house", "townhouse"), T("apartment", "townhouse", "house", "apartment")], play: [1, 2] },
  residentialB: { name: "Garden Quarter", ang: 210, color: 0x7ad06a, blocks: [T("house", "townhouse", "house", "house"), T("apartment", "restower", "townhouse", "apartment"), T("townhouse", "house", "localshop", "house"), T("house", "apartment", "house", "townhouse")], play: [0, 3] },
  business: { name: "Business District", ang: -30, color: 0x3d8bff, blocks: [T("skyscraper", "corphq", "finance", "bizcentre"), T("skyscraper", "finance", "conference", "skyscraper"), T("corphq", "bizcentre", "skyscraper", "finance"), T("finance", "skyscraper", "bizcentre", "conference")] },
  technology: { name: "Technology District", ang: -90, color: 0xa066ff, blocks: [T("techoffice", "research", "engineering", "datacentre"), T("techoffice", "techoffice", "research", "engineering"), T("research", "datacentre", "techoffice", "techoffice"), T("engineering", "techoffice", "research", "datacentre")] },
  entertainment: { name: "Entertainment District", ang: 90, color: 0xff4fd8, blocks: [T("cinema", "bowling", "arcade", "restaurant"), T("entcentre", "gym", "bar", "cafe"), T("sports", "fastfood", "cinema", "coffee"), T("arcade", "restaurant", "bowling", "bar")] },
  park: { name: "Central Park & Waterfront", ang: 120, color: 0x2fe39b, park: true },
  industrial: { name: "Industrial District", ang: 240, color: 0xff8a2e, blocks: [T("warehouse", "factory", "logistics", "warehouse"), T("factory", "warehouse", "warehouse", "logistics"), T("logistics", "factory", "factory", "warehouse"), T("warehouse", "logistics", "warehouse", "factory")] },
};
export const DISTRICT_ORDER = ["shopping", "mall", "business", "technology", "entertainment", "residentialA", "residentialB", "park", "industrial"];

const BLOCKS = [[1, 1], [-1, 1], [1, -1], [-1, -1]];
const LOTPOS = [[LOT0, LOT0], [LOT1, LOT0], [LOT0, LOT1], [LOT1, LOT1]];            // (iu, iv) of the four lots in a block: [near,near] [far,near] [near,far] [far,far]
const LOTFACE = [[0, -1], [0, -1], [-1, 0], [0, 1]];                                     // in (su,sv)-relative terms: nu = nu*su, nv = nv*sv

/** Build the complete civic map. `L` is the existing JARVIS layout (districts + pos) so connectors can leave from every JARVIS district. */
export function buildCivicMap(L) {
  const districts = [], lots = {}, lotList = [], sidewalks = [], xwalks = [], bays = [], benches = [], busStops = [], plazas = [], ponds = [], fountains = [], playgrounds = [], gardens = [], parkingLots = [];
  const RN = [], RE = [], junctions = {}, Wn = new Map(), Wl = [];              // road nodes / edges, pedestrian nodes / links
  const rnode = (key, x, z, o = {}) => { let n = RN.find((q) => q.key === key); if (!n) { n = { i: RN.length, key, x, z, arms: [], ...o }; RN.push(n); } else Object.assign(n, o); return n; };
  const redge = (a, b, o = {}) => { const A = RN[a.i], B = RN[b.i], len = Math.hypot(A.x - B.x, A.z - B.z); const e = { i: RE.length, a: a.i, b: b.i, len, dx: (B.x - A.x) / len, dz: (B.z - A.z) / len, w: ROAD_W, ...o }; RE.push(e); A.arms.push(e.i); B.arms.push(e.i); return e; };
  const wnode = (key, x, z, o = {}) => { let n = Wn.get(key); if (!n) { n = { key, x, z, ...o }; Wn.set(key, n); } else Object.assign(n, o); return n; };
  const wlink = (a, b, o = {}) => { if (a && b && a.key !== b.key) Wl.push({ a: a.key, b: b.key, ...o }); };
  const polar = (r, ang) => [Math.cos(ang) * r, Math.sin(ang) * r];

  // ---------------------------------------------------------------- the outer ring boulevard (vehicles) and its two sidewalks (people)
  const STEP = 5, NR = 360 / STEP, rad = (d) => (d * Math.PI) / 180;
  const spokeAng = new Set(Object.values(TEMPLATES).map((t) => ((t.ang % 360) + 360) % 360));
  const connAng = new Set(L.districts.filter((d) => d.id !== "central").map((d) => ((Math.round((Math.atan2(d.z, d.x) * 180) / Math.PI) % 360) + 360) % 360));
  const lat = Math.asin(SW / (RING_R + SW));                                       // angular offset of an avenue's sidewalk line on the outer ring sidewalk
  const latIn = Math.asin(SW / (RING_R - SW));
  const ringKey = (deg) => `R${deg}`;
  for (let k = 0; k < NR; k++) { const deg = k * STEP, [x, z] = polar(RING_R, rad(deg)); rnode(ringKey(deg), x, z, { ring: true, deg }); }
  for (let k = 0; k < NR; k++) redge(RN.find((q) => q.key === ringKey(k * STEP)), RN.find((q) => q.key === ringKey(((k + 1) % NR) * STEP)), { ring: true });
  // sidewalk rings: a node every 5°, except at avenues/connectors where the node pair straddles the road (the gap between them is a crossing)
  const sideRing = (r, prefix, offs, angs) => { const keys = []; for (let k = 0; k < NR; k++) { const deg = k * STEP;
      if (angs.has(deg)) { const [x1, z1] = polar(r, rad(deg) - offs), [x2, z2] = polar(r, rad(deg) + offs); keys.push(wnode(`${prefix}${deg}a`, x1, z1, { ringside: prefix }), wnode(`${prefix}${deg}b`, x2, z2, { ringside: prefix })); }
      else { const [x, z] = polar(r, rad(deg)); keys.push(wnode(`${prefix}${deg}`, x, z, { ringside: prefix })); } }
    keys.forEach((n, i) => { const m = keys[(i + 1) % keys.length]; const cross = n.key.endsWith("a") && m.key === n.key.slice(0, -1) + "b"; wlink(n, m, cross ? { xw: { node: ringKey(+n.key.slice(prefix.length, -1)), arm: "side" } } : {}); }); };
  sideRing(RING_R + SW, "ro", lat, spokeAng); sideRing(RING_R - SW, "ri", latIn, connAng);

  const sigOf = (key, armKind) => ({ node: key, arm: armKind });
  // ---------------------------------------------------------------- JARVIS connectors: a road + sidewalks from the ring to every JARVIS district
  const connectors = [];
  for (const d of L.districts.filter((q) => q.id !== "central")) {
    const ang = Math.atan2(d.z, d.x), deg = ((Math.round((ang * 180) / Math.PI) % 360) + 360) % 360, dir = [Math.cos(ang), Math.sin(ang)], dist = Math.hypot(d.x, d.z), exit = dist + d.half / Math.max(Math.abs(dir[0]), Math.abs(dir[1])) - 2;
    const R = RN.find((q) => q.key === ringKey(deg)), end = rnode(`C${d.id}`, dir[0] * exit, dir[1] * exit, { turn: true, connector: d.id }); redge(R, end, { connector: d.id });
    const V = [-dir[1], dir[0]], inner = [];
    for (const s of [-1, 1]) { const from = wnode(`ri${deg}${s < 0 ? "a" : "b"}`), pts = [from]; const r0 = RING_R - SW - 2, r1 = exit - 4, n = Math.max(2, Math.round((r0 - r1 > 0 ? 0 : r1 - r0) / 14)); void n;
      const steps = Math.max(2, Math.round((r0 - r1) / 14)); for (let k = 1; k <= steps; k++) { const r = RING_R - SW - ((RING_R - SW - r1) * k) / steps; pts.push(wnode(`cn${d.id}${s}${k}`, dir[0] * r + V[0] * SW * s, dir[1] * r + V[1] * SW * s)); }
      for (let k = 1; k < pts.length; k++) wlink(pts[k - 1], pts[k]); inner.push(pts[pts.length - 1]); }
    // outward end joins the JARVIS district's own pedestrian lattice (done by citywalk, which knows the lattice nodes)
    connectors.push({ id: d.id, deg, end: [end.x, end.z], dir, ends: inner.map((n) => n.key), exit });
  }

  // ---------------------------------------------------------------- civic districts
  for (const id of DISTRICT_ORDER) {
    const tpl = TEMPLATES[id], ang = rad(tpl.ang), deg = ((tpl.ang % 360) + 360) % 360, U = [Math.cos(ang), Math.sin(ang)], Vv = [-Math.sin(ang), Math.cos(ang)], half = tpl.mall ? 58 : HALF;
    const cx = U[0] * DIST_R, cz = U[1] * DIST_R, W = (u, v) => [cx + U[0] * u + Vv[0] * v, cz + U[1] * u + Vv[1] * v];
    const D = { id, name: tpl.name, kind: tpl.mall ? "mall" : tpl.park ? "park" : id.replace(/[AB]$/, ""), x: cx, z: cz, ang, half, U, V: Vv, color: tpl.color, lots: [], deg, W, play: tpl.play || [] }; districts.push(D);
    const R = RN.find((q) => q.key === ringKey(deg)), jc = rnode(`J${id}`, cx, cz), [pxn, pzn] = W(-(half - 1.5), 0);
    const pel = rnode(`P${id}`, pxn, pzn, { pelican: true }), uEnd = rnode(`EU${id}`, ...W(half - 5, 0), { turn: true }), vp = rnode(`EV+${id}`, ...W(0, half - 5), { turn: true }), vm = rnode(`EV-${id}`, ...W(0, -(half - 5)), { turn: true });
    const av = redge(R, pel, { avenue: id }), main1 = redge(pel, jc, { street: "main", district: id }), main2 = redge(jc, uEnd, { street: "main", district: id }), cross1 = tpl.mall ? null : redge(jc, vp, { street: "cross", district: id }), cross2 = tpl.mall ? null : redge(jc, vm, { street: "cross", district: id });
    void av; const edgeFor = { main1, main2, cross1, cross2 };
    // helpers to put a bay (parking / drop-off) beside a street: which edge, distance along it from its start, which side (+1/-1) of its direction
    const mainBay = (u, side) => { const e = u < 0 ? main1 : main2, s = u < 0 ? u + (half - 1.5) : u; return { edge: e.i, s, side, world: W(u, 0) }; };
    const crossBay = (v, side) => { const e = v > 0 ? cross1 : cross2; return { edge: e.i, s: Math.abs(v), side, world: W(0, v) }; };
    // ---- pedestrian lattice of the district: main sidewalks (v = ±SW), cross sidewalks (u = ±SW), perimeter walk (±PERI) and the avenue sidewalks out to the ring
    const key = (a, b) => `${id}:${a}:${b}`, node = (u, v, o) => wnode(key(Math.round(u * 10), Math.round(v * 10)), ...W(u, v), { district: id, ...o });
    const P = half - 1.5, mall = !!tpl.mall;
    for (const s of [-1, 1]) {
      // main sidewalk v = s*SW : avenue part (ring → district edge), then through the district
      const avLen = DIST_R - half - RING_R - SW, nAv = Math.max(2, Math.round(avLen / 14)), line = [wnode(`ro${deg}${s < 0 ? "a" : "b"}`)];
      for (let k = 1; k <= nAv; k++) line.push(wnode(`av${id}${s}${k}`, ...(() => { const r = RING_R + SW + (avLen * k) / nAv, p = [U[0] * r + Vv[0] * SW * s, U[1] * r + Vv[1] * SW * s]; return p; })()));
      const mline = mall ? [node(-P, SW * s), node(-SW, SW * s), node(SW, SW * s), node(8, SW * s)] : [node(-P, SW * s), node(-SW, SW * s), node(SW, SW * s), node(P, SW * s)];
      line.push(mline[0]); for (let k = 1; k < line.length; k++) wlink(line[k - 1], line[k]); for (let k = 1; k < mline.length; k++) wlink(mline[k - 1], mline[k]);
      // cross sidewalk u = s*SW
      if (!mall) { const cline = [-P, -SW, SW, P].map((v) => node(SW * s, v)); for (let k = 1; k < cline.length; k++) wlink(cline[k - 1], cline[k]); }
    }
    const c = (su, sv) => node(SW * su, SW * sv);
    // crossings of the two streets at the centre junction (people wait until that street's traffic is stopped)
    for (const su of [-1, 1]) if (!mall || su < 0) wlink(c(su, -1), c(su, 1), { xw: sigOf(jc.key, "main") });
    if (!mall) for (const sv of [-1, 1]) wlink(c(-1, sv), c(1, sv), { xw: sigOf(jc.key, "cross") });
    if (connAng.has(deg)) for (const sd of ["a", "b"]) wlink(wnode(`ro${deg}${sd}`), wnode(`ri${deg}${sd}`), { xw: sigOf(R.key, "side") });
    // perimeter loop; where the avenue passes through it, the link is a signalled crossing
    if (!mall) {
      const per = [[node(-P, -P), node(-P, -SW), node(-P, SW), node(-P, P)], [node(-P, P), node(-SW, P), node(SW, P), node(P, P)], [node(P, P), node(P, SW), node(P, -SW), node(P, -P)], [node(P, -P), node(SW, -P), node(-SW, -P), node(-P, -P)]];
      per.forEach((line, li) => { for (let k = 1; k < line.length; k++) wlink(line[k - 1], line[k], li === 0 && k === 2 ? { xw: sigOf(pel.key, "road") } : {}); });
    } else {                                                          // mall: a promenade round the building, joined to the avenue's sidewalks at the entrance plaza
      const pr = [[8, -P], [8, -SW], [8, SW], [8, P], [P, P], [P, -P], [8, -P]].map(([u, v]) => node(u, v)); for (let k = 1; k < pr.length; k++) wlink(pr[k - 1], pr[k]);
      wlink(node(-P, -SW), node(-P, -P)); wlink(node(-P, SW), node(-P, P)); wlink(node(-P, -P), node(8, -P)); wlink(node(-P, P), node(8, P));
    }
    const lotDefs = [];
    if (tpl.blocks) {
      tpl.blocks.forEach((kinds, bi) => { const [su, sv] = BLOCKS[bi]; kinds.forEach((kind, li) => { if (li === 3 && (tpl.play || []).includes(bi)) return; const [pu, pv] = LOTPOS[li], [fu, fv] = LOTFACE[li]; lotDefs.push({ kind, u: su * pu, v: sv * pv, n: [fu * su, fv * sv], bi, li, su, sv }); }); });
    } else if (tpl.mall) {
      lotDefs.push({ kind: "mall", u: 28, v: 0, n: [-1, 0], bi: 0, li: 0, su: 1, sv: 1, big: true });
      lotDefs.push({ kind: "coffee", u: -14, v: -18, n: [0, 1], bi: 1, li: 0, su: 1, sv: 1 }, { kind: "fastfood", u: -14, v: 18, n: [0, -1], bi: 1, li: 1, su: 1, sv: 1 });
    } else if (tpl.park) {
      lotDefs.push({ kind: "greenhouse", u: -26, v: 26, n: [1, 0], bi: 1, li: 0, su: -1, sv: 1 }, { kind: "pavilion", u: 26, v: -26, n: [-1, 0], bi: 2, li: 3, su: 1, sv: -1 }, { kind: "cafe", u: -26, v: -39, n: [0, 1], bi: 3, li: 0, su: -1, sv: -1 });
    }
    const used = {};
    lotDefs.forEach((ld, i) => {
      const K = KINDS[ld.kind], lid = `${id}.${i}`, names = NAMES[ld.kind] || [K.label], nm = names[(used[ld.kind] = (used[ld.kind] || 0) + 1) - 1] || `${names[(used[ld.kind] - 1) % names.length]} ${used[ld.kind]}`;
      const [x, z] = W(ld.u, ld.v), nrm = [U[0] * ld.n[0] + Vv[0] * ld.n[1], U[1] * ld.n[0] + Vv[1] * ld.n[1]], yaw = Math.atan2(nrm[0], nrm[1]), seed = hash(lid);
      let h = K.h; if (K.cat === "office" || ld.kind === "restower") h = K.h * (0.82 + (seed % 7) * 0.06); if (K.cat === "home" && K.floors && ld.kind === "apartment") h = K.h * (0.85 + (seed % 4) * 0.1);
      const doorD = K.d / 2 + 1.3, door = { x: x + nrm[0] * doorD, z: z + nrm[1] * doorD, nx: nrm[0], nz: nrm[1] };
      // bay in front of the lot (parking / drop-off) on the street that the lot faces
      let bay = null; if (!tpl.mall && !tpl.park && ld.li !== 3) bay = ld.li === 2 ? crossBay(ld.v, -ld.su) : mainBay(ld.u, -ld.sv);
      if (tpl.mall) bay = ld.kind === "mall" ? mainBay(-3, 1) : mainBay(ld.u, ld.v < 0 ? -1 : 1);
      if (tpl.park) bay = ld.kind === "greenhouse" ? crossBay(ld.v, -1) : null;
      const lot = { id: lid, name: nm, kind: ld.kind, cat: K.cat, label: K.label, district: id, x, z, yaw, n: nrm, w: ld.big ? K.w : K.w, d: K.d, h, floors: K.floors || Math.max(1, Math.round(h / 4)), seed, door, bay, jobs: K.jobs || 0, cap: K.cap || 0, open: K.open || null, inter: K.inter || null, big: !!ld.big, u: ld.u, v: ld.v, block: ld.bi, li: ld.li };
      lots[lid] = lot; lotList.push(lot); D.lots.push(lid); if (bay) bays.push({ lot: lid, ...bay });
    });
    // ---- park, plazas, playgrounds, fountains, ponds: open lots inside the blocks (no building)
    if (tpl.park) {
      ponds.push({ district: id, ...mk(W, 1, 1, "lake"), ring: 15.5 }); gardens.push({ district: id, ...mk(W, -1, 1, "garden"), ring: 12.5 }); plazas.push({ district: id, ...mk(W, -1, -1, "plaza"), ring: 7 }); plazas.push({ district: id, ...mk(W, 1, -1, "meadow"), ring: 9 });
      fountains.push({ district: id, x: W(-26, -26)[0], z: W(-26, -26)[1] }); playgrounds.push({ district: id, x: W(40, -40)[0], z: W(40, -40)[1], ry: ang });
    }
    if (tpl.blocks && D.play.length) for (const bi of D.play) { const [su, sv] = BLOCKS[bi], p = W(su * LOT1, sv * LOT1); playgrounds.push({ district: id, x: p[0], z: p[1], ry: ang, lotLi: 3 }); }
    if (tpl.mall) { parkingLots.push({ district: id, rows: [[-16, 12, -46, -20, 1], [-16, 12, 20, 46, 1]], bayList: [] }); }
    if (tpl.blocks && id === "shopping") { plazas.push({ district: id, x: W(0, 0)[0], z: W(0, 0)[1], r: 7, kind: "square" }); }
    // bus stop on the ring beside each avenue
    const bs = W(-half - 8, 0); void bs;
  }
  // bus stops: on the outer ring sidewalk next to every avenue junction (people) with the stop position on the ring road (buses)
  for (const D of districts) { const a = rad(D.deg) + lat * 2.2, [sx, sz] = polar(RING_R + SW + 1.6, a), ry = a; busStops.push({ id: `bus${D.id}`, district: D.id, x: sx, z: sz, ry, deg: D.deg, ringKey: ringKey((D.deg + 5) % 360), node: wnode(`bs${D.id}`, ...polar(RING_R + SW, a), { busStop: true }).key }); const bk = busStops[busStops.length - 1]; const ro = wnode(`ro${(D.deg + 5) % 360}`); wlink(wnode(bk.node), ro); }
  // benches and street trees/lamps along every sidewalk link that is not a crossing
  const WN = (k) => Wn.get(k), spans = [], seen = new Set();
  for (const l of Wl) { if (l.xw) continue; const a = WN(l.a), b = WN(l.b); if (!a || !b) continue; const len = Math.hypot(a.x - b.x, a.z - b.z); if (len < 3) continue; const k = [l.a, l.b].sort().join("|"); if (seen.has(k)) continue; seen.add(k); spans.push([a, b, len, a.ringside ? 1 : 0]); }
  const trees = [], lamps = []; let q = 0;
  for (const [a, b, len, ringSide] of spans) {
    const ux = (b.x - a.x) / len, uz = (b.z - a.z) / len, nx = -uz, nz = ux;
    for (let d = 6; d < len - 4; d += 10) { const side = ((q++) % 2) * 2 - 1, off = 2.2 * side; trees.push([a.x + ux * d + nx * off, a.z + uz * d + nz * off]); }
    for (let d = 3; d < len - 2; d += 22) lamps.push([a.x + ux * d - nx * 1.6, a.z + uz * d - nz * 1.6]);
  }
  const bsides = []; for (const D of districts) for (const s of [-1, 1]) for (const d of [-26, 26]) { const p = D.W(d, s * (SW + 1.3)); benches.push({ x: p[0], z: p[1], ry: Math.atan2(-s * Vv0(D)[0], -s * Vv0(D)[1]), district: D.id }); } void bsides;
  // ---------------------------------------------------------------- finish
  for (const D of districts) { delete D.W; }
  const info = { RING_R, ROAD_W, SW, HALF, PERI };
  return { ...info, districts, lots, lotList, roads: { nodes: RN, edges: RE }, walk: { nodes: [...Wn.values()], links: Wl }, xwalks, bays, busStops, benches, plazas, ponds, fountains, playgrounds, gardens, parkingLots, connectors, trees, lamps, spokeAngles: [...spokeAng], outerRadius: DIST_R + 62 };
}
function Vv0(D) { return D.V; }
// open-block descriptor for park districts: the block (su,sv)'s centre and size in world space
function mk(W, su, sv, type) { const c = W(su * 26, sv * 26); return { type, x: c[0], z: c[1], size: 36, su, sv }; }

export function lotsOf(map, cat) { return map.lotList.filter((l) => l.cat === cat); }
export const lotRect = (l, m = 0) => ({ x: l.x, z: l.z, w: l.w + m, d: l.d + m, yaw: l.yaw });
/** Is a world point inside any civic building footprint (+margin)? Used by tests and tree/lamp placement. */
export function insideLot(map, x, z, m = 0) {
  for (const l of map.lotList) { const dx = x - l.x, dz = z - l.z, c = Math.cos(-l.yaw), s = Math.sin(-l.yaw), lx = dx * c + dz * s, lz = -dx * s + dz * c; if (Math.abs(lx) < l.w / 2 + m && Math.abs(lz) < l.d / 2 + m) return l; }
  return null;
}
