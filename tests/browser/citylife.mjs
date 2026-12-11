// JARVIS City 2.0 – the living city in a real browser (software WebGL) against the real backend: people, bubbles, selection, day/night, events,
// traffic lights, settings, persistence and performance. Dialogue/NPC behaviour itself is also covered headlessly by tests/js/citysim.test.mjs.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790";
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
process.on("uncaughtException", (e) => { console.log(R.join("\n")); console.log("CRASH: " + e.message.split("\n")[0]); process.exit(2); });
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--use-gl=angle"] });
const mk = async (w, h, mob = false) => { const ctx = await browser.newContext({ viewport: { width: w, height: h }, hasTouch: mob, isMobile: mob }); await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message + " @ " + (e.stack || "").split("\n")[1]?.replace(/http:\/\/[^/]+/, ""))); page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errs.push(m.text().slice(0, 160))); page.setDefaultTimeout(30000); return { ctx, page, errs }; };
const open = async (page) => { await page.goto(BASE + "/"); await page.waitForSelector(".jc-canvas", { timeout: 90000 }); await page.waitForFunction(() => document.querySelector(".jc-canvas")?.jcApi?.running(), null, { timeout: 90000 }); await page.waitForTimeout(2500); };
const life = (page, fn, ...a) => page.evaluate(([fn, a]) => { const l = document.querySelector(".jc-canvas").jcApi.life; return typeof l[fn] === "function" ? l[fn](...a) : l[fn]; }, [fn, a]);
const until = async (fn, ms = 20000) => { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await new Promise((r) => setTimeout(r, 200)); } return false; };

let { ctx, page, errs } = await mk(1440, 900);
await page.addInitScript(() => { if (!sessionStorage.getItem("cleared")) { localStorage.removeItem("jarvis_city_settings"); sessionStorage.setItem("cleared", "1"); } });   // start clean once; a reload must keep what the user saved
await open(page);
{ const lb = page.locator(".jc-bar button", { hasText: /Low power/ }); if (/off/i.test(await lb.innerText())) { await lb.click(); await page.waitForTimeout(800); await lb.click(); await page.waitForTimeout(1200); } }   // an explicit "high quality" choice: the automatic governor then stays out of the way on this slow software renderer
const st = await life(page, "stats");
log("the city is populated: people, cars, building screens, hologram ads and furniture exist", st.present >= 50 && st.cars >= 20 && st.screens >= 5 && st.ads === 4 && st.props === 49, JSON.stringify({ present: st.present, cars: st.cars, screens: st.screens, ads: st.ads }));
log("a large dialogue library is loaded in the browser", (await life(page, "librarySize")) >= 80);
// ---- movement
const a0 = await life(page, "npcs"); await page.waitForTimeout(3000); const a1 = await life(page, "npcs");
const moved = a1.filter((n, i) => n.present && a0[i].present && !n.inside && Math.hypot(n.x - a0[i].x, n.z - a0[i].z) > 1.5).length, speeds = a1.map((n, i) => Math.hypot(n.x - a0[i].x, n.z - a0[i].z) / 3).filter((v) => v < 50);
log("people are really walking about (positions change over time)", moved >= 15, `${moved} of ${a1.filter((n) => n.present).length} moved more than 1.5 units in 3 s`);
log("walking speed is believable (no teleporting)", Math.max(...speeds) < 6, `max ${Math.max(...speeds).toFixed(1)} units/s`);
let inside = 0; for (let i = 0; i < 25; i++) { await life(page, "fastForward", 8); inside += await life(page, "footprintCheck"); }
log("nobody ever walks through a building (25 samples over 200 simulated seconds, real scene geometry)", inside === 0, `${inside} violations`);
// ---- bubbles (zoomed in on the plaza: bubbles are deliberately hidden when zoomed far out)
await life(page, "setHour", 11); await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [10, 38, 60], t: [0, 3, 16] })); await page.waitForTimeout(1500);
let maxB = 0; const texts = new Set(), kinds = new Set();
for (let i = 0; i < 90; i++) { await page.waitForTimeout(400); const bs = await life(page, "bubbles"); maxB = Math.max(maxB, bs.length); for (const b of bs) { texts.add(b.text); kinds.add(b.kind); } }
log("speech bubbles appear naturally, with varied text", texts.size >= 4 && kinds.has("speech"), `${texts.size} distinct texts, kinds ${[...kinds].join(",")}`);
log("individual thought bubbles appear too", kinds.has("thought") || (await life(page, "stats")).thoughts > 0, `thoughts ${(await life(page, "stats")).thoughts}`);
log("the number of simultaneous bubbles is limited (default 6)", maxB > 0 && maxB <= 6, `max ${maxB}`);
await life(page, "setHour", 11); await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [10, 34, 56], t: [0, 3, 18] })); await page.waitForTimeout(1500);
const pos = await page.evaluate(async () => { const l = document.querySelector(".jc-canvas").jcApi.life; const end = Date.now() + 30000; while (Date.now() < end) { for (const b of l.bubbles().filter((x) => x.shown && x.kind === "speech")) { const s = l.npcScreen(b.npc); if (s) return { b, s }; } await new Promise((r) => setTimeout(r, 120)); } return null; });
log("a speech bubble sits above its speaker and points at them (screen position check)", !!pos && Math.abs(pos.b.x - pos.s.x) < 60 && pos.b.y < pos.s.y + 6, pos ? `bubble bottom ${pos.b.y.toFixed(0)} vs head ${pos.s.y.toFixed(0)}, dx ${(pos.b.x - pos.s.x).toFixed(0)}` : "none visible");
const b0 = pos?.b; if (b0) { const f0 = await life(page, "npcScreen", b0.npc); await page.waitForTimeout(600); const bs = await life(page, "bubbles"); const same = bs.find((x) => x.text === b0.text); log("the bubble follows its NPC as they walk (it stays attached)", !same || Math.abs(same.x - ((await life(page, "npcScreen", b0.npc))?.x ?? same.x)) < 70); }
// conversation structure from the live simulation: alternating speakers
const conv = await page.evaluate(async () => { const l = document.querySelector(".jc-canvas").jcApi.life, byConv = new Map(); for (let i = 0; i < 1500; i++) { l.fastForward(0.5, 0.1); for (const b of l.sim.state.bubbles) if (b.conv && b.kind === "speech") { const a = byConv.get(b.conv) || []; if (!a.some((x) => x.text === b.text)) a.push({ npc: b.npc, text: b.text }); byConv.set(b.conv, a); } } return [...byConv.values()].filter((a) => a.length >= 3).slice(0, 12); });
log("when two NPCs talk their messages alternate (A, B, A…) and the same two people speak", conv.length >= 2 && conv.every((c) => c.every((x, i) => i === 0 || x.npc !== c[i - 1].npc) && new Set(c.map((x) => x.npc)).size === 2), `${conv.length} multi-line conversations checked`);
// ---- selection
await life(page, "setHour", 11); await life(page, "fastForward", 40);
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 70, 70], t: [0, 2, 14] })); await page.waitForTimeout(1200);
let sel = null, target = null;
for (let i = 0; i < 20 && !sel; i++) { await life(page, "fastForward", 1); const cands = (await life(page, "npcs")).filter((x) => x.present && !x.inside && x.alpha > 0.9 && x.pose !== "walk");
  for (const n of cands) { const s = await page.evaluate((id) => document.querySelector(".jc-canvas").jcApi.npcClickable(id), n.id); if (!s) continue; await page.mouse.click(s.x, s.y); await page.waitForTimeout(450); sel = await life(page, "selected"); if (sel) break; } }
target = { n: (await life(page, "npcs")).find((n) => n.id === sel) };
log("clicking a person selects them", !!sel, `selected ${sel}`);
await until(async () => await life(page, "ringVisible"), 6000); { const np0 = (await life(page, "npcs")).find((n) => n.id === sel); log("a selection highlight ring marks the selected person (while they are outside)", (await life(page, "ringVisible")) === !!(np0 && np0.present && !np0.inside), `ring ${await life(page, "ringVisible")}, person outside=${np0 && !np0.inside}`); }
const txt = await life(page, "panelText");
log("the info panel shows name, job, department, activity, destination, status and recent conversations", !!target && txt.includes(target.n.name) && /ACTIVITY/i.test(txt) && /DESTINATION/i.test(txt) && /STATUS/i.test(txt) && /RECENT CONVERSATIONS/i.test(txt) && txt.includes(target.n.title.split(" ")[0]), txt.replace(/\n+/g, " | ").slice(0, 120));

await page.getByRole("button", { name: "Inspect", exact: true }).click(); await page.waitForTimeout(500);
const c0 = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.camera()); await life(page, "fastForward", 6); await page.waitForTimeout(2500);
const c1 = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.camera()); const np = (await life(page, "npcs")).find((n) => n.id === sel);
log("Inspect makes the camera follow the person and show their activity", (await life(page, "followed")) === sel && Math.hypot(c1.tx - np.x, c1.tz - np.z) < 8 && c1.dist < 40, `camera ${c1.dist.toFixed(0)} units away, target ${Math.hypot(c1.tx - np.x, c1.tz - np.z).toFixed(1)} from the person`);
await page.screenshot({ path: "citylife-inspect.png" });
await page.locator(".jc-npc button[aria-label=Close]").click(); await page.waitForTimeout(300);
log("closing the panel clears the selection", !(await life(page, "panelVisible")) && !(await life(page, "ringVisible")) && !(await life(page, "followed")));
// ---- buildings still work
await page.getByRole("button", { name: /Reset camera/ }).click(); await page.waitForTimeout(1800);
let entered = false;
for (const bid of ["hub", "assistant", "voice", "agents", "dashboard", "headquarters"]) {
  await page.locator(".jc-chip", { hasText: "Central" }).first().click(); await page.waitForTimeout(1700);
  const sp = await page.evaluate((id) => document.querySelector(".jc-canvas").jcApi.screenPos(id), bid); if (!sp) continue;
  await page.mouse.click(sp.x, sp.y); entered = await until(async () => (await page.evaluate(() => location.hash)) !== "" && !(await page.evaluate(() => location.hash)).includes("city"), 6000);
  if (entered) break; if (await life(page, "selected")) await life(page, "select", null);
}
log("buildings are still clickable and open their page even with people walking around", entered, await page.evaluate(() => location.hash));
if (entered) { await page.locator("#backToDashboard").click(); await page.waitForSelector(".jc-canvas", { state: "visible" }); await page.waitForTimeout(1200); }
// ---- day / night
const brightness = async () => { const url = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.capture()); return page.evaluate(async (u) => { const im = new Image(); im.src = u; await im.decode(); const c = document.createElement("canvas"); c.width = 80; c.height = 45; const x = c.getContext("2d"); x.drawImage(im, 0, 0, 80, 45); const d = x.getImageData(0, 0, 80, 12).data; let s = 0; for (let i = 0; i < d.length; i += 4) s += d[i] + d[i + 1] + d[i + 2]; return s / (d.length / 4) / 3; }, url); };   // luminance of the top quarter: sky and skyline
await page.evaluate(() => { const l = document.querySelector(".jc-canvas").jcApi.life; l.setHour(13); l.sim.cfg.dayNight = false; l.fastForward(60); }); await page.waitForTimeout(800); const dayB = await brightness(), dayFog = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.env.fogColor()), dayN = (await life(page, "stats")).present, dayL = (await life(page, "clock")).daylight;
await page.evaluate(() => { const l = document.querySelector(".jc-canvas").jcApi.life; l.setHour(2); l.sim.cfg.dayNight = false; l.fastForward(200); }); await page.waitForTimeout(800); const nightB = await brightness(), nightFog = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.env.fogColor()), nightN = (await life(page, "stats")).present, nightL = (await life(page, "clock")).daylight;
log("day/night: the sky and lighting change with the city clock", dayL === 1 && nightL === 0 && Math.abs(dayB - nightB) > 1.5 && dayFog !== nightFog, `daylight ${dayL} → ${nightL}, sky luminance ${dayB.toFixed(1)} → ${nightB.toFixed(1)}, fog #${dayFog} → #${nightFog}`);
log("fewer people at night than at midday (workers leave, security stays)", nightN < dayN * 0.6 && nightN >= 3, `midday ${dayN}, 02:00 ${nightN}`);
const nightRoles = (await life(page, "npcs")).filter((n) => n.present).map((n) => n.role); log("security patrols continue at night", nightRoles.filter((r) => r === "security").length >= 2, `${nightRoles.filter((r) => r === "security").length} guards`);
log("the clock is shown in the city HUD", /\d\d:\d\d · night/.test(await page.locator(".jc-hud").innerText()) || /\d\d:\d\d · \w+/.test(await page.locator(".jc-hud").innerText()));
await page.screenshot({ path: "citylife-night.png" });
// ---- events
await life(page, "setHour", 6.8); await page.evaluate(() => { const l = document.querySelector(".jc-canvas").jcApi.life; l.sim.cfg.dayNight = true; l.sim.cfg.dayLength = 3; l.fastForward(240, 0.1); }); await page.waitForTimeout(600);
const ev = await life(page, "stats");
log("city events fire as the day progresses and show in the event feed", ev.events >= 2 && (await life(page, "feed")).length >= 1, `${ev.events} events; feed: ${(await life(page, "feed")).join(" / ").slice(0, 100)}`);
// ---- traffic lights + cars
const states = new Set(); let held = 0, moving = 0; for (let i = 0; i < 60; i++) { await life(page, "fastForward", 0.5); (await life(page, "lights")).forEach((s) => states.add(s)); const s = await life(page, "stats"); held = Math.max(held, s.carsHeld); moving = Math.max(moving, s.carsMoving); }
log("traffic lights cycle green → amber → red", ["green", "amber", "red"].every((x) => states.has(x)), [...states].join(","));
log("cars drive and stop at red lights", moving > 5 && held > 0, `max moving ${moving}, max held at a red light ${held}`);
log("pedestrians wait at crossings while cars have the green", (await page.evaluate(() => { const l = document.querySelector(".jc-canvas").jcApi.life; let w = 0; for (let i = 0; i < 600; i++) { l.fastForward(0.5, 0.1); w += l.sim.npcs.filter((n) => n.present && n.activity === "waiting to cross the road").length; } return w; })) > 0);
// ---- screens animate
const h0 = await life(page, "screenHash", 0); await page.waitForTimeout(2500); const h1 = await life(page, "screenHash", 0), h2 = await life(page, "screenHash", 2); await life(page, "fastForward", 5); await page.waitForTimeout(2000);
log("building screens are animated", h0 !== (await life(page, "screenHash", 0)) || h1 !== (await life(page, "screenHash", 0)) || h2 !== (await life(page, "screenHash", 2)));
// ---- settings + persistence
await life(page, "setHour", 13); await page.getByRole("button", { name: /City settings/ }).click(); await page.waitForTimeout(400);
log("the City settings panel opens", await page.locator(".jc-settings").isVisible());
const setRange = async (label, v) => { const row = page.locator(".cs-row", { hasText: label }).first(); await row.locator("input[type=range]").evaluate((el, val) => { el.value = val; el.dispatchEvent(new Event("input", { bubbles: true })); }, String(v)); await page.waitForTimeout(300); };
const toggle = async (label) => { await page.locator(".cs-row", { hasText: label }).first().locator("input[type=checkbox]").click(); await page.waitForTimeout(300); };
await setRange("NPC population", 20); await life(page, "fastForward", 20);
log("NPC population setting changes how many people live in the city", (await life(page, "stats")).total === 20 && (await life(page, "stats")).present <= 20, `total ${(await life(page, "stats")).total}`);
await setRange("NPC population", 60); await setRange("Conversation frequency", 0); const cv0 = (await life(page, "stats")).conversations; await life(page, "fastForward", 120); const cv1 = (await life(page, "stats")).conversations;
log("conversation frequency 0 stops new conversations", cv1 === cv0, `${cv0} → ${cv1}`);
await setRange("Conversation frequency", 2); await life(page, "fastForward", 120); log("a higher frequency brings them back", (await life(page, "stats")).conversations > cv1);
await toggle("Speech bubbles"); await life(page, "fastForward", 10); await page.waitForTimeout(800); log("speech bubbles can be switched off", (await life(page, "bubbles")).length === 0); await toggle("Speech bubbles");
await setRange("Max bubbles", 2); let maxA = 0; for (let i = 0; i < 25; i++) { await life(page, "fastForward", 2); await page.waitForTimeout(150); maxA = Math.max(maxA, (await life(page, "bubbles")).length); } log("max bubbles setting is respected", maxA <= 2, `max ${maxA}`);
await setRange("Vehicle traffic", 0); log("vehicle traffic can be set to zero", (await life(page, "stats")).cars === 0); await setRange("Vehicle traffic", 100); log("…and back up", (await life(page, "stats")).cars >= 20);
await toggle("Animated building screens"); await toggle("Holographic advertisements"); await until(async () => (await life(page, "screensVisible")) === 0 && (await life(page, "adsVisible")) === 0, 8000); log("screens and holographic ads can be switched off individually", (await life(page, "screensVisible")) === 0 && (await life(page, "adsVisible")) === 0); await toggle("Animated building screens"); await toggle("Holographic advertisements");
await toggle("People (NPCs)"); await page.waitForTimeout(600); log("people can be switched off entirely", (await life(page, "visibleNpcs")) === 0); await toggle("People (NPCs)");
await toggle("Day / night cycle"); await setRange("Time of day", 22); await page.waitForTimeout(600); log("with the cycle off the time of day is fixed by the slider", Math.round((await life(page, "clock")).hour) === 22 && (await life(page, "clock")).daylight === 0);
await toggle("Day / night cycle"); await life(page, "setHour", 13);
const aud = await page.evaluate(() => { const l = JSON.parse(localStorage.getItem("jarvis_city_settings") || "{}"); return l; });
log("settings persist in this browser (population, frequency, traffic)", aud.population === 60 && aud.conversation === 2 && aud.traffic === 100, JSON.stringify({ p: aud.population, c: aud.conversation, t: aud.traffic }));
log("sound is OFF by default and not stored as on", (await life(page, "cfg")).sound.on === false && aud.sound.on === false);
await toggle("Enable city sound"); await page.waitForTimeout(800);
log("sound can be enabled by the user (and category toggles exist)", (await life(page, "cfg")).sound.on === true && (await page.locator(".cs-row", { hasText: "Footsteps" }).count()) === 1);
await toggle("Enable city sound");
await page.reload(); await page.waitForTimeout(500); await open(page);
log("after a reload the saved settings are applied and sound is off again", [60, 30].includes((await life(page, "stats")).total) && (await life(page, "cfg")).sound.on === false);
// ---- performance + visibility
const perf = await page.evaluate(async () => { const l = document.querySelector(".jc-canvas").jcApi.life; await new Promise((r) => setTimeout(r, 4000)); const t0 = performance.now(); let frames = 0; await new Promise((res) => { const f = () => { frames++; if (performance.now() - t0 < 4000) requestAnimationFrame(f); else res(); }; requestAnimationFrame(f); }); return { fps: frames / ((performance.now() - t0) / 1000), ms: l.updateMs() }; });
log("the simulation + drawing of 60 people costs little per frame", perf.ms < 12, `city update ${perf.ms.toFixed(2)} ms/frame (${perf.fps.toFixed(1)} fps in software WebGL on a loaded laptop)`);
const lowBtn = page.locator(".jc-bar button", { hasText: /Low power/ }); if (/off/i.test(await lowBtn.innerText())) await lowBtn.click(); await page.waitForTimeout(1500);
log("low-power mode reduces population and switches off screens and ads", (await life(page, "stats")).total <= 30 && (await life(page, "screensVisible")) === 0 && (await life(page, "adsVisible")) === 0, `${(await life(page, "stats")).total} people`);
await lowBtn.click(); await page.waitForTimeout(1500);
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 360, 380], t: [0, 8, 20] })); await page.waitForTimeout(5000);
log("zoomed far out, limb animation is dropped (level of detail)", (await life(page, "partsVisible")).legs === false);
await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 40, 60], t: [0, 3, 18] })); await page.waitForTimeout(1500);
log("zoomed in, full detail is back", (await life(page, "partsVisible")).legs === true);
await page.goto(BASE + "/#/hub"); await page.waitForTimeout(1500); const t0s = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.simTime()); await page.waitForTimeout(3000); const t1s = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.simTime());
log("the simulation and animation loop stop while the city is not visible", t1s === t0s && (await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.running())) === false, `sim time ${t0s.toFixed(1)} → ${t1s.toFixed(1)}`);
await page.goto(BASE + "/#/city"); await page.waitForTimeout(2500); const t2s = await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.simTime()); await page.waitForTimeout(1500); log("…and resume when you come back", (await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.life.simTime())) > t2s);
log("no page errors on desktop", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await ctx.close();

// ---- phone
({ ctx, page, errs } = await mk(390, 844, true)); await open(page);
log("phone: low-power by default keeps the city light", (await life(page, "stats")).total <= 30);
log("phone: no horizontal overflow", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
await life(page, "setHour", 12); await page.evaluate(() => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [0, 60, 62], t: [0, 3, 16] })); await page.waitForTimeout(1200);
let tt = null; for (let i = 0; i < 25 && !tt; i++) { await life(page, "fastForward", 1); const cand = (await life(page, "npcs")).find((x) => x.present && !x.inside && x.alpha > 0.9 && x.pose !== "walk"); if (!cand) continue;
  await page.evaluate((n) => document.querySelector(".jc-canvas").jcApi.setCamera({ p: [n.x + 6, 10, n.z + 16], t: [n.x, 2, n.z] }), cand); await page.waitForTimeout(900);
  const s = await page.evaluate((id) => document.querySelector(".jc-canvas").jcApi.npcClickable(id), cand.id); if (s) tt = { n: cand, s }; }
if (tt) { await page.touchscreen.tap(tt.s.x, tt.s.y); await page.waitForTimeout(700); }
log("phone: tapping a person opens their panel inside the screen", !!tt && (await life(page, "panelVisible")) && await page.evaluate(() => { const r = document.querySelector(".jc-npc").getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight; }));
log("no page errors on phone", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await ctx.close();
await browser.close(); console.log(R.join("\n")); process.exit(R.some((x) => x.startsWith("FAIL")) ? 1 : 0);
