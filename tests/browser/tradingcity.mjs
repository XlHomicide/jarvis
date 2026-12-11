// Trading City browser test: real Chromium, real WebGL (software rasteriser), real backend with deterministic labelled quote fixtures.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const api = async (p, o = {}) => (await fetch(BASE + p, { headers: H, ...o })).json();
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--use-gl=angle"] });
const mk = async (w, h, init = () => {}) => { const ctx = await browser.newContext({ viewport: { width: w, height: h } });
  await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN); await ctx.addInitScript(init);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message)); page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errs.push(m.text().slice(0, 160))); return { ctx, page, errs }; };
const tc = (page, fn, ...a) => page.evaluate(([fn, a]) => document.querySelector(".tc-canvas").tcApi[fn](...a), [fn, a]);
const colours = async (page) => { const url = await tc(page, "capture"); return page.evaluate(async (u) => { const im = new Image(); im.src = u; await im.decode(); const c = document.createElement("canvas"); c.width = 160; c.height = 90; const x = c.getContext("2d"); x.drawImage(im, 0, 0, 160, 90); const d = x.getImageData(0, 0, 160, 90).data, s = new Set(); for (let i = 0; i < d.length; i += 4) s.add(`${d[i] >> 4},${d[i + 1] >> 4},${d[i + 2] >> 4}`); return s.size; }, url); };
const clickB = async (page, id) => { await page.getByRole("button", { name: "Overview", exact: true }).click(); await page.waitForTimeout(400); await page.waitForFunction(() => !document.querySelector(".tc-canvas").tcApi.stats().tweening, null, { timeout: 20000 }); await page.waitForTimeout(300); const p = await tc(page, "screenPos", id); if (!p) throw new Error(`no visible clickable spot for ${id}`); await page.mouse.click(p.x, p.y); await page.waitForTimeout(900); };
const open = async (page) => { await page.goto(BASE + "/#/trading"); await page.waitForSelector(".tc-canvas", { timeout: 60000 }); await page.waitForFunction(() => document.querySelector(".tc-canvas")?.tcApi?.running(), null, { timeout: 60000 }); await page.waitForTimeout(2500); };

process.on("uncaughtException", (e) => { console.log(R.join("\n")); console.log("CRASH: " + e.message.split("\n")[0]); process.exit(2); });
// ---- desktop 3D -------------------------------------------------------------------------------------------------
let { ctx, page, errs } = await mk(1440, 900);
await open(page);
const snap = await api("/api/trading/city");
log("Trading City is the default tab and renders a WebGL canvas", await page.locator(".tc-canvas").isVisible());
const ids = await tc(page, "ids");
log("nine buildings exist", ids.length === 9, ids.join(","));
log("scene is actually drawn (many distinct colours)", (await colours(page)) > 20, `${await colours(page)} colours`);
const st = await tc(page, "stats"); log("renderer reports real draw calls and geometry", st.calls > 10 && st.triangles > 1000, `${st.calls} calls, ${st.triangles} triangles`);
log("API snapshot reports stocks unavailable and crypto live (fixture)", snap.classes.stocks.every((q) => q.price == null) && snap.classes.crypto.every((q) => q.price != null));
log("the data note button surfaces the unavailable section", /data note/i.test(await page.locator(".tc-hud").innerText()));
await page.screenshot({ path: "tradingcity-desktop.png" });

for (const id of ["crypto", "stocks", "portfolio", "analysis", "ai", "news", "risk", "forex", "commodities"]) {
  await clickB(page, id);
  const sel = await tc(page, "selected");
  log(`clicking the ${id} building opens its dashboard`, sel === id && !(await page.locator(".tc-panel").isHidden()) && (await page.locator(".tc-panel").innerText()).length > 20, `selected=${sel}`);
}
await page.locator(".tc-panel").getByRole("button", { name: /Exit building/ }).click(); await page.waitForTimeout(400);
log("Exit building closes the panel", await page.locator(".tc-panel").isHidden() && (await tc(page, "selected")) === null);

// stocks have no data: must say so, never a number
await clickB(page, "stocks");
const stocksTxt = await page.locator(".tc-panel").innerText();
log("stocks dashboard shows an honest unavailable message (no invented prices)", /unavailable|no live data|not available|n\/a/i.test(stocksTxt) && !/\b100\.00\b/.test(stocksTxt), stocksTxt.slice(0, 90).replace(/\n/g, " | "));
log("3D screen texture for stocks is painted (non-empty)", (await tc(page, "screenText", "stocks")) > 500);

// paper order from the crypto building (real paper account, fixture price)
await clickB(page, "crypto");
const before = await api("/api/trading/paper");
await page.locator(".tc-panel tr", { hasText: "BTC" }).first().click(); await page.waitForTimeout(1500);
await page.locator(".tc-panel input[aria-label=Quantity]").first().fill("0.01"); await page.locator(".tc-panel").getByRole("button", { name: "Buy" }).first().click(); await page.waitForTimeout(600);
await page.getByRole("button", { name: /Confirm paper buy/ }).click(); await page.waitForTimeout(1500);
const after = await api("/api/trading/paper");
log("paper BUY from the crypto building fills with virtual cash", after.positions.length > before.positions.length && after.cash < before.cash, `cash ${before.cash.toFixed(0)} -> ${after.cash.toFixed(0)}`);

// avatar
await page.getByRole("button", { name: "Overview", exact: true }).click(); await page.waitForTimeout(1700);
const ap = await tc(page, "avatarPos"); await page.mouse.click(ap.x, ap.y); await page.waitForTimeout(800);
log("clicking the AI avatar opens the AI tower", (await tc(page, "selected")) === "ai");
await page.locator(".tc-panel input[aria-label='Ask JARVIS']").fill("How is my portfolio?"); await page.keyboard.press("Enter"); await page.waitForTimeout(6000);
const ans = await page.locator(".tc-panel").innerText();
log("avatar answers from real data and states its source", /direct data summary|AI model/.test(ans) && /portfolio|virtual|paper/i.test(ans), ans.slice(-160).replace(/\n/g, " | "));

// toolbar: district, fullscreen, minimap
const c0 = await tc(page, "camera"); await page.getByRole("button", { name: "Markets" }).click(); await page.waitForTimeout(1800); const c1 = await tc(page, "camera");
log("district button flies the camera", Math.hypot(c1.x - c0.x, c1.z - c0.z) > 3, `moved ${Math.hypot(c1.x - c0.x, c1.z - c0.z).toFixed(1)}`);
await page.locator(".tc-mini").click({ position: { x: 75, y: 75 } }); await page.waitForTimeout(1500);
log("minimap centre click returns to overview", (await tc(page, "selected")) === null);
await page.getByRole("button", { name: /Full screen/ }).click(); await page.waitForTimeout(1200);
const fs = await page.evaluate(() => !!document.fullscreenElement); log("full screen engages (or is refused with a visible message)", fs || (await page.locator(".toast, .toasts").count()) > 0, fs ? "fullscreen" : "refused by headless browser, toast shown");
if (fs) await page.evaluate(() => document.exitFullscreen());
// low power
const lowBtn = page.locator(".tc-bar button", { hasText: /Low power/ });
if (/off/i.test(await lowBtn.innerText())) { await lowBtn.click(); await page.waitForTimeout(1500); }   // the fps governor may already have switched it on on this slow machine
const lo = await tc(page, "stats"); log("low-power mode label and renderer agree and traffic is reduced", /on/i.test(await lowBtn.innerText()) && lo.low && lo.traffic <= 20 && lo.pixelRatio <= 1, `traffic ${lo.traffic}, pixelRatio ${lo.pixelRatio}`);
await lowBtn.click(); await page.waitForTimeout(1500);
const hi = await tc(page, "stats"); log("switching low power off restores full quality (and the governor then stays out of the way)", /off/i.test(await lowBtn.innerText()) && !hi.low && hi.traffic === 70, `traffic ${hi.traffic}`);
// leaving the page pauses rendering (the router keeps visited views mounted); returning resumes it
await page.goto(BASE + "/#/dashboard"); await page.waitForTimeout(1500);
log("leaving the Trading page stops the render loop", (await tc(page, "running")) === false);
await page.goto(BASE + "/#/trading"); await page.waitForTimeout(1500);
log("returning resumes rendering", (await tc(page, "running")) === true);
// switching to another Trading tab destroys the scene and frees the GL context
await page.getByRole("button", { name: /Paper trading/ }).click(); await page.waitForTimeout(2000);
log("switching to the Paper tab disposes the 3D canvas", (await page.locator(".tc-canvas").count()) === 0);
log("no page errors on desktop", errs.length === 0, errs.slice(0, 2).join(" | "));
await ctx.close();

// ---- no WebGL -> list fallback -------------------------------------------------------------------------------------
({ ctx, page, errs } = await mk(1280, 800, () => { const o = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/.test(t) ? null : o.call(this, t, ...a); }; }));
await page.goto(BASE + "/#/trading"); await page.waitForSelector(".tc-card", { timeout: 60000 }); await page.waitForTimeout(1500);
log("without WebGL the building list is shown with a visible notice", (await page.locator(".tc-card").count()) === 9 && /3D unavailable/i.test(await page.locator(".tc-hud").innerText()));
await page.locator(".tc-card").nth(1).click(); await page.waitForTimeout(800);
log("list fallback opens the same dashboards", !(await page.locator(".tc-panel").isHidden()) && /Crypto/i.test(await page.locator(".tc-panel").innerText()));
log("no page errors in fallback", errs.length === 0, errs.slice(0, 2).join(" | "));
await ctx.close();

// ---- mobile ---------------------------------------------------------------------------------------------------------
({ ctx, page, errs } = await mk(390, 800));
await open(page);
const ms = await tc(page, "stats"); log("mobile defaults to low-power", ms.low === true);
const noX = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1); log("no horizontal overflow on mobile", noX);
log("mobile also lists buildings under the scene", (await page.locator(".tc-card").count()) === 9);
log("no page errors on mobile", errs.length === 0, errs.slice(0, 2).join(" | "));
await page.screenshot({ path: "tradingcity-mobile.png" }); await ctx.close();
await browser.close();
console.log(R.join("\n")); process.exit(R.some((x) => x.startsWith("FAIL")) ? 1 : 0);
