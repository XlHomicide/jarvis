import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const api = async (p, o = {}) => (await fetch(BASE + p, { headers: H, ...o })).json();
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
const mk = async (w, h, extra = {}) => { const ctx = await browser.newContext({ viewport: { width: w, height: h }, ...extra }); await ctx.addInitScript(() => sessionStorage.setItem("jarvis_trade_tab", "paper")); await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; window.__raf = 0; const o = window.requestAnimationFrame.bind(window); window.requestAnimationFrame = (f) => { window.__raf++; return o(f); }; }, TOKEN);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message)); return { ctx, page, errs }; };
let { ctx, page, errs } = await mk(1440, 900);
await page.goto(BASE + "/#/trading"); await page.waitForSelector(".tf"); await page.waitForTimeout(4000);
const txt = () => page.locator("#main").innerText();
let t = await txt();
log("trading floor renders with player card (level 1) and XP bar", /LVL/.test(t) && /XP to level 2/.test(t) && await page.locator(".tf-xp").isVisible());
log("mode strip separates SIMULATION / LIVE DATA / REAL-MONEY", /SIMULATION/.test(t) && /LIVE MARKET DATA/.test(t) && /REAL-MONEY ACCOUNT/.test(t));
const ticks = await page.locator(".tf-tick").allInnerTexts();
const real = ticks.filter((x) => /\$/.test(x)).length;
log("ticker wall shows real quotes (or honest n/a)", ticks.length > 0 && ticks.every((x) => /\$|n\/a/.test(x)), `${real} priced / ${ticks.length / 2 | 0} symbols`);
const drawn = await page.evaluate(() => { const c = document.querySelector(".tf-floor"); const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4 * 400) if (d[i] > 0) n++; return n; });
log("animated trading floor is drawn", drawn > 20, `${drawn} lit samples`);
await page.screenshot({ path: "game-1.png" });

// place a real paper trade through the UI
await page.locator("input[aria-label=Symbol]").fill("BTC"); await page.locator(".tf-screens select").selectOption("crypto"); await page.getByRole("button", { name: "Show", exact: true }).click(); await page.waitForTimeout(2500);
await page.locator("input[aria-label=Quantity]").fill("0.01"); await page.getByRole("button", { name: "Quote", exact: true }).click(); await page.waitForTimeout(2500);
const quote = await page.locator(".tf-quote").innerText(); const qOk = /BTC \$/.test(quote);
log("Quote shows a real BTC price with its source", qOk, quote);
if (qOk) {
  const before = await api("/api/trading/paper");
  await page.getByRole("button", { name: "BUY", exact: true }).click(); await page.waitForTimeout(500);
  log("confirmation says SIMULATION / virtual money", /virtual money/.test(await page.locator(".modal").innerText()));
  await page.getByRole("button", { name: /Confirm paper buy/ }).click(); await page.waitForTimeout(1200);
  const pops = await page.locator(".tf-pop").allInnerTexts(); await page.waitForTimeout(2300);
  const after = await api("/api/trading/paper");
  log("paper BUY filled with virtual cash", after.positions.some((p) => p.symbol === "BTC" && Math.abs(p.qty - 0.01) < 1e-9) && after.cash < before.cash, `cash ${before.cash.toFixed(2)} -> ${after.cash.toFixed(2)}`);
  const g = await api("/api/trading/game"); log("XP + First Steps achievement awarded from the real order", g.xp >= 60 && g.achievements.find((a) => a.id === "first_trade").unlocked, `xp=${g.xp}`);
  log("a trading station now shows the BTC position", (await page.locator(".tf-station.pos").allInnerTexts()).some((x) => /BTC/.test(x)));
  log("XP / achievement reward popups appeared right after the trade", pops.some((x) => /\+\d+ XP/.test(x)) && pops.some((x) => /First Steps/.test(x)), pops.join(" | "));
  // sell
  await page.locator("input[aria-label=Quantity]").fill("0.01"); await page.getByRole("button", { name: "Quote", exact: true }).click(); await page.waitForTimeout(1500);
  await page.getByRole("button", { name: "SELL", exact: true }).click(); await page.waitForTimeout(400); await page.getByRole("button", { name: /Confirm paper sell/ }).click(); await page.waitForTimeout(3000);
  const orders = await api("/api/trading/paper/orders"); log("paper SELL recorded; trade history lists both orders", orders.length === 2 && (await page.locator("#tf-history tr").count()) >= 3, `${orders.length} orders`);
  log("realised P&L is computed from the two real fills", orders[0].realised != null);
  const rej = await api("/api/trading/paper/order", { method: "POST", body: JSON.stringify({ symbol: "BTC", side: "sell", qty: 5 }) });
  log("selling what you do not own is refused", rej.ok === false && /no short|hold/i.test(rej.error || ""), (rej.error || "").slice(0, 70));
}
await page.screenshot({ path: "game-2.png" });
// real tab separation
await page.getByRole("button", { name: /Real trading/ }).click(); await page.waitForTimeout(1500);
t = await txt(); log("REAL tab: disabled until a broker is connected, shows no virtual balance", /DISABLED/.test(t) && !/Virtual balance/.test(t) && !(await page.locator(".tf").count()));
await page.getByRole("button", { name: /Paper trading/ }).click(); await page.waitForTimeout(2500);
// reset -> leaderboard
await page.getByRole("button", { name: /Reset paper account/ }).click(); await page.waitForTimeout(400);
await page.locator(".modal input").nth(1).fill("Tester One"); await page.getByRole("button", { name: "Reset", exact: true }).click(); await page.waitForTimeout(3000);
const board = await api("/api/trading/game/leaderboard"); log("reset archives the finished run on the leaderboard", board.some((r) => !r.current && r.trades === 2), JSON.stringify(board.map((r) => [r.player, r.trades, r.current])));
log("account is back to a fresh start", (await api("/api/trading/paper")).positions.length === 0);
log("no page errors (desktop)", errs.length === 0, errs.join(" | ")); await ctx.close();
// reduced motion + mobile
({ ctx, page, errs } = await mk(1280, 800, { reducedMotion: "reduce" }));
await page.goto(BASE + "/#/trading"); await page.waitForSelector(".tf"); await page.waitForTimeout(3000);
const a = await page.evaluate(() => window.__raf); await page.waitForTimeout(2000); const b = await page.evaluate(() => window.__raf);
log("reduced motion: the floor does not animate continuously", b - a < 10, `${b - a} frames in 2 s`); await ctx.close();
({ ctx, page, errs } = await mk(390, 844, { hasTouch: true, isMobile: true }));
await page.goto(BASE + "/#/trading"); await page.waitForSelector(".tf"); await page.waitForTimeout(3500);
const m = await page.evaluate(() => ({ over: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1, main: document.getElementById("main").scrollWidth > document.getElementById("main").clientWidth + 1 }));
log("mobile: no horizontal overflow on the trading floor", !m.over && !m.main, JSON.stringify(m));
const cdp = await ctx.newCDPSession(page); await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 200, y: 600 }] }); for (let i = 1; i <= 12; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 200, y: 600 - i * 30 }] }); await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }); await page.waitForTimeout(500);
log("mobile: the floor scrolls with a swipe", (await page.evaluate(() => document.getElementById("main").scrollTop)) > 0);
await page.screenshot({ path: "game-mobile.png" });
log("no page errors (mobile)", errs.length === 0, errs.join(" | ")); await ctx.close(); await browser.close();
console.log(R.join("\n"));
