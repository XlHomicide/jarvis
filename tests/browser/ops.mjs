// Operations Centre, Agent Network, Intelligence & Memory, Workflow Studio and Remote Command Centre in a real browser against a real backend.
// The only stand-in is the language model (scripted, see harness_server.py TEST_FAKE_MODEL); queueing, tools, databases and shells are real.
import { chromium } from "playwright-core";
const TOKEN = process.env.TOKEN, BASE = process.env.BASE || "http://127.0.0.1:8790", H = { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" };
const R = []; const log = (n, ok, d) => R.push(`${ok ? "PASS" : "FAIL"}  ${n}${d ? "  – " + d : ""}`);
const api = async (p, o = {}) => { const r = await fetch(BASE + p, { headers: H, ...o }); return r.json().catch(() => ({})); };
const post = (p, b) => api(p, { method: "POST", body: JSON.stringify(b ?? {}) });
process.on("uncaughtException", (e) => { console.log(R.join("\n")); console.log("CRASH: " + e.message.split("\n")[0]); process.exit(2); });
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium", args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 } }); await ctx.addInitScript((t) => { window.jarvisDesktop = { token: t, notify() {}, onCommand() {} }; }, TOKEN);
const page = await ctx.newPage(); const errs = []; page.on("pageerror", (e) => errs.push(e.message + " @ " + (e.stack || "").split("\n").slice(1, 3).join(" ").replace(/http:\/\/[^/]+/g, ""))); page.on("console", (m) => m.type() === "error" && !/Failed to load resource/.test(m.text()) && errs.push(m.text().slice(0, 150)));
page.setDefaultTimeout(20000);
const go = async (r, sel) => { await page.goto(`${BASE}/?fresh=${Date.now()}#/${r}`); await page.waitForSelector(`.view:not([hidden]) ${sel}`, { timeout: 30000 }); await page.waitForTimeout(600); };
const until = async (fn, ms = 20000) => { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await new Promise((r) => setTimeout(r, 250)); } return false; };
const V = ".view:not([hidden]) ";
const txt = (sel) => page.locator(sel === "body" || sel === "#toasts" || sel === ".modal" || sel === "#backbar" ? sel : V + sel).first().innerText();
const rows = async () => (await page.locator(V + ".op-row").allInnerTexts()).join("\n");

// ================================================================== Agent Network
await go("agentnet", ".an-agent");
log("six specialist agents are shown, each with its responsibility and tool count", (await page.locator(".an-agent").count()) === 6 && /Coding Agent/.test(await txt(".an-agents")) && /Cybersecurity Agent/.test(await txt(".an-agents")) && /\d+ tools/i.test(await txt(".an-agents")));
await page.locator("textarea").first().fill("ADDTASK please add a task for me"); await page.locator("select").first().selectOption("main"); await page.getByRole("button", { name: "Delegate task" }).click();
await until(async () => /working/i.test(await txt(".an-agents")));
log("while the task runs the Main agent card shows 'working' with the real assignment", /working/i.test(await txt(".an-agents")) && /ADDTASK/.test(await txt(".an-agents")));
const done = await until(async () => (await api("/api/agentnet/tasks")).find((t) => /ADDTASK/.test(t.instruction) && t.status === "done"));
log("the agent finished and its tool call really ran (task exists in the to-do list)", !!done && done.actions?.[0]?.tool === "add_task" && (await api("/api/tasks")).some((t) => t.title === "created by an agent"), JSON.stringify(done?.actions));
await page.waitForTimeout(3500);
log("the result and status show in the shared task list", /completed|done/i.test(await txt(".an-agents") + await txt(".op-row")) && /UI test agent answer/.test(await txt("body")));
await page.locator(".op-row", { hasText: "ADDTASK" }).getByRole("button", { name: "Details" }).click(); await page.waitForTimeout(1200);
log("execution log lines are shown for the task", /started by Main JARVIS Agent/.test(await txt("body")) && /tool add_task/.test(await txt("body")));
// stop a running task
await page.locator("textarea").first().fill("slow research job about something"); await page.locator("select").first().selectOption("research"); await page.getByRole("button", { name: "Delegate task" }).click();
await until(async () => (await api("/api/agentnet/tasks")).find((t) => /slow research/.test(t.instruction) && t.status === "running")); await page.waitForTimeout(3500);
await page.locator(".op-row", { hasText: "slow research" }).getByRole("button", { name: "Stop" }).click();
log("Stop really cancels a running agent task", !!(await until(async () => (await api("/api/agentnet/tasks")).find((t) => /slow research/.test(t.instruction) && t.status === "cancelled"))));
// failure + retry
await page.locator("textarea").first().fill("FAILME on purpose"); await page.locator("select").first().selectOption("sysadmin"); await page.getByRole("button", { name: "Delegate task" }).click();
const failed = await until(async () => (await api("/api/agentnet/tasks")).find((t) => /FAILME/.test(t.instruction) && t.status === "failed"));
log("a provider failure is recorded as failed with the real error (not hidden)", !!failed && /scripted provider failure/.test(failed.error));
await page.waitForTimeout(3500); log("failed task offers Retry", await page.locator(".op-row", { hasText: "FAILME" }).getByRole("button", { name: "Retry" }).isVisible());
// plan across agents
await page.locator('input[placeholder^="A bigger goal"]').fill("ship the new report feature"); await page.getByRole("button", { name: "Plan across agents" }).click();
const comb = await until(async () => (await api("/api/agentnet/tasks")).find((t) => t.kind === "combine" && t.status === "done"), 40000);
log("JARVIS plans a goal across agents (research -> coding) and combines the results", !!comb && comb.result === "COMBINED RESULT" && (await api("/api/agentnet/tasks")).filter((t) => t.parent_id === comb.parent_id && t.kind === "task").length === 2);

// ================================================================== Operations Centre
await post("/api/agentnet/tasks", { instruction: "slow ops-centre probe job", role: "automation" });
await go("operations", ".op-tile");
await until(async () => (await txt(".op-tile.s-running b")) !== "0", 8000);
log("a running task appears under Running with a Stop control", /ops-centre probe/.test(await rows()) && await page.locator(".op-row .btn", { hasText: "Stop" }).count() > 0);
log("tile counts equal the API's counts (failed + cancelled are stable)", (await txt(".op-tile.s-failed b")) === String((await api("/api/ops")).counts.failed) && (await txt(".op-tile.s-cancelled b")) === String((await api("/api/ops")).counts.cancelled));
await page.getByRole("button", { name: "Logs" }).first().click(); await page.waitForTimeout(1200);
log("Logs shows the item's real log", /started by Automation Agent|model/.test(await txt(".modal")), (await txt(".modal")).slice(0, 80).replace(/\n/g, " ")); await page.keyboard.press("Escape"); await page.locator(".modal-bg").click({ position: { x: 3, y: 3 } }).catch(() => {}); await page.waitForTimeout(300);
await page.locator(".op-tile.s-completed").click(); await page.waitForTimeout(500);
log("Completed filter lists finished operations", (await page.locator(".op-row").count()) > 0);
await page.locator(".op-tile.s-failed").click(); await page.waitForTimeout(500);
log("Failed filter lists the failed operation with its error", /FAILME/.test(await rows()) && /scripted provider failure/.test(await rows()));
await page.getByRole("button", { name: "Execution history" }).click(); await page.waitForTimeout(1500);
log("Execution history lists audited tool calls", (await page.locator("table.table tr").count()) > 1 && /add_task/.test(await txt("table.table")));
await page.getByRole("button", { name: "Live operations" }).click(); await page.waitForTimeout(500);
log("live system activity panel shows recent tool activity", /add_task/.test(await txt("body")));

// ================================================================== Intelligence & Memory
await go("intel", ".tab");
await page.locator('input[placeholder="New project name"]').fill("Apollo UI"); await page.getByRole("button", { name: "Create" }).click(); await page.waitForTimeout(1500);
await page.locator('textarea[placeholder^="Project context"]').fill("stack: FastAPI and vanilla JS"); await page.getByRole("button", { name: "Save", exact: true }).click(); await page.waitForTimeout(800);
await page.locator('input[placeholder^="A decision"]').fill("Use SQLite for storage"); await page.locator('input[placeholder="Why (optional)"]').fill("simple"); await page.getByRole("button", { name: "Record" }).click(); await page.waitForTimeout(800);
await page.locator('input[placeholder="New to-do for this project"]').fill("Write the telemetry parser"); await page.getByRole("button", { name: "Add", exact: true }).click(); await page.waitForTimeout(800);
await page.locator('input[placeholder^="Remember something"]').fill("Telemetry arrives every 5 seconds"); await page.getByRole("button", { name: "Remember" }).click(); await page.waitForTimeout(800);
const pr = (await api("/api/intel/projects")).find((p) => p.name === "Apollo UI"); const full = await api(`/api/intel/projects/${pr.id}`);
log("project, context, decision, to-do and memory are stored (database)", full.context.includes("FastAPI") && full.decisions[0]?.decision === "Use SQLite for storage" && full.items[0]?.title === "Write the telemetry parser" && full.memories[0]?.content.includes("every 5 seconds"));
await page.getByRole("button", { name: "Context preview" }).click(); await page.locator('input[placeholder^="Describe new work"]').fill("continue the Apollo UI parser"); await page.getByRole("button", { name: "Preview", exact: true }).click(); await page.waitForTimeout(1200);
log("context preview shows what is retrieved before work starts (project, decision, open item, memory)", /Project 'Apollo UI'/.test(await txt(".out")) && /Use SQLite/.test(await txt(".out")) && /telemetry parser/.test(await txt(".out")) && /every 5 seconds/.test(await txt(".out")));
await page.getByRole("button", { name: "Search", exact: true }).first().click(); await page.locator('input[placeholder^="Search memories"]').fill("telemetry"); await page.keyboard.press("Enter"); await page.waitForTimeout(1500);
log("search finds the memory", /every 5 seconds/.test(await txt("body")));
await page.getByRole("button", { name: "Unfinished work" }).click(); await page.waitForTimeout(1500);
log("unfinished work lists the open project item and the failed agent task", /telemetry parser/.test(await txt("body")) && /FAILME/.test(await txt("body")));
await page.reload(); await page.waitForTimeout(3000); await page.getByRole("button", { name: "Projects" }).click(); await page.waitForTimeout(1200);
log("after a page reload the project is still there", /Apollo UI/.test(await txt("body")));

// ================================================================== Workflow Studio
await go("automation", ".tab"); await page.waitForTimeout(1500);
log("Automation Studio has Workflows (visual) and Simple rules tabs", /Workflows/i.test(await txt(".tabs")) && /Simple rules/i.test(await txt(".tabs")));
await page.getByRole("button", { name: "Example" }).click(); await page.waitForTimeout(600);
log("the canvas shows connected steps", (await page.locator(".wf-node").count()) === 4 && (await page.locator(".wf-edge").count()) === 3);
await page.locator(".wf-grid select.input").first().selectOption("interval"); await page.waitForTimeout(300);
log("the trigger editor offers schedule fields for the chosen trigger", (await page.locator('.wf-grid input[type=number][min="5"]').count()) === 1);
await page.locator('.wf-grid input[type=number][min="5"]').fill("15");
await page.getByRole("button", { name: "Save", exact: true }).first().click(); await page.waitForTimeout(1500);
const wfs = await api("/api/workflows");
log("the schedule is saved with the workflow", wfs[0]?.trigger?.type === "interval" && wfs[0].trigger.minutes === 15 && /every 15 min/.test(wfs[0].describe)); log("saving stores the workflow permanently", wfs.length === 1 && wfs[0].graph.nodes.length === 4, wfs[0]?.name);
await page.getByRole("button", { name: "Run", exact: true }).click();
const run = await until(async () => (await api("/api/workflows/runs")).find((r) => r.status === "ok"), 30000);
await page.waitForTimeout(1500);
log("running it executes the steps for real (trace per step)", !!run && run.trace.map((t) => t.node).join() === "a,c,y" || run?.trace.map((t) => t.node).join() === "a,c,n", run?.trace.map((t) => `${t.node}:${t.ok}`).join(" "));
log("the canvas highlights the executed steps", (await page.locator(".wf-node.ran-ok, .wf-node.ran-bad").count()) >= 3);
// add + drag + connect a node
await page.getByRole("button", { name: "+ delay" }).click(); await page.waitForTimeout(400);
const nodes0 = await page.locator(".wf-node").count(); log("the palette adds a step", nodes0 === 5);
const el = page.locator(".wf-node").nth(4), b = await el.boundingBox(); await page.mouse.move(b.x + 60, b.y + 30); await page.mouse.down(); await page.mouse.move(b.x + 60, b.y + 160, { steps: 6 }); await page.mouse.up(); await page.waitForTimeout(300);
const b2 = await page.locator(".wf-node").nth(4).boundingBox(); log("steps can be dragged", Math.abs(b2.y - b.y) > 60, `${(b2.y - b.y).toFixed(0)} px`);
await page.locator(".wf-node").nth(2).locator(".wf-port.out").click(); await page.locator(".wf-node").nth(4).click({ position: { x: 90, y: 30 } }); await page.waitForTimeout(400);
log("steps can be connected (a new line appears)", (await page.locator(".wf-edge").count()) === 4);
await page.getByRole("button", { name: "Save", exact: true }).first().click(); await page.waitForTimeout(1500);
const saved = (await api("/api/workflows"))[0]; log("the changed workflow is saved with the new step and connection", saved.graph.nodes.length === 5 && saved.graph.edges.length === 4);
await page.reload(); await page.waitForTimeout(3500); await page.locator(".wf-li", { hasText: "Internet check" }).click(); await page.waitForTimeout(700);
log("after a reload the workflow loads again from the database", (await page.locator(".wf-node").count()) === 5);
await page.locator(".wf-node").nth(4).click({ position: { x: 90, y: 30 } }); await page.locator(".wf-node").nth(4).locator(".wf-port.in").click({ force: true }).catch(() => {});
// invalid graph is refused with the real message
await page.getByRole("button", { name: "+ notify" }).click(); await page.waitForTimeout(300); await page.getByRole("button", { name: "Save", exact: true }).first().click(); await page.waitForTimeout(1200);
log("a graph with two start steps is refused with the real reason", /exactly one starting step/i.test(await txt("#toasts")));
// pause / stop a run via the UI
await api("/api/workflows", { method: "POST", body: JSON.stringify({ name: "Slow flow", graph: { nodes: [{ id: "d", type: "delay", params: { seconds: 2 } }, { id: "n", type: "notify", params: { message: "end" } }, { id: "m", type: "notify", params: { message: "very end" } }], edges: [{ from: "d", to: "n", label: "" }, { from: "n", to: "m", label: "" }] } }) });
await page.reload(); await page.waitForTimeout(3500); await page.locator(".wf-li", { hasText: "Slow flow" }).click(); await page.waitForTimeout(500); await page.getByRole("button", { name: "Run", exact: true }).click(); await page.waitForTimeout(800);
await page.getByRole("button", { name: "Pause", exact: true }).click();
const paused = await until(async () => (await api("/api/workflows/runs")).find((r) => r.status === "paused"), 15000);
log("Pause stops the run at the next step boundary", !!paused);
await page.waitForTimeout(1500); await page.getByRole("button", { name: "Resume" }).click();
log("Resume lets it finish", !!(await until(async () => (await api("/api/workflows/runs")).find((r) => r.workflow_id === paused?.workflow_id && r.status === "ok"), 20000)));

// ================================================================== Remote Command Centre
await go("remote", ".rc-apps"); await page.waitForTimeout(2000);
log("laptop shows ONLINE with hostname and uptime", /ONLINE/i.test(await txt("body")) && /up \d/i.test(await txt("body")));
const ov = await api("/api/remote/overview");
log("Tailscale state is the real one (not installed here is reported as such)", ov.tailnet.installed ? /Tailscale (running|stopped|NeedsLogin)/i.test(await txt("body")) : /Tailscale not installed/i.test(await txt("body")));
log("live CPU / memory / storage / network readings are shown", /CPU/i.test(await txt("body")) && /\d+%/.test(await txt(".grid.g4")) && /↓/.test(await txt(".grid.g4")));
log("application status grid lists the apps with their real state", (await page.locator(".rc-app").count()) > 10);
await page.locator("select.input").selectOption("shell"); await page.locator('input[placeholder^="e.g."]').fill("echo ui_remote_$((6*7))"); await page.getByRole("button", { name: "Send", exact: true }).click();
const waiting = await until(async () => (await api("/api/remote/commands")).find((c) => /ui_remote/.test(c.command) && (c.finished_at || c.status.startsWith("waiting"))), 30000);
if (waiting && !waiting.finished_at) { await page.waitForTimeout(3500); log("a shell command waits for approval and the page says so", /needs approval on the desktop/i.test(await txt("body")) && !!waiting.approval_id);
  await api(`/api/approvals/${waiting.approval_id}`, { method: "POST", body: JSON.stringify({ approve: true }) }); }
const cmd = await until(async () => (await api("/api/remote/commands")).find((c) => /ui_remote/.test(c.command) && c.finished_at), 30000);
await page.waitForTimeout(3500);
log("a remote shell command really runs and its real result is stored", !!cmd && cmd.status === "done" && JSON.stringify(cmd.result).includes("ui_remote_42"), JSON.stringify(cmd || waiting).slice(0, 160));
await page.locator(".op-row", { hasText: "ui_remote" }).getByRole("button", { name: "Result" }).click().catch(() => {}); await page.waitForTimeout(800);
log("the result is shown in the history", /ui_remote_42/.test(await txt("body")));
await page.locator("select.input").selectOption("task"); await page.locator('input[placeholder^="e.g."]').fill("what is on my list?"); await page.getByRole("button", { name: "Send", exact: true }).click();
log("a remote 'ask JARVIS' goes through the agent network", !!(await until(async () => (await api("/api/remote/commands")).find((c) => c.kind === "task" && c.status === "done"), 40000)));

// ================================================================== City integration + navigation
await go("city", ".jc-stage"); await page.waitForTimeout(3000);
const apps = (await api("/api/ui/apps")).filter((a) => a.building);
log("the new destinations are buildings in JARVIS City (one navigation config)", ["operations", "agentnet", "intel", "remote"].every((id) => apps.some((a) => a.id === id)) && (await page.locator('.jc-card[data-building="operations"]').count()) === 1);
const st = (await api("/api/city/status?fresh=true")).apps;
log("their building statuses come from real state", ["operations", "agentnet", "intel", "remote", "automation"].every((k) => st[k] && st[k].status), JSON.stringify(["operations", "agentnet", "intel", "remote"].map((k) => st[k].status)));
for (const id of ["operations", "agentnet", "intel", "remote"]) { await page.locator(`.jc-details summary`).click().catch(() => {}); await page.locator(`.jc-card[data-building="${id}"]`).evaluate((e) => e.click()); await page.waitForTimeout(1500);
  log(`${id}: opens its own workspace with RETURN TO JARVIS CITY and no sidebar`, /RETURN TO JARVIS CITY/.test(await txt("#backbar")) && (await page.locator("nav:not(.mnav), .nav, #navToggle").count()) === 0);
  await page.locator("#backToDashboard").click(); await page.waitForSelector(".jc-stage"); await page.waitForTimeout(800); }
log("no page errors", errs.length === 0, [...new Set(errs)].slice(0, 3).join(" | "));
await browser.close(); console.log(R.join("\n")); process.exit(R.some((l) => l.startsWith("FAIL")) ? 1 : 0);
