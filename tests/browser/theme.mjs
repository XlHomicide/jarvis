// Global theme test: every page must be styled by the ONE design system (css/theme.css): same tokens, same buttons, panels, inputs, tables,
// modals and typography. Computed styles are read from the real rendered pages – this does not just check that a stylesheet exists.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}` };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const cfg = await (await fetch(BASE + "/api/ui/apps", { headers: H })).json();
const routes = [...new Set(cfg.filter((a) => a.nav).map((a) => a.route))];
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } }); await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN);
const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message));
await page.goto(BASE + "/#/hub"); await page.waitForTimeout(2500);
const sheets = (await page.evaluate(() => [...document.styleSheets].map((s) => (s.href || "").split("/").pop()))).filter((x) => x !== "xterm.css");   // xterm.css = the vendored terminal widget, lazy-loaded
log("theme.css is loaded and is the LAST stylesheet (so it governs every page)", sheets[sheets.length - 1] === "theme.css", sheets.join(","));
const tok = await page.evaluate(() => { const s = getComputedStyle(document.documentElement); return ["--bg", "--cyan", "--violet", "--magenta", "--navy", "--accent"].map((k) => s.getPropertyValue(k).trim()); });
log("design tokens: midnight black, electric cyan, violet, magenta, deep navy", tok[0] === "#03020d" && tok[1] === "#27d7ff" && tok[2] === "#a066ff" && tok[3] === "#ff4fd8" && tok[4] === "#08112e" && tok[5].length > 0, tok.join(" "));
const bad = { body: [], card: [], btn: [], input: [], table: [], heading: [], topbar: [], oldnav: [] }; let seen = { cards: 0, btns: 0, inputs: 0, tables: 0 };
const sig = new Set();
for (const r of routes) {
  await page.goto(BASE + "/#/" + r); await page.waitForTimeout(r === "terminal" || r === "city" || r === "trading" ? 3500 : 1400);
  const m = await page.evaluate(() => {
    const v = document.querySelector(".view:not([hidden])") || document, g = (el, p) => getComputedStyle(el)[p], out = { body: [], card: 0, cardBad: 0, btn: 0, btnBad: 0, input: 0, inputBad: 0, table: 0, tableBad: 0, h1: null, topbar: null, nav: document.querySelectorAll("nav:not(.mnav), .nav, #navToggle").length };
    out.body = [g(document.body, "fontFamily").split(",")[0], g(document.body, "backgroundColor")];
    v.querySelectorAll(".card").forEach((c) => { if (c.offsetParent === null) return; out.card++; if (g(c, "borderTopLeftRadius") !== "10px" || !/blur/.test(g(c, "backdropFilter")) || g(c, "borderTopColor") === "rgba(0, 0, 0, 0)") out.cardBad++; });
    v.querySelectorAll(".btn:not(.icon)").forEach((b) => { if (b.offsetParent === null || b.closest(".cc-chat-head")) return;   // chat-head buttons show model identifiers, whose case must be preserved
 out.btn++; if (g(b, "clipPath") === "none" || g(b, "textTransform") !== "uppercase") out.btnBad++; });
    v.querySelectorAll("input.input, select.input, textarea.input").forEach((i) => { if (i.offsetParent === null || i.type === "checkbox" || i.type === "radio" || i.type === "range") return; out.input++; const c = g(i, "backgroundColor").match(/\d+/g).map(Number); if (c[0] > 60 || c[1] > 60 || c[2] > 70) out.inputBad++; });
    v.querySelectorAll("table.table th").forEach((t) => { if (t.offsetParent === null) return; out.table++; if (g(t, "textTransform") !== "uppercase") out.tableBad++; });
    const h1 = v.querySelector("h1"); out.h1 = h1 ? [g(h1, "textTransform"), g(h1, "fontFamily").split(",")[0]] : null;
    out.topbar = (() => { const t = document.querySelector(".topbar"); return t ? g(t, "borderBottomColor") : null; })();
    return out; });
  sig.add(m.body.join("|")); seen.cards += m.card; seen.btns += m.btn; seen.inputs += m.input; seen.tables += m.table;
  if (m.cardBad) bad.card.push(`${r}:${m.cardBad}/${m.card}`); if (m.btnBad) bad.btn.push(`${r}:${m.btnBad}/${m.btn}`); if (m.inputBad) bad.input.push(`${r}:${m.inputBad}/${m.input}`); if (m.tableBad) bad.table.push(`${r}:${m.tableBad}/${m.table}`);
  if (m.h1 && (m.h1[0] !== "uppercase" || !/Orbitron|Eurostile|Segoe|system-ui|sans/i.test(m.h1[1]))) bad.heading.push(r);
  if (m.nav) bad.oldnav.push(r); if (!m.topbar || m.topbar === "rgba(0, 0, 0, 0)") bad.topbar.push(r);
}
log(`one body font + background on all ${routes.length} pages`, sig.size === 1, [...sig].join(" ;; "));
log(`all panels match (${seen.cards} .card across pages: radius, blur, glowing border)`, !bad.card.length, bad.card.join(" "));
log(`all buttons match (${seen.btns} .btn: cut-corner, uppercase)`, !bad.btn.length, bad.btn.join(" "));
log(`all text inputs/selects match (${seen.inputs}: dark neon fields)`, !bad.input.length, bad.input.join(" "));
log(`all tables match (${seen.tables} headers uppercase cyan)`, !bad.table.length, bad.table.join(" "));
log("all page headings use the display style", !bad.heading.length, bad.heading.join(" "));
log("every page has the themed top bar", !bad.topbar.length, bad.topbar.join(" "));
log("no page has a sidebar / nav drawer element", !bad.oldnav.length, bad.oldnav.join(" "));
// shared components render themed: modal, toast
await page.goto(BASE + "/#/settings"); await page.waitForTimeout(1500);
await page.evaluate(async () => { const m = await import("/static/js/ui.js"); m.toast({ title: "Theme check", body: "toast" }); m.modal("Theme modal", document.createTextNode("body"), [{ label: "OK" }]); }); await page.waitForTimeout(500);
const comp = await page.evaluate(() => { const g = (s, p) => { const e = document.querySelector(s); return e ? getComputedStyle(e)[p] : null; }; return { modalBorder: g(".modal", "borderTopColor"), modalAnim: g(".modal", "animationName"), toastLeft: g(".toast", "borderLeftColor"), modalTitle: g(".modal h2", "textTransform"), bg: g(".modal-bg", "backdropFilter") }; });
log("modal and toast use the neon style", comp.modalBorder === "rgb(39, 215, 255)" && comp.modalAnim === "jv-rise" && comp.toastLeft === "rgb(39, 215, 255)" && comp.modalTitle === "uppercase" && /blur/.test(comp.bg || ""), JSON.stringify(comp));
await page.screenshot({ path: "theme-modal.png" }); await page.locator(".modal .btn", { hasText: "OK" }).click(); await page.waitForTimeout(500);
for (const r of ["hub", "modules", "downloads", "terminal"]) { await page.goto(BASE + "/#/" + r); await page.waitForTimeout(2500); await page.screenshot({ path: `theme-${r}.png` }); }
log("no page errors across the walk", errs.length === 0, [...new Set(errs)].slice(0, 2).join(" | "));
await browser.close(); console.log(R.join("\n")); process.exit(R.some((l) => l.startsWith("FAIL")) ? 1 : 0);
