import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const api = async (p, o = {}) => (await fetch(BASE + p, { headers: H, ...o })).json();
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1360, height: 900 } });
await ctx.grantPermissions(["clipboard-read", "clipboard-write"], { origin: BASE });
await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN);
const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message));
const body = () => page.locator("#main").innerText();

// ---------------------------------------------------------------- VPN & Privacy
await page.goto(BASE + "/#/vpn"); await page.waitForTimeout(3000);
let t = await body();
log("VPN page: banner shows nothing active yet", /Active now/.test(t) && /Disconnected/.test(t));
const ov = await api("/api/privacy/overview");
if (ov.nordvpn.installed) {   // NordVPN is now installed on this machine: assert the real detection instead of the installer path
  log("VPN page: NordVPN reported as installed (real detection), no installer offered", !/nordvpn is not installed/i.test(t) && !(await page.getByRole("button", { name: "Show the official installer" }).count()), `installed=${ov.nordvpn.installed} connected=${ov.nordvpn.connected}`);
  log("VPN page: no Tor tab any more (Tor has its own Tor Centre page)", (await page.getByRole("button", { name: "Tor", exact: true }).count()) === 0);
} else {
  log("VPN page: NordVPN reported as not installed (real detection) with install assistant", /nordvpn is not installed/i.test(t) && await page.getByRole("button", { name: "Show the official installer" }).isVisible());
  await page.getByRole("button", { name: "Show the official installer" }).click(); await page.waitForTimeout(3500);
  const modal = await page.locator(".modal").innerText().catch(() => "");
  log("official installer is shown for READING (url + sha256), not run", /nordcdn\.com/.test(modal) && /SHA-256 [0-9a-f]{64}/.test(modal) && /does not run this/.test(modal) || /Could not fetch/.test(await page.locator("#toasts").innerText()), modal.slice(0, 90).replace(/\n/g, " "));
  await page.keyboard.press("Escape"); await page.locator(".modal-bg").click({ position: { x: 5, y: 5 } }).catch(() => {});
  await page.getByRole("button", { name: "Cancel" }).click().catch(() => {});
}
// Tor Centre (its own page), real tor
await page.goto(BASE + "/#/tor"); await page.waitForTimeout(2500);
log("Tor tab: shows installed + STOPPED", /STOPPED/.test(await body()) && !/tor is not installed/i.test(await body()));
await page.getByRole("button", { name: "Start Tor" }).click();
let sawProgress = false, connected = false, shot = false;
for (let i = 0; i < 60 && !connected; i++) { await page.waitForTimeout(1500); const b = await body(); if (/Bootstrap \d+%/.test(b)) { const m = b.match(/Bootstrap (\d+)%/); if (m && +m[1] > 0 && +m[1] < 100) sawProgress = true; } if (/CONNECTED \(verified\)/.test(b)) connected = true; }
log("Tor tab: live bootstrap progress is displayed", sawProgress || connected);
log("Tor tab: shows CONNECTED only after bootstrap + exit verification", connected, connected ? (await body()).match(/exit ip\s*([\d.]+)/i)?.[1] : "never verified");
const st = await api("/api/tor/status?verify=true"); log("API agrees: bootstrapped 100%, verified through the Tor Project check", st.connected && st.bootstrap.progress === 100 && !!st.exit_ip, `exit ${st.exit_ip}`);
t = await body(); log("Tor tab: circuits and the browser-usage guidance are shown", /current circuits/i.test(t) && /socks5h:\/\/127\.0\.0\.1:9150/.test(t) && /torsocks/.test(t));
await page.locator("a.back-btn, #backToDashboard").first().scrollIntoViewIfNeeded().catch(() => {});
await page.getByRole("button", { name: "Stop Tor" }).click(); await page.waitForTimeout(3500);
log("Stop Tor really stops it", /STOPPED/.test(await body()) && (await api("/api/tor/status")).running === false);
await page.screenshot({ path: "vpn-tor.png" });
// restart then config
await page.getByRole("button", { name: "Start Tor" }).click(); await page.waitForTimeout(2500);
await page.getByRole("button", { name: /Restart/ }).click(); await page.waitForTimeout(3000); log("Restart works", (await api("/api/tor/status")).running === true);
await page.getByRole("button", { name: "Stop Tor" }).click(); await page.waitForTimeout(2500);
const bad = await fetch(BASE + "/api/tor/config", { method: "PUT", headers: H, body: JSON.stringify({ exit_countries: ["gbr"] }) });
log("invalid Tor config is rejected with a clear message", bad.status === 400 && /two-letter/.test((await bad.json()).detail));
await page.goto(BASE + "/#/vpn"); await page.waitForTimeout(2000); await page.getByRole("button", { name: "Other VPN profiles" }).click(); await page.waitForTimeout(1500);
log("Other VPN tab (NetworkManager profiles) still works", /profiles \(\d+\)/i.test(await body()));

// ---------------------------------------------------------------- Terminal
await page.goto(BASE + "/#/terminal"); await page.waitForTimeout(2500);
const mk = async (cwd) => { await page.getByText("+ New terminal").click(); await page.waitForTimeout(400); await page.locator(".modal input").fill(cwd); await page.getByRole("button", { name: "Open", exact: true }).click(); await page.waitForTimeout(2000); };
await mk("/tmp"); await mk("/var");
const tabs = await page.locator(".tabs .tab, .tabs button").allInnerTexts(); log("multiple terminal sessions / tabs", tabs.filter((x) => /Terminal/i.test(x)).length >= 2, tabs.join(" | "));
const rows = () => page.locator(".xterm-rows:visible").first().innerText();
await page.locator(".xterm:visible").first().click(); await page.keyboard.type("pwd\n"); await page.waitForTimeout(900);
log("second session runs in its own directory", /^\/var$/m.test(await rows()));
await page.getByRole("button", { name: /Terminal \d+/ }).first().click(); await page.waitForTimeout(600); await page.locator(".xterm:visible").first().click(); await page.keyboard.type("pwd\n"); await page.waitForTimeout(800);
log("first session still has its own directory", /^\/tmp$/m.test(await rows()));
await page.keyboard.type("stty size\n"); await page.waitForTimeout(800); const sz1 = (await rows()).match(/^(\d+) (\d+)$/m);
await page.setViewportSize({ width: 900, height: 700 }); await page.waitForTimeout(1200); await page.keyboard.type("stty size\n"); await page.waitForTimeout(800);
const all = [...(await rows()).matchAll(/^(\d+) (\d+)$/gm)]; const sz2 = all[all.length - 1];
log("terminal resizing reaches the real PTY (stty size changes)", !!sz1 && !!sz2 && (sz1[2] !== sz2[2] || sz1[1] !== sz2[1]), `${sz1?.[0]} -> ${sz2?.[0]}`);
await page.keyboard.type("python3 -c \"print('PY_' + str(6*7))\"\n"); await page.waitForTimeout(900); log("Python runs interactively", /PY_42/.test(await rows()));
await page.keyboard.type("node -e \"console.log('JS_' + (6*7))\"\n"); await page.waitForTimeout(1200); log("Node.js runs", /JS_42/.test(await rows()));
await page.keyboard.type("git --version\n"); await page.waitForTimeout(700); log("git runs", /git version/.test(await rows()));
await page.keyboard.type("python3\n"); await page.waitForTimeout(900); await page.keyboard.type("1+1\n"); await page.waitForTimeout(500); log("interactive prompt: python REPL answers", /^2$/m.test(await rows()));
await page.keyboard.type("exit()\n"); await page.waitForTimeout(500);
await page.keyboard.type("printf 'Name? '; read n; echo HELLO_$n\n"); await page.waitForTimeout(500); await page.keyboard.type("Kali\n"); await page.waitForTimeout(700); log("interactive prompt: answers typed to the shell", /HELLO_Kali/.test(await rows()));
await page.keyboard.type("sleep 100\n"); await page.waitForTimeout(700); await page.keyboard.press("Control+C"); await page.waitForTimeout(600); await page.keyboard.type("echo AFTER_CTRL_C\n"); await page.waitForTimeout(700);
log("Ctrl+C interrupts a running command (keyboard)", /\^C/.test(await rows()) && /AFTER_CTRL_C/.test(await rows()));
await page.keyboard.type("echo COPYME_12345\n"); await page.waitForTimeout(600);
await page.getByRole("button", { name: "Clear" }).click(); await page.waitForTimeout(400); log("Clear empties the scrollback", !/COPYME_12345/.test(await rows()) );
await page.evaluate(() => navigator.clipboard.writeText("echo PASTED_OK_77\n")); await page.getByRole("button", { name: "Paste" }).click(); await page.waitForTimeout(900); log("Paste sends clipboard text to the terminal", /PASTED_OK_77/.test(await rows()));
await page.keyboard.type("echo SELECTME\n"); await page.waitForTimeout(500); await page.evaluate(() => window.getSelection().removeAllRanges());
log("process status line shows cwd + program", /cwd .*\/tmp|cwd \/tmp/.test(await page.locator(".mono.muted").first().innerText()), await page.locator(".mono.muted").first().innerText());
// AI terminal is separate
const ai = await api("/api/tools/execute", { method: "POST", body: JSON.stringify({ tool: "terminal_run", args: { command: "echo AI_OWN_SESSION && pwd" } }) });
await page.waitForTimeout(6500);
const tabs2 = await page.locator(".tabs button").allInnerTexts(); log("AI works in its own '◆ JARVIS (AI)' tab", ai.ok && /AI_OWN_SESSION/.test(ai.result.output) && tabs2.some((x) => /◆ JARVIS \(AI\)/.test(x)), tabs2.join(" | "));
log("AI output did not appear in the user's tab", !/AI_OWN_SESSION/.test(await rows()));
log("no page errors", errs.length === 0, errs.join(" | ")); await browser.close();
console.log(R.join("\n")); process.exit(R.some((l) => l.startsWith("FAIL")) ? 1 : 0);
