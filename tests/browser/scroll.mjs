import { chromium } from "playwright-core";
const b = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
const mk = async (w, h, mob) => { const ctx = await b.newContext({ viewport: { width: w, height: h }, hasTouch: mob, isMobile: mob });
  await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, process.env.TOKEN); return [ctx, await ctx.newPage()]; };
// 1. wheel scrolling on long pages (desktop)
let [ctx, p] = await mk(1280, 700, false);
for (const r of ["settings", "modules", "trading", "system", "vpn", "discord"]) {
  await p.goto((process.env.BASE || "http://127.0.0.1:8790") + "/#/" + r); await p.waitForTimeout(2200);
  const before = await p.evaluate(() => { const m = document.getElementById("main"); return [m.scrollTop, m.scrollHeight, m.clientHeight, getComputedStyle(m).overflowY]; });
  await p.mouse.move(640, 400); await p.mouse.wheel(0, 600); await p.waitForTimeout(500);
  const after = await p.evaluate(() => document.getElementById("main").scrollTop);
  console.log("wheel", r.padEnd(9), `scrollHeight=${before[1]} client=${before[2]} overflow=${before[3]}`, before[1] > before[2] ? (after > 0 ? `scrolled to ${after}` : "FAILED TO SCROLL") : "(fits, nothing to scroll)");
}
await ctx.close();
// 2. touch drag scrolling (phone) via CDP touch events
[ctx, p] = await mk(390, 700, true);
await p.goto((process.env.BASE || "http://127.0.0.1:8790") + "/#/settings"); await p.waitForTimeout(2500);
const cdp = await ctx.newCDPSession(p);
await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 195, y: 600 }] });
for (let i = 1; i <= 12; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 195, y: 600 - i * 30 }] });
await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
await p.waitForTimeout(700);
const top = await p.evaluate(() => document.getElementById("main").scrollTop);
console.log("touch swipe on settings -> scrollTop =", top, top > 0 ? "(native touch scrolling works)" : "FAILED TO SCROLL");
// 3. chat composer stays visible when the visible viewport shrinks (keyboard open)
for (const h of [844, 420]) {
  await p.setViewportSize({ width: 390, height: h }); await p.goto((process.env.BASE || "http://127.0.0.1:8790") + "/#/chat"); await p.waitForTimeout(1500);
  const r = await p.evaluate(() => { const c = [...document.querySelectorAll(".composer, .cc-composer")].find((e) => e.offsetParent); const b = c.getBoundingClientRect(); return { composerBottom: Math.round(b.bottom), innerH: innerHeight, vvh: getComputedStyle(document.documentElement).getPropertyValue("--vvh") }; });
  console.log(`chat @${h}px:`, JSON.stringify(r), r.composerBottom <= r.innerH ? "input visible" : "INPUT OFF-SCREEN");
}
await ctx.close(); await b.close();
