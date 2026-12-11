import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}` };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const cfg = await (await fetch(BASE + "/api/ui/apps", { headers: H })).json();
const hubItems = cfg.filter((a) => a.hub !== null).sort((a, b) => a.hub - b.hub);
const drawer = cfg.filter((a) => a.nav);
log("config: exactly 14 hub items in the requested order", hubItems.map((a) => a.hub_label).join("|") === "Dashboard|AI Assistant|Voice Centre|Kali Terminal|JARVIS City|Agent HQ|Modules|Downloads|VPN Centre|NEXUS Exchange|Discord Bot Factory|PS4 Tools|Settings|System Monitor");
log("config: no duplicate routes in the menu", new Set(drawer.map((a) => a.route)).size === drawer.length, `${drawer.length} entries`);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
for (const [label, w, h, mob] of [["desktop", 1440, 900, false], ["phone", 390, 844, true]]) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, hasTouch: mob, isMobile: mob });
  await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN);
  const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message));
  await page.goto(BASE + "/"); await page.waitForSelector(".jc-stage", { timeout: 60000 }); await page.waitForTimeout(2500);
  log(`${label}: the app opens directly into JARVIS City (no hash, no Back control)`, ["", "#/city"].includes(await page.evaluate(() => location.hash)) && await page.locator("#backbar").isHidden() && (await page.locator(".jc-canvas").count()) + (await page.locator(".jc-flat").count()) === 1);
  log(`${label}: there is no sidebar, no navigation drawer and no ☰ button`, (await page.locator("nav:not(.mnav), .nav, #navToggle, #navList, .nav-scrim").count()) === 0);
  await page.goto(BASE + "/#/hub"); await page.waitForSelector(".hub-node", { timeout: 15000 }); await page.waitForTimeout(1200);
  const nodes = await page.locator(".hub-node").count(); log(`${label}: 14 navigation icons around the central logo`, nodes === 14, `${nodes}`);
  const geo = await page.evaluate(() => { const vw = innerWidth, vh = innerHeight; const core = document.querySelector(".hub-core").getBoundingClientRect(); const cx = core.x + core.width / 2, cy = core.y + core.height / 2;
    const ns = [...document.querySelectorAll(".hub-node")].map((n) => { const b = n.getBoundingClientRect(); return { l: b.left, r: b.right, t: b.top, b: b.bottom, w: b.width, d: Math.hypot(b.x + b.width / 2 - cx, b.y + b.height / 2 - cy) }; });
    const ds = ns.map((n) => n.d); return { clipped: ns.filter((n) => n.l < 0 || n.r > vw + 0.5 || n.t < 0).length, minW: Math.min(...ns.map((n) => n.w)), spread: Math.max(...ds) - Math.min(...ds), overflow: document.documentElement.scrollWidth > vw + 1, logoVisible: core.width > 40 && core.top >= 0 && core.bottom <= vh }; });
  log(`${label}: icons sit on one circle around the logo, none clipped, no overflow`, geo.clipped === 0 && geo.spread < 6 && !geo.overflow && geo.logoVisible, JSON.stringify(geo));
  log(`${label}: icons are tappable size (>= 40 px)`, geo.minW >= 40, `${geo.minW.toFixed(0)} px`);
  // click every hub icon
  let bad = [];
  for (const a of hubItems) {
    await page.goto(BASE + "/#/hub"); await page.waitForSelector(".hub-node"); await page.waitForTimeout(250);
    const node = page.locator(`.hub-node[data-key="${a.route}"]`); if (!(await node.count())) { bad.push(`${a.hub_label}: icon missing`); continue; }
    await node.dispatchEvent("click"); await page.waitForTimeout(1100);
    const st = await page.evaluate((r) => ({ hash: location.hash, back: !document.getElementById("backbar").hidden && /RETURN TO JARVIS CITY/.test(document.getElementById("backbar").innerText), view: !!document.querySelector(".view:not([hidden]) > *"), err: !!document.querySelector(".view:not([hidden]) .card h3")?.innerText.match(/^Error$/) }), a.route);
    if (st.hash !== `#/${a.route}` || (!st.back && a.route !== "city") || !st.view || st.err) bad.push(`${a.hub_label} -> ${JSON.stringify(st)}`);
    else if (a.route !== "city") { await page.locator("#backToDashboard").click(); await page.waitForTimeout(900); if (!(await page.evaluate(() => location.hash.includes("city") && !!document.querySelector(".jc-card") && document.getElementById("backbar").hidden))) bad.push(`${a.hub_label}: RETURN TO JARVIS CITY did not return to the city`); }
  }
  log(`${label}: every circular icon opens its page, shows RETURN TO JARVIS CITY, and it returns to the city`, !bad.length, bad.join(" ;; ") || `${hubItems.length}/${hubItems.length}`);
  // drawer: every page of the single config is a real page with a back control; active item is highlighted
  const broken = [];
  for (const a of drawer) {
    await page.goto(BASE + `/#/${a.route}`); await page.waitForTimeout(700);
    const st = await page.evaluate((r) => ({ hash: location.hash, back: !document.getElementById("backbar").hidden || r === "city", content: (document.querySelector(".view:not([hidden])")?.innerText || "").length > 20 && document.querySelector(".view:not([hidden]) > .card > h3")?.textContent !== "Error" && !/Cannot read|is not defined|undefined is not/i.test(document.querySelector(".view:not([hidden])")?.innerText || "") }), a.route);
    if (st.hash !== `#/${a.route}` || !st.back || !st.content) broken.push(`${a.name}(${a.route}) ${JSON.stringify(st)}`);
  }
  log(`${label}: all ${drawer.length} menu pages open real content with a back control`, !broken.length, broken.slice(0, 4).join(" ;; "));
  // unknown route -> notice + dashboard, never another page silently
  await page.goto(BASE + "/#/definitely-not-a-page"); await page.waitForTimeout(1200);
  log(`${label}: an unknown link returns to JARVIS City with a notice`, (await page.evaluate(() => location.hash)).includes("city") && /Page not found/.test(await page.locator("#toasts").innerText().catch(() => "") + (await page.content())));
  if (mob) { await page.goto(BASE + "/#/hub"); await page.waitForSelector(".hub-toggle"); await page.locator(".hub-toggle").click(); await page.waitForTimeout(400);
    const li = await page.locator(".hub-li").count(); log("phone: list view lists all items", li === 14, `${li}`); await page.locator(".hub-li").nth(5).click(); await page.waitForTimeout(900); log("phone: list item opens its page", (await page.evaluate(() => location.hash)) === `#/${hubItems[5].route}`); }
  log(`${label}: no page errors across the whole walk`, errs.length === 0, [...new Set(errs)].slice(0, 3).join(" | "));
  await ctx.close();
}
await browser.close(); console.log(R.join("\n")); process.exit(R.some((l) => l.startsWith("FAIL")) ? 1 : 0);
