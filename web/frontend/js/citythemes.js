// City themes – pure DATA (no rendering code). A theme describes the palette, vegetation, lighting bias, environment preset and decoration sets of the
// whole city; citytown.js / jarvis3d.js apply it. Themes never touch buildings' identity, routes, NPCs or schedules. Add a theme with registerTheme({...}).
export const THEMES = {};
export function registerTheme(def) {
  const need = ["id", "name", "description", "env", "palette", "trees", "decor", "light"];
  for (const k of need) if (!(k in def)) throw new Error(`theme is missing "${k}"`);
  for (const k of ["ground", "pad", "walk", "asphalt", "kerb", "grass", "flower", "body", "window", "lamp", "neon", "water", "sky1", "sky2"]) if (def.palette[k] === undefined) throw new Error(`theme ${def.id}: palette.${k} missing`);
  THEMES[def.id] = Object.freeze({ ...def, style: def.style || STYLES[def.id] }); return THEMES[def.id];
}
// Building style data (colours and flavour switches that citybuildings.js reads). Kept apart from the palette so a new theme only has to supply data.
//  fac: [base wall, window pane, [lit window colours], lit probability] per facade type: glass (towers) / apt (apartments) / brick (low commercial) / shop (storefronts) / ind (industrial)
export const STYLES = {
  cyberpunk: { arch: "cyber", fac: { glass: ["#070a22", "#10286a", [0x27d7ff, 0xff4fd8, 0xa066ff], 0.6], apt: ["#0d0b2a", "#20206a", [0xff4fd8, 0x27d7ff, 0xffd24d], 0.5], brick: ["#14102e", "#2a2a7a", [0x27d7ff, 0xff4fd8], 0.55], shop: ["#0a0a26", "#1a3a8a", [0x27d7ff, 0xa066ff, 0xff4fd8], 0.8], ind: ["#10101e", "#1a2a5a", [0xffb02e, 0x27d7ff], 0.4] },
    wall: [0x15123a, 0x1c1750, 0x0f1a44, 0x241848], trim: 0x27d7ff, roof: 0x0a0a22, roof2: 0x15123a, awn: [0xff4fd8, 0x27d7ff, 0xa066ff], sign: { bg: "#06031a", fg: ["#27d7ff", "#ff4fd8", "#ffd24d", "#a066ff"], rim: true, font: "bold {s}px sans-serif" }, glass: 0x1a4a9a, glassOp: 0.38, roofKind: "flat", neon: 1 },
  modern: { arch: "modern", fac: { glass: ["#3a5a78", "#a8cce8", [0xfff2cc, 0xffe6a0], 0.35], apt: ["#d8d2c4", "#6a8aa8", [0xffe6a0, 0xfff2cc], 0.4], brick: ["#9a5a44", "#7a9ab8", [0xffe6a0], 0.4], shop: ["#d0d4d8", "#9ac4e0", [0xfff2cc], 0.7], ind: ["#8a8f94", "#5a7a98", [0xfff2cc], 0.25] },
    wall: [0xd8d2c4, 0xc8ccd0, 0xa8644a, 0xe4e0d8], trim: 0x4a5560, roof: 0x5a6068, roof2: 0x7a8088, awn: [0xc83a3a, 0x2a6ac0, 0x2a9a5a], sign: { bg: "#f4f4f0", fg: ["#c8302a", "#1a5aa8", "#1a8a4a", "#8a3a9a"], rim: false, font: "bold {s}px Helvetica, Arial, sans-serif" }, glass: 0x8ac0e0, glassOp: 0.4, roofKind: "flat", neon: 0 },
  japanese: { arch: "japan", fac: { glass: ["#2a1a38", "#8a5a7a", [0xffc8a0, 0xff7a9a], 0.55], apt: ["#4a3a52", "#a87a8a", [0xffc8a0, 0xffe0b0], 0.55], brick: ["#5a3a3a", "#b88a7a", [0xffc8a0, 0xff9aa0], 0.6], shop: ["#3a2840", "#e0a8a0", [0xffc8a0, 0xff3a6a, 0x58c8ff], 0.85], ind: ["#3a3a44", "#8a8a98", [0xffc8a0], 0.35] },
    wall: [0xe8dcc8, 0x5a3a3a, 0x3a2840, 0xc8b098], trim: 0xff3a6a, roof: 0x3a3a48, roof2: 0x5a2a2a, awn: [0xd8202a, 0xf0f0e8, 0x2a2a5a], sign: { bg: "#1a0a26", fg: ["#ff3a6a", "#ffd24d", "#58c8ff", "#ffffff"], rim: true, font: "bold {s}px 'Noto Sans JP', sans-serif" }, glass: 0xd8a0b8, glassOp: 0.4, roofKind: "pagoda", neon: 1 },
  eco: { arch: "eco", fac: { glass: ["#2a6a4a", "#b8e8d0", [0xe8ffd8, 0xfff2b0], 0.4], apt: ["#e4eed8", "#6aa88a", [0xfff2b0, 0xe8ffd8], 0.4], brick: ["#b8a078", "#8ac0a0", [0xfff2b0], 0.4], shop: ["#d8e8d0", "#a0d8c0", [0xe8ffd8], 0.7], ind: ["#a8b8a0", "#7aa898", [0xe8ffd8], 0.25] },
    wall: [0xe4eed8, 0xc8d8b8, 0xb8a078, 0xf0f0e0], trim: 0x58f0a0, roof: 0x3f9a4a, roof2: 0x6ab060, awn: [0x2a9a5a, 0xe0a030, 0x2a8ab0], sign: { bg: "#f0f8e8", fg: ["#1a7a3a", "#c87a1a", "#1a7aa0", "#6a3a1a"], rim: false, font: "bold {s}px Georgia, serif" }, glass: 0x9ae0c0, glassOp: 0.36, roofKind: "green", neon: 0 },
  industrial: { arch: "industrial", fac: { glass: ["#4a5058", "#7a8a98", [0xffa860, 0xffd890], 0.3], apt: ["#8a7a6a", "#5a6a78", [0xffa860, 0xffd890], 0.35], brick: ["#8a4a3a", "#5a6a78", [0xffa860], 0.3], shop: ["#6a6e74", "#8a9aa8", [0xffa860, 0xffd890], 0.55], ind: ["#7a7e84", "#4a5a68", [0xffa860], 0.2] },
    wall: [0x7a7e84, 0x8a4a3a, 0x9a9488, 0x5a6068], trim: 0xffb02e, roof: 0x4a4e54, roof2: 0x6a6e74, awn: [0xffb02e, 0xc84a2a, 0x2a6ab0], sign: { bg: "#1a1c20", fg: ["#ffb02e", "#f0f0e8", "#ff6a2a", "#7ad0ff"], rim: true, font: "bold {s}px Impact, 'Arial Narrow', sans-serif" }, glass: 0x7a9ab0, glassOp: 0.42, roofKind: "saw", neon: 0 },
  coastal: { arch: "coastal", fac: { glass: ["#7a98b0", "#d0ecf8", [0xfff0c0, 0xffe0a0], 0.35], apt: ["#f4efe4", "#7ab8d8", [0xfff0c0, 0xffe0a0], 0.4], brick: ["#e8d8b8", "#8ac0d8", [0xfff0c0], 0.4], shop: ["#f8f4ea", "#a8d8e8", [0xfff0c0], 0.7], ind: ["#c8d0d4", "#8ab0c8", [0xfff0c0], 0.25] },
    wall: [0xf4efe4, 0xe8d8b8, 0xc8e0e8, 0xf8c8a8], trim: 0x40d0ff, roof: 0xd8663a, roof2: 0xf0f0e8, awn: [0x1a8ac0, 0xff6a8a, 0xf0b030], sign: { bg: "#f8fcff", fg: ["#0a7ab0", "#e8503a", "#0a9a7a", "#f0a010"], rim: false, font: "bold {s}px 'Trebuchet MS', sans-serif" }, glass: 0x70c8e8, glassOp: 0.36, roofKind: "terrace", neon: 0 },
};
export const themeIds = () => Object.keys(THEMES);
export const getTheme = (id) => THEMES[id] || THEMES.cyberpunk;

registerTheme({ id: "cyberpunk", name: "Cyberpunk Metropolis", description: "Neon skyscrapers, glowing signs, holographic ads, dark roads, blue and violet light, neon trees.", env: "night",
  palette: { ground: 0x03041a, pad: 0x0c0a2c, padEmissive: 0.14, walk: 0x1a1d52, asphalt: 0x07081c, kerb: 0x27d7ff, grass: 0x0a2a3a, flower: 0xff4fd8, body: 0x0b0b26, window: 0xffffff, lamp: 0x27d7ff, neon: 0xff4fd8, water: 0x0a3a6a, sky1: "#02030c", sky2: "#17307a" },
  trees: { style: "neon", trunk: 0x1a1f55, leaf: 0x27d7ff, leafEmissive: 0.9, density: 1, height: 1 }, decor: ["neonTubes"], light: { amb: 1, exposure: 1, windowGlow: 1.2 } });
registerTheme({ id: "modern", name: "Modern Metropolis", description: "Realistic glass towers, green parks and street trees, natural city lighting, contemporary shops and homes.", env: "blue",
  palette: { ground: 0x1c2a22, pad: 0x3a4640, padEmissive: 0.02, walk: 0x8a8f94, asphalt: 0x23262c, kerb: 0xc8ccd0, grass: 0x2e6a36, flower: 0xffc83a, body: 0x4a6a8a, window: 0xfff2cc, lamp: 0xffe9b0, neon: 0xffffff, water: 0x2a6a9a, sky1: "#0a2a5a", sky2: "#5a9ad0" },
  trees: { style: "round", trunk: 0x4a3420, leaf: 0x2f8a3a, leafEmissive: 0, density: 1, height: 1 }, decor: [], light: { amb: 1.5, exposure: 1.1, windowGlow: 0.6 } });
registerTheme({ id: "japanese", name: "Japanese Neon City", description: "Multi-storey neon streets, cherry blossom trees, lanterns, torii gates and detailed pedestrian lanes.", env: "neon",
  palette: { ground: 0x14081c, pad: 0x241230, padEmissive: 0.1, walk: 0x4a3a52, asphalt: 0x14101c, kerb: 0xff7ab0, grass: 0x2a5a3a, flower: 0xffb0d0, body: 0x3a2840, window: 0xffc8a0, lamp: 0xff4060, neon: 0xff3a6a, water: 0x3a2a6a, sky1: "#08000f", sky2: "#7a1a5e" },
  trees: { style: "cherry", trunk: 0x3a2418, leaf: 0xffa8c8, leafEmissive: 0.25, density: 1.1, height: 0.95 }, decor: ["lanterns", "gates"], light: { amb: 1, exposure: 1.05, windowGlow: 1.1 } });
registerTheme({ id: "eco", name: "Eco Future City", description: "Green towers, rooftop gardens, vertical forests, solar panels, electric transport and water features.", env: "evening",
  palette: { ground: 0x10281a, pad: 0x1e4a2c, padEmissive: 0.04, walk: 0x9aa890, asphalt: 0x2a3a30, kerb: 0xb8d0a0, grass: 0x3f9a4a, flower: 0xff8a5a, body: 0x3a6a48, window: 0xe8ffd8, lamp: 0xd8ffb0, neon: 0x58f0a0, water: 0x2a9aa0, sky1: "#0a2a4a", sky2: "#e0905a" },
  trees: { style: "eco", trunk: 0x5a4028, leaf: 0x3fb04a, leafEmissive: 0.05, density: 1.5, height: 1.15 }, decor: ["rooftopGardens", "solar"], light: { amb: 1.4, exposure: 1.1, windowGlow: 0.7 } });
registerTheme({ id: "industrial", name: "Industrial City", description: "Factories, warehouses, logistics yards, loading bays, service roads and chimney stacks.", env: "rain",
  palette: { ground: 0x0e0e12, pad: 0x3a3a40, padEmissive: 0.02, walk: 0x5a5a62, asphalt: 0x18181c, kerb: 0xffb02e, grass: 0x3a4a2a, flower: 0xffb02e, body: 0x5a564e, window: 0xffa860, lamp: 0xffa040, neon: 0xff8a2e, water: 0x2a3a4a, sky1: "#06070a", sky2: "#3a3026" },
  trees: { style: "pine", trunk: 0x3a2a1a, leaf: 0x2a4a30, leafEmissive: 0, density: 0.45, height: 0.9 }, decor: ["containers", "stacks"], light: { amb: 0.9, exposure: 1, windowGlow: 0.9 } });
registerTheme({ id: "coastal", name: "Coastal Future City", description: "Waterfront towers, palm trees, a marina, promenades, modern hotels and sea breezes.", env: "evening",
  palette: { ground: 0x0a4a6a, pad: 0xb8a67a, padEmissive: 0.03, walk: 0xd8cfb0, asphalt: 0x2c3036, kerb: 0xf0f0e8, grass: 0x4aa060, flower: 0xff6a8a, body: 0x7a98b0, window: 0xfff0c0, lamp: 0xffe0a0, neon: 0x40d0ff, water: 0x1a8ac0, sky1: "#0a3a7a", sky2: "#ff9a6a" },
  trees: { style: "palm", trunk: 0x8a6a40, leaf: 0x3aa84a, leafEmissive: 0, density: 1.1, height: 1.4 }, decor: ["marina"], light: { amb: 1.5, exposure: 1.15, windowGlow: 0.6 } });
registerTheme({ id: "christmas", name: "Christmas City", description: "Snow-dusted streets, warm gold window light, red and green accents and frosted pine trees.", env: "night",
  palette: { ground: 0xeaf2fa, pad: 0xf4f8ff, padEmissive: 0.02, walk: 0xd8e8f0, asphalt: 0x1a2230, kerb: 0xff3b3b, grass: 0xf0f6f0, flower: 0xd42b2b, body: 0x6b1f1f, window: 0xffd27a, lamp: 0xffd27a, neon: 0xff3b3b, water: 0x4a90c0, sky1: "#040814", sky2: "#1a3a6e" },
  trees: { style: "pine", trunk: 0x3a2a1a, leaf: 0x9fdfae, leafEmissive: 0.1, density: 1.1, height: 1 }, decor: [], light: { amb: 1.1, exposure: 1.05, windowGlow: 1 } });
registerTheme({ id: "halloween", name: "Halloween City", description: "Foggy streets, flickering orange lamplight, purple neon and bare looming trees.", env: "rain",
  palette: { ground: 0x120a10, pad: 0x241018, padEmissive: 0.03, walk: 0x2a1c22, asphalt: 0x0a0608, kerb: 0xff7a1a, grass: 0x1a2a12, flower: 0x8a2be2, body: 0x241530, window: 0xff8a2e, lamp: 0xff6a1a, neon: 0x8a2be2, water: 0x0a2a1a, sky1: "#07020a", sky2: "#2a0a3a" },
  trees: { style: "pine", trunk: 0x1a1008, leaf: 0x1a2a12, leafEmissive: 0, density: 0.6, height: 1.2 }, decor: [], light: { amb: 0.8, exposure: 0.95, windowGlow: 1.3 } });
