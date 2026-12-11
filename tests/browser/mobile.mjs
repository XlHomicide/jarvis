// Mobile audit: every destination at phone and tablet sizes – no horizontal overflow, nothing clipped off-screen, bottom navigation present with the right
// item highlighted, safe-area-aware layout, installable manifest. Desktop must keep the bottom bar hidden.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}` };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
process.on("uncaughtException", (e) => { console.log(R.join("\n")); console.log("CRASH: " + e.message.split("\n")[0]); process.exit(2); });
const cfg = await (await fetch(BASE + "/api/ui/apps", { headers: H })).json();
const routes = [...new Set(cfg.filter((a) => a.nav).map((a) => a.route))];
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
const mk = async (w, h, mob) => { const ctx = await browser.newContext({ viewport: { width: w, height: h }, hasTouch: mob, isMobile: mob, deviceScaleFactor: mob ? 3 : 1 }); await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN); const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message)); page.setDefaultTimeout(30000); return { ctx, page, errs }; };
const measure = () => { const vw = innerWidth, view = document.querySelector(".view:not([hidden])"), main = document.getElementById("main"), nav = document.getElementById("mnav");
  const bad = []; const inScroller = (el) => { for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) { const o = getComputedStyle(p).overflowX; if ((o === "auto" || o === "scroll") && p.scrollWidth > p.clientWidth) return true; if (o === "hidden" && p.getBoundingClientRect().right <= vw + 1) return true; } return false; };
  if (view) for (const el of view.querySelectorAll("*")) { if (el.closest("svg") && el.tagName !== "svg") continue; const r = el.getBoundingClientRect(); if (r.width > 0 && r.right > vw + 2 && getComputedStyle(el).position !== "fixed" && !inScroller(el)) { bad.push(`${el.tagName.toLowerCase()}.${(el.className && el.className.baseVal === undefined ? el.className : "").toString().split(" ")[0]} right=${Math.round(r.right)}`); if (bad.length > 3) break; } }
  return { docOverflow: document.documentElement.scrollWidth - vw, mainOverflow: main ? main.scrollWidth - main.clientWidth : 0, bad, nav: nav ? { shown: getComputedStyle(nav).display !== "none", on: nav.querySelector(".on")?.dataset.route || null, bottom: Math.round(nav.getBoundingClientRect().bottom), vh: innerHeight, items: nav.querySelectorAll(".mnav-item").length } : null, backbar: !document.getElementById("backbar")?.hidden }; };
for (const [label, w, h, mob] of [["phone 390×844", 390, 844, true], ["small phone 360×640", 360, 640, true], ["tablet 820×1180", 820, 1180, true]]) {
  const { ctx, page, errs } = await mk(w, h, mob); await page.goto(BASE + "/"); await page.waitForSelector(".jc-stage, .jc-card", { timeout: 90000 }); await page.waitForTimeout(2500);
  const off = [], hidden = []; let navBad = [];
  for (const r of routes) { await page.goto(`${BASE}/?m=${Date.now()}#/${r}`); await page.waitForTimeout(r === "city" || r === "trading" ? 3500 : 1300); const m = await page.evaluate(measure);
    if (m.docOverflow > 1 || m.mainOverflow > 1 || m.bad.length) off.push(`${r}(doc+${m.docOverflow} main+${m.mainOverflow} ${m.bad.slice(0, 2).join(",")})`);
    if (!m.nav || (w <= 820 && (!m.nav.shown || m.nav.items !== 5 || m.nav.bottom > m.nav.vh + 1))) navBad.push(r);
    if (w <= 820 && ["city", "hub", "command", "operations", "remote"].includes(r) && m.nav?.on !== r) hidden.push(`${r}->${m.nav?.on}`); }
  log(`${label}: no horizontal overflow or off-screen elements on any of ${routes.length} destinations`, off.length === 0, off.slice(0, 6).join(" ; "));
  log(`${label}: the bottom navigation is visible, complete and inside the screen on every destination`, navBad.length === 0, navBad.slice(0, 5).join(" "));
  log(`${label}: the bottom navigation highlights the current destination`, hidden.length === 0, hidden.join(" "));
  log(`${label}: no page errors`, errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | ")); await ctx.close(); }
{ const { ctx, page } = await mk(1440, 900, false); await page.goto(BASE + "/"); await page.waitForTimeout(3500);
  log("desktop: the bottom navigation is hidden (desktop keeps the full city experience)", await page.evaluate(() => getComputedStyle(document.getElementById("mnav")).display === "none")); await ctx.close(); }
{ const { ctx, page } = await mk(390, 844, true); await page.goto(BASE + "/"); await page.waitForSelector(".jc-stage, .jc-card", { timeout: 90000 }); await page.waitForTimeout(2500);
  await page.locator('#mnav a[data-route="hub"]').click(); await page.waitForTimeout(1200); const a = await page.evaluate(() => location.hash);
  await page.locator('#mnav a[data-route="operations"]').click(); await page.waitForTimeout(1500); const b = await page.evaluate(() => location.hash);
  await page.locator('#mnav a[data-route="city"]').click(); await page.waitForTimeout(2500); const c = await page.evaluate(() => location.hash);
  log("phone: tapping the bottom bar navigates (Hub, Operations, back to City) without a reload", a === "#/hub" && b === "#/operations" && c === "#/city");
  const sa = await page.evaluate(() => { const cs = getComputedStyle(document.getElementById("mnav")); return cs.paddingBottom; }); log("phone: the bottom bar reserves space for the home indicator (safe-area inset)", /px/.test(sa) && parseFloat(sa) >= 6, sa);
  await ctx.close(); }
const man = await (await fetch(BASE + "/manifest.webmanifest")).json();
log("installable web app manifest: standalone, 192/512 icons, maskable icon, dark theme colours", man.display === "standalone" && man.icons.some((i) => i.sizes === "192x192") && man.icons.some((i) => i.sizes === "512x512") && man.icons.some((i) => i.purpose === "maskable") && man.theme_color === "#03020d", `${man.display} ${man.theme_color}`);
await browser.close(); console.log(R.join("\n")); process.exit(R.some((x) => x.startsWith("FAIL")) ? 1 : 0);
