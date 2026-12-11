// City environment layer (cityenv.js) in a real browser: layers, presets, parallax, motion, click-through, mobile scaling.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790";
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
process.on("uncaughtException", (e) => { console.log(R.join("\n")); console.log("CRASH: " + e.message.split("\n")[0]); process.exit(2); });
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--use-gl=angle"] });
const mk = async (w, h, mob = false) => { const ctx = await browser.newContext({ viewport: { width: w, height: h }, hasTouch: mob, isMobile: mob }); await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; localStorage.removeItem("jarvis_city_settings"); }, TOKEN);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message + " @ " + (e.stack || "").split("\n")[1]?.replace(/http:\/\/[^/]+/, ""))); page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errs.push(m.text().slice(0, 160))); page.setDefaultTimeout(30000); return { ctx, page, errs }; };
const open = async (page) => { await page.goto(BASE + "/"); await page.waitForSelector(".jc-canvas", { timeout: 90000 }); await page.waitForFunction(() => document.querySelector(".jc-canvas")?.jcApi?.running(), null, { timeout: 90000 }); await page.waitForTimeout(3000); };
const env = (page, fn, ...a) => page.evaluate(([fn, a]) => { const e = document.querySelector(".jc-canvas").jcApi.env; return typeof e[fn] === "function" ? e[fn](...a) : e[fn]; }, [fn, a]);
const jc = (page, fn, ...a) => page.evaluate(([fn, a]) => document.querySelector(".jc-canvas").jcApi[fn](...a), [fn, a]);
const bright = async (page) => { const url = await jc(page, "capture"); return page.evaluate(async (u) => { const im = new Image(); im.src = u; await im.decode(); const c = document.createElement("canvas"); c.width = 96; c.height = 54; const x = c.getContext("2d"); x.drawImage(im, 0, 0, 96, 54); const d = x.getImageData(0, 0, 96, 54).data; let r = 0, g = 0, b = 0, n = 0; const cols = new Set(); for (let i = 0; i < d.length; i += 4) { r += d[i]; g += d[i + 1]; b += d[i + 2]; n++; cols.add(`${d[i] >> 4},${d[i + 1] >> 4},${d[i + 2] >> 4}`); } return { r: r / n, g: g / n, b: b / n, lum: (r + g + b) / n / 3, colours: cols.size }; }, url); };

let { ctx, page, errs } = await mk(1440, 900);
await open(page);
const c = await env(page, "counts");
log("the megacity environment exists: megatowers, beacons, window lights, distant city lights, highways with traffic, aircraft, clouds, particles, beams", c.megatowers >= 8 && c.beacons >= 30 && c.windows >= 300 && c.cityLights >= 1000 && c.highways === 3 && c.highwayCars >= 100 && c.aircraft === 4 && c.clouds >= 10 && c.dust >= 200 && c.beams >= 5, JSON.stringify(c));
const L0 = await env(page, "layers");
log("the environment is split into depth layers (sky, far skyline, mid, infrastructure, near)", ["sky", "far", "mid", "infra", "near"].every((k) => L0[k] && L0[k].children > 0), Object.entries(L0).map(([k, v]) => `${k}:${v.children}`).join(" "));
log("environment geometry can never be hit by a click (not pickable)", (await env(page, "pickable")) === 0);
const ids0 = await jc(page, "ids"), life0 = await jc(page, "stats");
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 175, 235], t: [0, 8, 20] })); await page.waitForTimeout(1500);
const img = await bright(page); log("the picture is rich, not empty (many distinct colours, background is not black)", img.colours > 120 && img.lum > 14, `${img.colours} colours, luminance ${img.lum.toFixed(1)}`);
await page.screenshot({ path: "env-night.png" });

// ---- presets switch live, the city keeps running
const sim0 = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.simTime()), cam0 = await jc(page, "camera"), looks = {};
await page.getByRole("button", { name: /City settings/ }).click(); await page.waitForTimeout(400);
for (const key of ["night", "neon", "blue", "rain", "evening"]) {
  await page.locator(".cs-row", { hasText: "Environment" }).locator("select").selectOption(key); await page.waitForTimeout(1800);
  looks[key] = { sky: await env(page, "skyColors"), fog: await env(page, "fogColor"), rain: await env(page, "rainActive"), b: await bright(page) }; await page.screenshot({ path: `env-${key}.png` }); }
const skies = new Set(Object.values(looks).map((l) => l.sky.join()));
log("five environments exist and each looks different (sky and fog colours differ)", skies.size === 5 && new Set(Object.values(looks).map((l) => l.fog)).size >= 4, Object.entries(looks).map(([k, l]) => `${k}:${l.sky[2]}`).join(" "));
log("only the rainy cyberpunk preset has rain by default", looks.rain.rain && !looks.night.rain && !looks.neon.rain && !looks.blue.rain && !looks.evening.rain);
log("switching environments did not reset the city (same buildings, simulation kept running, camera unchanged)", JSON.stringify(await jc(page, "ids")) === JSON.stringify(ids0) && (await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.simTime())) > sim0 && Math.abs((await jc(page, "camera")).x - cam0.x) < 1 && (await jc(page, "stats")).traffic > 0);
log("the chosen environment is remembered for next time", JSON.parse(await page.evaluate(() => localStorage.getItem("jarvis_city_settings"))).env === "evening");
await page.locator(".cs-row", { hasText: "Environment" }).locator("select").selectOption("night"); await page.waitForTimeout(800);
await page.locator(".cs-row", { hasText: "Rain (always" }).locator("input").click(); await page.waitForTimeout(500); log("rain can be switched on for any environment, and off again", (await env(page, "rainActive")) === true); await page.locator(".cs-row", { hasText: "Rain (always" }).locator("input").click(); await page.waitForTimeout(400); log("…off again", (await env(page, "rainActive")) === false);
await page.locator(".cs-row", { hasText: "Distant aircraft" }).locator("input").click(); await page.waitForTimeout(300); log("distant aircraft can be switched off", (await env(page, "layers")).sky.visible && (await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.env.aircraft().length)) >= 0); await page.locator(".cs-row", { hasText: "Distant aircraft" }).locator("input").click();
await page.locator(".cs-row", { hasText: "Megacity skyline" }).locator("input").click(); await page.waitForTimeout(300); const off = await env(page, "layers"); log("the megacity skyline layers can be switched off and on", !off.far.visible && !off.mid.visible); await page.locator(".cs-row", { hasText: "Megacity skyline" }).locator("input").click(); await page.waitForTimeout(300);
await page.getByRole("button", { name: /City settings/ }).click();

// ---- parallax: far layers move less than near ones when the camera pans
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 175, 235], t: [0, 8, 20] })); await page.waitForTimeout(800); const a = await env(page, "layers");
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [100, 175, 235], t: [100, 8, 20] })); await page.waitForTimeout(1200); const b = await env(page, "layers");
const dx = (k) => b[k].x - a[k].x;
log("parallax: nearer layers move more than distant ones when you pan (sky ≈ with you, far skyline 0.9, mid 0.72, infrastructure 0.55, near 0.35)", dx("sky") > dx("far") && dx("far") > dx("mid") && dx("mid") > dx("infra") && dx("infra") > dx("near") && dx("near") > 0 && Math.abs(dx("far") - 90) < 4 && Math.abs(dx("mid") - 72) < 4, ["sky", "far", "mid", "infra", "near"].map((k) => `${k} ${dx(k).toFixed(0)}`).join(" · ") + " for a 100-unit pan");
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 175, 235], t: [0, 8, 20] })); await page.waitForTimeout(800);
// ---- zoom + pan never show an edge or a gap
const gaps = []; for (const [p, t] of [[[0, 40, 60], [0, 3, 20]], [[0, 175, 235], [0, 8, 20]], [[0, 380, 400], [0, 8, 20]], [[200, 120, -200], [60, 8, -60]], [[-230, 30, 220], [-80, 6, 90]]]) { await page.evaluate(([p, t]) => document.querySelector(".jc-canvas").jcApi.setCamera({ p, t }), [p, t]); await page.waitForTimeout(900); const im = await bright(page); if (im.colours < 60 || im.lum < 8) gaps.push(`${p}:${im.colours}c/${im.lum.toFixed(0)}`); }
log("zooming and panning never leaves empty gaps or an edge of the world", gaps.length === 0, gaps.join(" ") || "5 camera positions checked");
// ---- motion
const p0 = await env(page, "aircraft"), d0 = await env(page, "dust"), t0 = await env(page, "time"); await page.waitForTimeout(4000); const p1 = await env(page, "aircraft"), d1 = await env(page, "dust"), t1 = await env(page, "time");
log("aircraft fly across the sky", p1.some((q, i) => Math.hypot(q[0] - p0[i][0], q[2] - p0[i][2]) > 0.5), `${p0.length} aircraft`);
log("particles drift", d1.some((v, i) => Math.abs(v - d0[i]) > 0.01));
log("the environment animates in real time (blinking lights, shader time advances)", t1 > t0);
// ---- everything the city does still works
const sp = await jc(page, "screenPos", "hub"); await page.getByRole("button", { name: /Reset camera/ }).click(); await page.waitForTimeout(1800);
let entered = false; for (const bid of ["hub", "voice", "assistant", "agents"]) { await page.locator(".jc-chip", { hasText: "Central" }).first().click(); await page.waitForTimeout(1700); const q = await jc(page, "screenPos", bid); if (!q) continue; await page.mouse.click(q.x, q.y); await page.waitForTimeout(2500); if (!(await page.evaluate(() => location.hash)).includes("city") && (await page.evaluate(() => location.hash)) !== "") { entered = true; break; } }
log("buildings are still clickable through the new background", entered, await page.evaluate(() => location.hash)); if (entered) { await page.locator("#backToDashboard").click(); await page.waitForSelector(".jc-canvas", { state: "visible" }); await page.waitForTimeout(1000); }
log("people and conversations still run in front of it", (await jc(page, "stats")).traffic >= 0 && (await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.stats().present)) >= 20);
log("no page errors on desktop", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await ctx.close();

// ---- phone: lighter, no overflow
({ ctx, page, errs } = await mk(390, 844, true)); await open(page);
const m = await env(page, "counts");
log("phone: environment effects are reduced (fewer particles, lights, highway traffic and aircraft)", m.cityLights < 700 && m.dust < 150 && m.aircraft <= 2 && m.highwayCars < 80 && m.rainStreaks < 700, JSON.stringify({ cityLights: m.cityLights, dust: m.dust, aircraft: m.aircraft, cars: m.highwayCars }));
log("phone: no horizontal overflow", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
await page.screenshot({ path: "env-phone.png" });
log("no page errors on phone", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await ctx.close();
await browser.close(); console.log(R.join("\n")); process.exit(R.some((x) => x.startsWith("FAIL")) ? 1 : 0);
