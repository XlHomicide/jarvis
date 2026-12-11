// JARVIS City (main dashboard) browser test: real Chromium + software WebGL against an isolated real backend.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}` };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const api = async (p) => (await fetch(BASE + p, { headers: H })).json();
process.on("uncaughtException", (e) => { console.log(R.join("\n")); console.log("CRASH: " + e.message.split("\n")[0]); process.exit(2); });
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--use-gl=angle"] });
const mk = async (w, h, mob = false, init = () => {}) => { const ctx = await browser.newContext({ viewport: { width: w, height: h }, hasTouch: mob, isMobile: mob });
  await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN); await ctx.addInitScript(init);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message)); page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errs.push(m.text().slice(0, 160))); return { ctx, page, errs }; };
const jc = (page, fn, ...a) => page.evaluate(([fn, a]) => document.querySelector(".jc-canvas").jcApi[fn](...a), [fn, a]);
const colours = async (page) => { const url = await jc(page, "capture"); return page.evaluate(async (u) => { const im = new Image(); im.src = u; await im.decode(); const c = document.createElement("canvas"); c.width = 160; c.height = 90; const x = c.getContext("2d"); x.drawImage(im, 0, 0, 160, 90); const d = x.getImageData(0, 0, 160, 90).data, s = new Set(); for (let i = 0; i < d.length; i += 4) s.add(`${d[i] >> 4},${d[i + 1] >> 4},${d[i + 2] >> 4}`); return s.size; }, url); };
const openCity = async (page, hash = "/") => { await page.goto(BASE + hash); await page.waitForSelector(".jc-canvas", { timeout: 90000 }); await page.waitForFunction(() => document.querySelector(".jc-canvas")?.jcApi?.running(), null, { timeout: 90000 }); await page.waitForTimeout(2500); };
const cfg = (await api("/api/ui/apps")).filter((a) => a.building);

// ---- desktop ---------------------------------------------------------------------------------------------------
let { ctx, page, errs } = await mk(1440, 900);
await openCity(page);
log("the app opens directly into JARVIS City (3D canvas, no hash needed)", await page.locator(".jc-canvas").isVisible() && await page.locator("#backbar").isHidden());
log("no sidebar / drawer / ☰ anywhere", (await page.locator("nav:not(.mnav), .nav, #navToggle, .nav-scrim").count()) === 0);
const ids = await jc(page, "ids");
log("one building per application in the navigation config", ids.length === cfg.length && cfg.every((a) => ids.includes(a.id)), `${ids.length}/${cfg.length}`);
const need = ["headquarters", "assistant", "hub", "voice", "agents", "evolution", "updates", "modules", "downloads", "terminal", "system", "vpn", "tor", "network", "sideapps", "trading", "discord"];
log("every building the brief names exists", need.every((n) => ids.includes(n)), need.filter((n) => !ids.includes(n)).join(","));
log("seven districts", (await jc(page, "districts")).length === 7, (await jc(page, "districts")).join(","));
const c0 = await colours(page); log("the scene is actually drawn", c0 > 25, `${c0} colours`);
const st = await jc(page, "stats"); log("renderer reports real geometry", st.calls > 50 && st.triangles > 5000, `${st.calls} calls, ${st.triangles} tris`);

// real status: a real long module job must make the Modules building 'processing' with a stream from Headquarters
let apiSt = null; for (let i = 0; i < 40; i++) { apiSt = (await api("/api/city/status?fresh=true")).apps; if (apiSt.modules.status === "processing") break; await page.waitForTimeout(500); }
log("backend reports the real module job as processing", apiSt.modules.status === "processing", JSON.stringify(apiSt.modules).slice(0, 110));
await jc(page, "refresh"); await page.waitForFunction(() => document.querySelector(".jc-canvas").jcApi.status("modules") === "processing", null, { timeout: 20000 }).catch(() => {}); await page.waitForTimeout(600);
log("the Modules building shows processing (beacon amber) and a data stream runs to it", (await jc(page, "status", "modules")) === "processing" && (await jc(page, "beaconColor", "modules")) === 0xffb02e && (await jc(page, "streams")).includes("modules"));
const mism = []; for (const id of ids) { const want = apiSt[id]?.status || "idle"; if ((await jc(page, "status", id)) !== want && id !== "modules") mism.push(`${id}: ui=${await jc(page, "status", id)} api=${want}`); }
log("every building's state equals the backend's state", mism.length === 0, mism.slice(0, 3).join(" | "));
log("idle buildings do NOT claim activity (downloads, terminal)", (await jc(page, "status", "downloads")) === "idle" && (await jc(page, "status", "terminal")) === "idle" && !(await jc(page, "streams")).includes("downloads"));
log("VPN is shown disconnected, not active (no VPN is connected)", ["disconnected", "failed"].includes(await jc(page, "status", "vpn")), await jc(page, "status", "vpn"));
await page.screenshot({ path: "jarvis3d-desktop.png" });

// camera controls
const d0 = (await jc(page, "camera")).dist; await page.mouse.move(720, 450); await page.mouse.wheel(0, -600); await page.waitForTimeout(900);
const d1 = (await jc(page, "camera")).dist; log("mouse wheel zooms in", d1 < d0 - 5, `${d0.toFixed(0)} -> ${d1.toFixed(0)}`);
const t0 = await jc(page, "camera"); await page.mouse.move(700, 450); await page.mouse.down(); await page.mouse.move(520, 380, { steps: 8 }); await page.mouse.up(); await page.waitForTimeout(700); const t1 = await jc(page, "camera");
log("left-drag pans the camera", Math.hypot(t1.tx - t0.tx, t1.tz - t0.tz) > 3, `target moved ${Math.hypot(t1.tx - t0.tx, t1.tz - t0.tz).toFixed(1)}`);
await page.getByRole("button", { name: "Network" }).click(); await page.waitForTimeout(1600); const c2 = await jc(page, "camera");
log("district button flies to the district", Math.hypot(c2.tx - t1.tx, c2.tz - t1.tz) > 20, `${c2.tx.toFixed(0)},${c2.tz.toFixed(0)}`);
await page.getByRole("button", { name: /Reset camera/ }).click(); await page.waitForTimeout(1600); const c3 = await jc(page, "camera");
log("reset camera returns to the overview", Math.abs(c3.tx) < 2 && c3.dist > 150, `dist ${c3.dist.toFixed(0)}`);
await page.getByRole("button", { name: /Full screen/ }).click(); await page.waitForTimeout(1000); const fs = await page.evaluate(() => !!document.fullscreenElement); log("full screen works (or is refused with a visible message)", fs || (await page.locator(".toast").count()) > 0, fs ? "fullscreen" : "refused"); if (fs) await page.evaluate(() => document.exitFullscreen());
const lowBtn = page.locator(".jc-bar button", { hasText: /Low power/ }); if (/off/i.test(await lowBtn.innerText())) { await lowBtn.click(); await page.waitForTimeout(1200); }
const lo = await jc(page, "stats"); log("low-power mode reduces traffic and pixel ratio", lo.low && lo.traffic < st.traffic && lo.traffic <= 20 && lo.pixelRatio <= 1, `traffic ${lo.traffic}`); await lowBtn.click(); await page.waitForTimeout(1200);
const hi = await jc(page, "stats"); log("…and switching it off restores quality", !hi.low && hi.traffic === st.traffic, `traffic ${hi.traffic}`);

// every building opens its real page via a real click in the 3D scene, shows RETURN TO JARVIS CITY, and returning restores the camera
await page.evaluate(() => { window.__marker = "same-document"; });
const fails = [], viaDistrict = []; let n = 0;
page.setDefaultTimeout(12000);
for (const a of cfg) { try {
  await page.getByRole("button", { name: /Reset camera/ }).click(); await page.waitForTimeout(1500);
  let p = await jc(page, "screenPos", a.id);
  if (!p) { const dn = a.district_name.replace(" District", ""); await page.locator(".jc-chip", { hasText: dn }).first().click(); await page.waitForTimeout(1500); p = await jc(page, "screenPos", a.id); if (p) viaDistrict.push(a.id); }
  if (!p) { const cs = await jc(page, "camState"); await jc(page, "setCamera", { p: [-cs.p[0], cs.p[1], -cs.p[2]], t: cs.t }); await page.waitForTimeout(600); p = await jc(page, "screenPos", a.id); if (p) viaDistrict.push(a.id + "(orbited)"); }
  if (!p) { fails.push(`${a.id}: no clickable spot`); continue; }
  await page.waitForFunction(() => !document.querySelector(".jc-canvas").jcApi.stats().tweening);
  const before = await jc(page, "camState"); let tries = 0;
  for (;;) { await page.mouse.click(p.x, p.y); const ok = await page.waitForFunction((r) => location.hash === `#/${r}`, a.route, { timeout: tries ? 9000 : 15000 }).then(() => true).catch(() => false); if (ok || ++tries >= 4) break;
    await page.evaluate(() => { const l = document.querySelector(".jc-canvas").jcApi.life; l.select(null); l.fastForward(6); }); await page.waitForTimeout(1500); const q = await jc(page, "screenPos", a.id); if (q) p = q; }       // a person standing in front of the door gets the click instead – wait for them to move await page.waitForFunction(() => (document.querySelector(".view:not([hidden])")?.innerText || "").length > 15, null, { timeout: 30000 }).catch(() => {}); await page.waitForTimeout(400);
  const s = await page.evaluate((r) => ({ hash: location.hash, back: !document.getElementById("backbar").hidden && /RETURN TO JARVIS CITY/.test(document.getElementById("backbar").innerText), body: (document.querySelector(".view:not([hidden])")?.innerText || "").length, err: /^Error/.test(document.querySelector(".view:not([hidden])")?.innerText || ""), same: window.__marker }), a.route);
  if (s.hash !== `#/${a.route}` || !s.back || s.body < 15 || s.err || s.same !== "same-document") { fails.push(`${a.id}: ${JSON.stringify(s)}`); await page.goto(BASE + "/#/city"); await page.waitForTimeout(2000); }
  else { await page.locator("#backToDashboard").click(); await page.waitForTimeout(900); const after = await jc(page, "camState");
    const same = Math.hypot(...after.p.map((v, i) => v - before.p[i])) < 1 && !(await page.locator("#backbar").isVisible()); if (!same) fails.push(`${a.id}: camera/return not restored`); }
  n++;
} catch (e) { fails.push(`${a.id}: ${e.message.split("\n")[0]} @ hash ${await page.evaluate(() => location.hash)}`); await page.goto(BASE + "/#/city").catch(() => {}); await page.waitForTimeout(2000); } }
log(`all ${cfg.length} buildings open their page by clicking them in 3D, show RETURN TO JARVIS CITY, and return with the camera restored (no reload)`, !fails.length, fails.slice(0, 4).join(" ;; ") || `${n}/${cfg.length}; ${viaDistrict.length} needed district navigation first`);
// browser back / forward, direct URL, refresh
await page.getByRole("button", { name: /Reset camera/ }).click(); await page.waitForTimeout(1300); const pt = await jc(page, "screenPos", "tor"); await page.mouse.click(pt.x, pt.y); await page.waitForTimeout(2500);
log("entering the Tor building opens the Tor Centre page", (await page.evaluate(() => location.hash)) === "#/tor" && /Tor Centre/i.test(await page.locator(".view:not([hidden])").innerText()));
await page.goBack(); await page.waitForTimeout(1500); log("browser back returns to JARVIS City", (await page.evaluate(() => location.hash)).includes("city") || (await page.evaluate(() => location.hash)) === "" || (await page.locator(".jc-canvas").isVisible()));
await page.goto(BASE + "/#/trading"); await page.waitForTimeout(2500); log("direct URL opens the page", /Trading/i.test(await page.locator(".view:not([hidden])").innerText()) && await page.locator("#backbar").isVisible());
await page.reload(); await page.waitForTimeout(3500); log("refresh restores the same page", (await page.evaluate(() => location.hash)) === "#/trading" && /Trading/i.test(await page.locator(".view:not([hidden])").innerText()));
await page.locator("#backToDashboard").click(); await page.waitForSelector(".jc-canvas", { state: "visible", timeout: 40000 }).catch(() => {}); log("…and RETURN TO JARVIS CITY from there shows the city", await page.locator(".jc-canvas").isVisible());

// Command Hub stays its own page
await page.goto(BASE + "/#/hub"); await page.waitForSelector(".hub-node", { timeout: 20000 }); await page.waitForTimeout(800);
log("Command Hub is its own page (14 hub nodes) with RETURN TO JARVIS CITY", (await page.locator(".hub-node").count()) === 14 && /RETURN TO JARVIS CITY/.test(await page.locator("#backbar").innerText()) && (await page.locator(".jc-canvas").isVisible()) === false);
await page.locator("#backToDashboard").click(); await page.waitForTimeout(1500); log("…and returns to the city, not to itself", await page.locator(".jc-canvas").isVisible());
log("no page errors on desktop", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await ctx.close();

// ---- no WebGL --------------------------------------------------------------------------------------------------
({ ctx, page, errs } = await mk(1280, 800, false, () => { const o = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/.test(t) ? null : o.call(this, t, ...a); }; }));
await page.goto(BASE + "/"); await page.waitForSelector(".jc-card", { timeout: 60000 }); await page.waitForTimeout(1500);
log("without WebGL every building is listed and a notice says why", (await page.locator(".jc-card").count()) === cfg.length && /3D unavailable/i.test(await page.locator(".jc-hud").innerText()));
await page.locator('.jc-card[data-building="voice"]').click(); await page.waitForTimeout(1200); log("a listed building opens its page", (await page.evaluate(() => location.hash)) === "#/speech");
log("no page errors in the list fallback", errs.length === 0, errs.slice(0, 2).join(" | ")); await ctx.close();

// ---- phone -----------------------------------------------------------------------------------------------------
({ ctx, page, errs } = await mk(390, 844, true));
await openCity(page);
log("phone: low-power by default", (await jc(page, "stats")).low === true);
log("phone: no horizontal overflow", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
const cdp = await ctx.newCDPSession(page); const cam0 = await jc(page, "camera");
await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 250, y: 400 }] }); for (let i = 1; i <= 8; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 250 - i * 20, y: 400 - i * 8 }] }); await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await page.waitForTimeout(800);
const cam1 = await jc(page, "camera"); log("phone: one-finger drag pans", Math.hypot(cam1.tx - cam0.tx, cam1.tz - cam0.tz) > 2, `${Math.hypot(cam1.tx - cam0.tx, cam1.tz - cam0.tz).toFixed(1)}`);
await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 150, y: 400 }, { x: 250, y: 400 }] }); for (let i = 1; i <= 8; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 150 - i * 10, y: 400 }, { x: 250 + i * 10, y: 400 }] }); await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await page.waitForTimeout(800);
const cam2 = await jc(page, "camera"); log("phone: two-finger pinch zooms", Math.abs(cam2.dist - cam1.dist) > 5, `${cam1.dist.toFixed(0)} -> ${cam2.dist.toFixed(0)}`);
await page.getByRole("button", { name: /Reset camera/ }).click(); await page.waitForTimeout(1500);
let p = await jc(page, "screenPos", "headquarters"); if (!p) { await page.locator(".jc-chip", { hasText: "Central" }).click(); await page.waitForTimeout(1500); p = await jc(page, "screenPos", "headquarters"); }
await page.touchscreen.tap(p.x, p.y); await page.waitForTimeout(3000); log("phone: tapping Headquarters opens it", (await page.evaluate(() => location.hash)) === "#/headquarters");
await page.locator("#backToDashboard").tap(); await page.waitForTimeout(1500); log("phone: RETURN TO JARVIS CITY works", await page.locator(".jc-canvas").isVisible());
log("phone: all buildings also reachable from the list", (await page.locator(".jc-card").count()) === cfg.length);
log("no page errors on phone", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await page.screenshot({ path: "jarvis3d-mobile.png" }); await ctx.close();
await browser.close(); console.log(R.join("\n")); process.exit(R.some((x) => x.startsWith("FAIL")) ? 1 : 0);
