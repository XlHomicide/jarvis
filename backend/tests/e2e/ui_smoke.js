// End-to-end HUD test: drives the real JARVIS server in Chromium via Playwright.
// Usage: node ui_smoke.js <base_url> <owner_token> <artifact_dir>
const { chromium } = require("playwright");

(async () => {
  const [base, token, out] = process.argv.slice(2);
  const errors = [];
  const results = {};
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1600, height: 960 } });
  const p = await ctx.newPage();
  p.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text()); });
  p.on("pageerror", (e) => errors.push("pageerror: " + e.message));

  // 1. boot sequence shows real subsystem status, then the HUD
  await p.goto(`${base}/#token=${token}`);
  await p.waitForSelector(".boot-log .ln", { timeout: 15000 });
  await p.waitForFunction(() => /operational|degraded/.test(document.querySelector(".boot-log")?.textContent || ""), null, { timeout: 15000 });
  results.boot_lines = await p.$$eval(".boot-log .ln", (els) => els.length);
  results.boot_text = await p.$eval(".boot-log", (e) => e.textContent.slice(0, 400));
  await p.waitForSelector(".topbar", { timeout: 20000 });
  await p.waitForTimeout(1800);
  results.token_removed_from_url = !(await p.evaluate(() => location.hash.includes("token")));
  await p.screenshot({ path: `${out}/e2e-01-command.png` });

  // 2. conversation round trip (offline mode answers with real data)
  await p.fill(".composer textarea", "how much space do I have left?");
  await p.keyboard.press("Enter");
  await p.waitForFunction(() => [...document.querySelectorAll(".msg.assistant")].some((e) => /free/.test(e.textContent)), null, { timeout: 15000 });
  results.chat = "ok";
  results.tool_chip = await p.$$eval(".chip.ok", (els) => els.length);

  // 3. high-risk command from the console -> approval modal -> deny -> command not executed
  await p.evaluate(() => (location.hash = "#terminal"));
  await p.waitForSelector(".term-input input");
  await p.fill(".term-input input", `rm -rf ${process.env.E2E_VICTIM || "/tmp/jarvis-e2e-victim"}`);
  await p.keyboard.press("Enter");
  await p.waitForSelector(".approval", { timeout: 10000 });
  results.approval_risk = await p.$eval(".approval .tag", (e) => e.textContent);
  await p.screenshot({ path: `${out}/e2e-02-approval.png` });
  await p.click(".approval .modal-foot .btn.ghost"); // Deny
  await p.waitForFunction(() => /Permission denied/.test(document.querySelector(".term").textContent), null, { timeout: 10000 });
  results.denied_in_console = true;

  // 4. emergency stop and resume
  await p.click(".estop");
  await p.waitForFunction(() => document.querySelector(".estop").classList.contains("active"), null, { timeout: 5000 });
  results.estop_active = true;
  await p.screenshot({ path: `${out}/e2e-03-estop.png` });
  await p.click(".estop");
  await p.waitForSelector(".overlay .btn.primary");
  await p.click(".overlay .btn.primary");
  await p.waitForFunction(() => !document.querySelector(".estop").classList.contains("active"), null, { timeout: 5000 });
  results.estop_resumed = true;

  // 5. settings persist (appearance theme)
  await p.evaluate(() => (location.hash = "#settings/appearance"));
  await p.waitForSelector('select[name="theme"]');
  await p.selectOption('select[name="theme"]', "mark-vii");
  await p.click(".panel-body .btn.primary");
  await p.waitForFunction(() => document.documentElement.dataset.theme === "mark-vii", null, { timeout: 5000 });
  await p.screenshot({ path: `${out}/e2e-04-theme.png` });
  await p.reload();
  await p.waitForSelector(".topbar", { timeout: 20000 });
  results.theme_after_reload = await p.evaluate(() => document.documentElement.dataset.theme);
  await p.selectOption('select[name="theme"]', "stark").catch(() => {});
  await p.click(".panel-body .btn.primary").catch(() => {});

  // 6. every view loads without errors
  for (const v of ["system", "bots", "projects", "files", "terminal", "tasks", "memory", "plugins", "security", "updates", "settings", "command"]) {
    await p.evaluate((v) => (location.hash = "#" + v), v);
    await p.waitForTimeout(1200);
    const fail = await p.$$eval(".callout.err", (els) => els.map((e) => e.textContent).filter((t) => /Failed to load/.test(t)));
    if (fail.length) errors.push(`${v}: ${fail.join(";")}`);
    await p.screenshot({ path: `${out}/e2e-view-${v}.png` });
  }

  // 7. phone layout + lock screen for unpaired devices
  const m = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  const mp = await m.newPage();
  mp.on("pageerror", (e) => errors.push("mobile: " + e.message));
  await mp.goto(`${base}/`);
  await mp.waitForSelector(".lock", { timeout: 10000 });
  results.lock_screen = true;
  await mp.screenshot({ path: `${out}/e2e-05-mobile-lock.png` });
  await mp.goto(`${base}/#token=${token}`);
  await mp.waitForSelector(".topbar", { timeout: 20000 });
  await mp.waitForTimeout(2500);
  results.mobile_overflow = await mp.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  await mp.screenshot({ path: `${out}/e2e-06-mobile-command.png` });

  await b.close();
  console.log(JSON.stringify({ results, errors }));
  process.exit(errors.length ? 2 : 0);
})().catch((e) => { console.log(JSON.stringify({ fatal: String(e) })); process.exit(1); });
