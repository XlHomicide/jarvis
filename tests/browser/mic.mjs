import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790";
const report = [];
const log = (name, ok, detail) => { report.push(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  – " + detail : ""}`); };

async function session({ fakeDevice, perm }) {
  const args = ["--no-sandbox"];
  if (fakeDevice) args.push("--use-fake-device-for-media-stream");
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 } });
  await ctx.grantPermissions(perm === "granted" ? ["microphone"] : [], { origin: BASE });   // "denied" = nothing granted: the prompt is declined
  await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; window.__gum = 0;
    const o = navigator.mediaDevices?.getUserMedia?.bind(navigator.mediaDevices);
    if (o) navigator.mediaDevices.getUserMedia = (...a) => { window.__gum++; return o(...a); };
    window.__long = 0; try { new PerformanceObserver((l) => l.getEntries().forEach((e) => { if (e.duration > 120) window.__long++; })).observe({ entryTypes: ["longtask"] }); } catch {} }, TOKEN);
  const page = await ctx.newPage(); const errs = [];
  page.on("pageerror", (e) => errs.push(e.message));
  return { browser, ctx, page, errs };
}
const scrollWorks = async (page, route) => {
  await page.evaluate((r) => (location.hash = "#/" + r), route); await page.waitForTimeout(1200);
  await page.mouse.move(640, 400); await page.mouse.wheel(0, 500); await page.waitForTimeout(400);
  return page.evaluate(() => document.getElementById("main").scrollTop);
};
const nav = async (page) => { for (const r of ["hub", "modules", "settings", "speech"]) { await page.evaluate((r) => (location.hash = "#/" + r), r); await page.waitForTimeout(500); const ok = await page.evaluate((r) => location.hash === "#/" + r && !!document.querySelector(".view:not([hidden])"), r); if (!ok) return false; } return true; };
const status = (page) => page.evaluate(async () => { const m = await import("/static/js/mic.js"); const s = m.mic.snapshot(); return { status: s.status, permission: s.permission, devices: s.devices.length, error: s.error }; });
const openSpeech = async (page) => { await page.goto(BASE + "/#/speech"); await page.waitForTimeout(2500); };

// 1. ALLOW ---------------------------------------------------------------------------------------------------------
{ const { browser, page, errs } = await session({ fakeDevice: true, perm: "granted" });
  await openSpeech(page);
  await page.waitForTimeout(1500); await page.evaluate(() => { window.__long = 0; });   // count stalls only during the microphone flow
  const before = await status(page);
  log("opening the Voice page does NOT trigger a microphone request", (await page.evaluate(() => window.__gum)) === 0, `getUserMedia calls: ${await page.evaluate(() => window.__gum)}`);
  log("ALLOW: page shows the microphone is allowed", await page.getByText(/Allowed/).first().isVisible());
  await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); await mic.acquire(""); mic.release(); });
  const after = await status(page);
  log("ALLOW: opening and releasing works, interface responsive", after.permission === "granted" && after.status === "idle", JSON.stringify(after));
  log("ALLOW: scrolling works right after allowing", (await scrollWorks(page, "settings")) > 0);
  log("ALLOW: navigation works", await nav(page));
  // start listening (real stream + meter timer) and keep scrolling while it runs
  await page.evaluate(async () => { const { voice } = await import("/static/js/voice.js"); await voice.start("push"); });
  await page.waitForTimeout(800);
  const live = await status(page); log("ALLOW: microphone active while listening", live.status === "active", live.status);
  log("ALLOW: scrolling works while the microphone is live", (await scrollWorks(page, "modules")) > 0);
  const gumDuring = await page.evaluate(() => window.__gum);
  // 5 simultaneous requests must share one
  await page.evaluate(async () => { const { voice } = await import("/static/js/voice.js"); voice.close(); });
  const g0 = await page.evaluate(() => window.__gum);
  await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); await Promise.all([1, 2, 3, 4, 5].map(() => mic.acquire(""))); });
  const g1 = await page.evaluate(() => window.__gum);
  log("concurrent requests share ONE getUserMedia call", g1 - g0 === 1, `5 callers -> ${g1 - g0} call(s)`);
  const ended = await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); const t = mic.stream.getAudioTracks()[0]; mic.release(); return { state: t.readyState, ctx: mic.ctx === null, stream: mic.stream === null }; });
  log("release stops the hardware track and closes the audio graph", ended.state === "ended" && ended.ctx && ended.stream, JSON.stringify(ended));
  const lt = await page.evaluate(() => window.__long);
  log("no main-thread stalls > 120 ms during the allow flow", lt === 0, `${lt} long task(s)`);
  log("no page errors (allow)", errs.length === 0, errs.join(" | ")); await browser.close(); }

// 2. DENY ----------------------------------------------------------------------------------------------------------
{ const { browser, page, errs } = await session({ fakeDevice: true, perm: "denied" });
  await openSpeech(page);
  await page.getByRole("button", { name: /Enable microphone|Retry/ }).first().click(); await page.waitForTimeout(1500);
  const st = await status(page);
  log("BLOCK: status reports blocked with an explanation", st.status === "denied" && /blocked/i.test(st.error || ""), JSON.stringify(st));
  log("BLOCK: a Retry button is offered", await page.getByRole("button", { name: "Retry" }).first().isVisible());
  log("BLOCK: scrolling works after blocking", (await scrollWorks(page, "settings")) > 0);
  log("BLOCK: navigation works after blocking", await nav(page));
  await page.evaluate(async () => { const { voice } = await import("/static/js/voice.js"); try { await voice.start("push"); } catch {} });
  log("BLOCK: voice stays idle, no stream leaked", await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); return mic.stream === null && mic.ctx === null; }));
  log("no page errors (block)", errs.length === 0, errs.join(" | ")); await browser.close(); }

// 3. NO MICROPHONE -------------------------------------------------------------------------------------------------
{ const { browser, page, errs } = await session({ fakeDevice: false, perm: "granted" });
  await openSpeech(page);
  // this laptop has a real microphone, so make the browser answer exactly as it does with none attached
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException("Requested device not found", "NotFoundError")); });
  await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); try { await mic.acquire(""); } catch {} });
  await page.waitForTimeout(500);
  const st = await status(page);
  log("NO DEVICE (browser NotFoundError simulated): reports 'no microphone available'", st.status === "unavailable" && /no microphone/i.test(st.error || ""), JSON.stringify(st));
  log("NO DEVICE: scrolling + navigation still work", (await scrollWorks(page, "settings")) > 0 && await nav(page));
  log("no page errors (no device)", errs.length === 0, errs.join(" | ")); await browser.close(); }

// 4. DISCONNECTED while listening + 5. prompt never answered ------------------------------------------------------
{ const { browser, page, errs } = await session({ fakeDevice: true, perm: "granted" });
  await openSpeech(page);
  await page.evaluate(async () => { const { voice } = await import("/static/js/voice.js"); await voice.start("wake"); });
  await page.waitForTimeout(600);
  await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); mic.stream.getAudioTracks()[0].dispatchEvent(new Event("ended")); });
  await page.waitForTimeout(500);
  const st = await status(page); const vstate = await page.evaluate(async () => (await import("/static/js/voice.js")).voice.state);
  log("DISCONNECTED (track 'ended' event): status + voice stops listening", st.status === "disconnected" && vstate === "idle", `mic=${st.status} voice=${vstate}`);
  log("DISCONNECTED: Retry offered", await page.getByRole("button", { name: "Retry" }).first().isVisible());
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = () => new Promise(() => {}); });   // a prompt that is never answered
  await page.evaluate(async () => { const { mic } = await import("/static/js/mic.js"); window.__p = mic.acquire("").catch(() => {}); });
  await page.waitForTimeout(500);
  log("UNANSWERED PROMPT: status shows 'waiting'", (await status(page)).status === "requesting");
  log("UNANSWERED PROMPT: scrolling works", (await scrollWorks(page, "settings")) > 0);
  log("UNANSWERED PROMPT: navigation works", await nav(page));
  log("no page errors (disconnect/pending)", errs.length === 0, errs.join(" | ")); await browser.close(); }

console.log(report.join("\n"));
process.exit(report.some((l) => l.startsWith("FAIL")) ? 1 : 0);
