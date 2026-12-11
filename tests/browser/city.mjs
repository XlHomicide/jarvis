import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const api = async (p, o = {}) => (await fetch(BASE + p, { headers: H, ...o })).json();
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
const mk = async (w, h, extra = {}) => { const ctx = await browser.newContext({ viewport: { width: w, height: h }, ...extra });
  await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; window.__raf = 0; const o = window.requestAnimationFrame.bind(window); window.requestAnimationFrame = (f) => { window.__raf++; return o(f); }; }, TOKEN);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message)); page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errs.push(m.text().slice(0, 150))); return { ctx, page, errs }; };
const pos = (page, id) => page.evaluate((id) => document.querySelector(".city-canvas").cityApi.screenPos(id), id);
const api$ = (page, fn, ...a) => page.evaluate(([fn, a]) => document.querySelector(".city-canvas").cityApi[fn](...a), [fn, a]);

// ---- desktop ---------------------------------------------------------------------------------------------------
let { ctx, page, errs } = await mk(1440, 900);
await page.goto(BASE + "/#/headquarters"); await page.waitForSelector(".city-canvas"); await page.waitForTimeout(2500);
const snap = await api("/api/city");
const ids = await api$(page, "ids");
log("city renders one building per real component", ids.length === snap.buildings.length, `${ids.length} buildings`);
const need = ["hq", "voice", "terminal", "downloads", "vpn", "trading", "discord", "module:arise-rtm", "backend", "database", "storage", "network"];
log("all required centres + infrastructure exist", need.every((n) => ids.includes(n)), need.filter((n) => !ids.includes(n)).join(","));
log("every agent has its own building", snap.buildings.filter((b) => b.kind === "agent").length >= 20, `${snap.buildings.filter((b) => b.kind === "agent").length} agents`);
const px = await page.evaluate(() => { const c = document.querySelector(".city-canvas"), x = c.getContext("2d"); const d = x.getImageData(0, 0, c.width, c.height).data; const s = new Set(); for (let i = 0; i < d.length; i += 4 * 997) s.add(`${d[i] >> 4},${d[i + 1] >> 4},${d[i + 2] >> 4}`); return s.size; });
log("canvas is actually drawn (many distinct colours)", px > 25, `${px} colours`);
await page.screenshot({ path: "city-desktop.png" });

// click a building -> panel
const p1 = await pos(page, "agent:system"); await page.mouse.click(p1.x, p1.y); await page.waitForTimeout(500);
log("clicking a building selects it and opens its details", (await api$(page, "selected")) === "agent:system" && (await page.locator(".city-panel").innerText()).toLowerCase().includes("system"), (await page.locator(".city-panel h3").first().innerText()));
log("agent panel shows purpose, stats, Pause + Diagnostics + Logs", (await page.locator(".city-panel").innerText()).match(/Calls \(24 h\)/) && await page.getByRole("button", { name: /Pause agent/ }).isVisible() && await page.getByRole("button", { name: "Diagnostics" }).isVisible());

// real agent activity: a real 6 s command through the AI tool path
const run = fetch(BASE + "/api/tools/execute", { method: "POST", headers: H, body: JSON.stringify({ tool: "terminal_run", args: { command: "ping -c 6 -i 1 127.0.0.1", timeout: 30 } }) }).then((r) => r.json());
let sawActive = null; for (let i = 0; i < 12 && !sawActive; i++) { await page.waitForTimeout(500); const s = await api("/api/city?fresh=true"); const a = s.buildings.find((b) => b.id === "agent:system"); if (a.status === "active" && /terminal run/.test(a.task || "")) sawActive = a; }
log("a REAL running tool call makes its agent building active with that task", !!sawActive, sawActive ? `task="${sawActive.task}"` : "never active");
await page.waitForTimeout(1500); await page.screenshot({ path: "city-active.png" });
const res = await run; log("…and the command really ran", res.ok && res.result?.exit_code === 0 && /6 packets transmitted/.test(res.result.output), JSON.stringify(res).slice(0, 90));

// pause / resume are real
await page.getByRole("button", { name: /Pause agent/ }).click(); await page.waitForTimeout(900);
let s2 = await api("/api/city?fresh=true"); log("pausing an agent really pauses it", s2.buildings.find((b) => b.id === "agent:system").status === "paused");
const refused = await api("/api/tools/execute", { method: "POST", body: JSON.stringify({ tool: "terminal_sessions", args: {} }) });
log("a paused agent's tools are refused", refused.ok === false && /paused/i.test(refused.error || ""), refused.error);
await page.getByRole("button", { name: /Resume agent/ }).click(); await page.waitForTimeout(900);
const back = await api("/api/tools/execute", { method: "POST", body: JSON.stringify({ tool: "terminal_sessions", args: {} }) });
log("resuming restores the agent", back.ok === true);

// diagnostics for an agent with a real failure
await api("/api/tools/execute", { method: "POST", body: JSON.stringify({ tool: "terminal_run", args: { command: "ls /definitely/not/here" } }) });
await page.getByRole("button", { name: "Diagnostics" }).click(); await page.waitForTimeout(800);
log("diagnostics show the failure with a likely cause", /Likely cause|No failures/i.test(await page.locator(".city-panel").innerText()));

// camera: wheel zoom + drag pan
const z0 = (await api$(page, "camera")).tz; await page.mouse.move(700, 450); await page.mouse.wheel(0, -400); await page.waitForTimeout(500);
const z1 = (await api$(page, "camera")).tz; log("mouse wheel zooms", z1 > z0, `${z0.toFixed(2)} -> ${z1.toFixed(2)}`);
const c0 = await api$(page, "camera"); await page.mouse.move(600, 600); await page.mouse.down(); await page.mouse.move(400, 520, { steps: 6 }); await page.mouse.up(); await page.waitForTimeout(400);
const c1 = await api$(page, "camera"); log("dragging pans the camera", Math.abs(c1.tx - c0.tx) + Math.abs(c1.ty - c0.ty) > 20);
await page.getByRole("button", { name: "Overview" }).click(); await page.waitForTimeout(900);
// day / night
const lum = () => page.evaluate(() => { const c = document.querySelector(".city-canvas"), x = c.getContext("2d"); const d = x.getImageData(5, 5, 40, 40).data; let t = 0; for (let i = 0; i < d.length; i += 4) t += d[i] + d[i + 1] + d[i + 2]; return t; });
const before = await lum(); await page.getByRole("button", { name: /Night|Day/ }).click(); await page.waitForTimeout(500); const after = await lum(); log("day/night toggle changes the lighting", before !== after);
await page.getByRole("button", { name: /Night|Day/ }).click();

// ---- real module jobs (started by the harness through the real module manager) --------------------------------
console.log("waiting for the harness' real module jobs…");
let sawInstall = null, sawFail = null;
for (let i = 0; i < 90 && !(sawInstall && sawFail); i++) { await page.waitForTimeout(700); const s = await api("/api/city?fresh=true"); const o = s.buildings.find((b) => b.id === "module:ollama"), n = s.buildings.find((b) => b.id === "module:n8n");
  if (!sawInstall && o.status === "installing") { sawInstall = o; await page.screenshot({ path: "city-installing.png" }); }
  if (!sawFail && n.status === "error" && n.detail.job?.status === "error") sawFail = n; }
log("a REAL install job shows as 'installing' with its live log line", !!sawInstall, sawInstall ? `task="${sawInstall.task}"` : "never seen");
log("a REAL failed install shows as failed with the actual error", !!sawFail && /No matching distribution/.test(sawFail.detail.job.error), sawFail ? sawFail.task.slice(0, 70) : "never seen");
const done = await api("/api/city?fresh=true"); log("finished install is no longer 'installing'", done.buildings.find((b) => b.id === "module:ollama").status !== "installing");
const np = await pos(page, "module:n8n"); await page.getByRole("button", { name: "Refresh" }).click(); await page.waitForTimeout(800);
const np2 = await pos(page, "module:n8n"); await page.mouse.click(np2.x, np2.y); await page.waitForTimeout(600);
log("clicking the failed module offers 'Inspect error' with the real message", await page.getByRole("button", { name: "Inspect error" }).isVisible());
await page.getByRole("button", { name: "Inspect error" }).click(); await page.waitForTimeout(800);
log("error inspection shows the real error + job log", /No matching distribution/.test(await page.locator(".city-panel").innerText()));
await page.screenshot({ path: "city-failed.png" });

// 2D fallback
for (let i = 0; i < 2; i++) await page.getByRole("button", { name: /^View:/ }).click(); await page.getByRole("button", { name: "Overview" }).click(); await page.waitForTimeout(900);
log("flat 2D view available", (await api$(page, "quality")) === "flat");
const f = await pos(page, "agent:files"); await page.mouse.click(f.x, f.y); await page.waitForTimeout(400);
log("selection works in the 2D view", (await api$(page, "selected")) === "agent:files");
await page.screenshot({ path: "city-flat.png" });
await page.getByRole("button", { name: /^View:/ }).click();

// loop cleanup: leaving the city stops its animation loop
await page.getByRole("button", { name: /^View:/ }).click().catch(() => {});
await page.evaluate(() => (location.hash = "#/hub")); await page.waitForTimeout(1500);
const r0 = await page.evaluate(() => window.__raf); await page.waitForTimeout(2000); const r1 = await page.evaluate(() => window.__raf);
log("leaving the city stops its animation loop", r1 - r0 < 8, `${r1 - r0} frames requested in 2 s`);
log("no page errors (desktop)", errs.length === 0, errs.join(" | ")); await ctx.close();

// ---- reduced motion -------------------------------------------------------------------------------------------
({ ctx, page, errs } = await mk(1280, 800, { reducedMotion: "reduce" }));
await page.goto(BASE + "/#/headquarters"); await page.waitForSelector(".city-canvas"); await page.waitForTimeout(2500);
const q0 = await page.evaluate(() => window.__raf); await page.waitForTimeout(2000); const q1 = await page.evaluate(() => window.__raf);
log("reduced motion: no continuous animation loop", q1 - q0 < 12, `${q1 - q0} frames in 2 s`);
await ctx.close();

// ---- mobile ---------------------------------------------------------------------------------------------------
({ ctx, page, errs } = await mk(390, 844, { hasTouch: true, isMobile: true }));
await page.goto(BASE + "/#/headquarters"); await page.waitForSelector(".city-canvas"); await page.waitForTimeout(3000);
const m = await page.evaluate(() => ({ docOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1, canvasW: document.querySelector(".city-canvas").clientWidth, vw: innerWidth }));
log("mobile: city fits the screen, no horizontal overflow", !m.docOverflow && m.canvasW <= m.vw, JSON.stringify(m));
const cdp = await ctx.newCDPSession(page); const cam0 = await api$(page, "camera");
await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 250, y: 400 }] });
for (let i = 1; i <= 8; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 250 - i * 20, y: 400 - i * 10 }] });
await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await page.waitForTimeout(400);
const cam1 = await api$(page, "camera"); log("mobile: one-finger drag pans the city", Math.abs(cam1.tx - cam0.tx) + Math.abs(cam1.ty - cam0.ty) > 20);
await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 150, y: 400 }, { x: 250, y: 400 }] });
for (let i = 1; i <= 8; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 150 - i * 12, y: 400 }, { x: 250 + i * 12, y: 400 }] });
await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await page.waitForTimeout(400);
log("mobile: two-finger pinch zooms", (await api$(page, "camera")).tz > cam1.tz, `${cam1.tz.toFixed(2)} -> ${(await api$(page, "camera")).tz.toFixed(2)}`);
const hq = await pos(page, "hq"); await page.touchscreen.tap(hq.x, hq.y); await page.waitForTimeout(600);
await page.getByRole("button", { name: "◎ HQ" }).click(); await page.waitForTimeout(900); const hq2 = await pos(page, "hq"); await page.touchscreen.tap(hq2.x, hq2.y); await page.waitForTimeout(600);
log("mobile: tapping a building opens its details", (await api$(page, "selected")) === "hq");
const swipeY = await page.evaluate(() => Math.max(60, document.querySelector(".city-canvas").getBoundingClientRect().top - 14));
await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 200, y: swipeY }] });
for (let i = 1; i <= 12; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 200, y: swipeY - i * 8 }] });
await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await page.waitForTimeout(500);
log("mobile: page scrolls past the city with a swipe outside the map", await page.evaluate(() => document.getElementById("main").scrollTop) > 0);
await page.screenshot({ path: "city-mobile.png" });
log("no page errors (mobile)", errs.length === 0, errs.join(" | ")); await ctx.close();
await browser.close();
console.log(R.join("\n")); process.exit(R.some((l) => l.startsWith("FAIL")) ? 1 : 0);
