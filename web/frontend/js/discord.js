// Discord Bot Creator – real generated projects (discord.py / discord.js) with editor, dependencies, checks, run/stop,
// logs and export. The bot token is stored encrypted by the backend and never appears in source files or logs.
import { api, authToken, del, get, isDesktop, post, put } from "./api.js";
import { card, empty, form, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));

async function call(fn, ok) {
  try { const r = await fn(); if (ok) toast({ title: ok }); return r; }
  catch (e) { toast({ title: "Discord Bot Creator", body: e.message, level: "error" }, 14000); return null; }
}

export async function discord(root) {
  let bots = [], cur = sessionStorage.getItem("jarvis_bot") || null, tab = "editor", file = null, dirty = false;
  const left = h("div"), right = h("div", { class: "col" });
  const logsPre = h("pre", { class: "out", style: { maxHeight: "50vh", overflow: "auto" } });

  async function loadBots() {
    bots = await get("/api/discord/bots");
    if (!bots.find((b) => b.slug === cur)) cur = bots[0]?.slug || null;
    drawLeft(); await drawBot();
  }

  function drawLeft() {
    set(left, card("Bot projects", h("div", { class: "col" },
      isDesktop ? btn("+ New bot…", createBot, "primary") : h("div", { class: "muted" }, "Create and run bots from the desktop app."),
      bots.length ? bots.map((b) => h("div", { class: "row", style: { gap: "8px", padding: "6px 8px", borderRadius: "8px", cursor: "pointer", background: b.slug === cur ? "rgba(56,214,255,.14)" : "" }, onclick: () => { cur = b.slug; sessionStorage.setItem("jarvis_bot", cur); file = null; drawLeft(); drawBot(); } },
        h("b", {}, b.name), pill(b.language === "python" ? "py" : "js"), b.running ? pill("running", "ok") : null)) : empty("No bots yet."))));
  }

  async function createBot() {
    const feats = await get("/api/discord/features");
    const prefs = await get("/api/settings").then((s) => s.preferences).catch(() => ({}));
    const name = h("input", { class: "input", placeholder: "My Bot" }), desc = h("input", { class: "input", placeholder: "What does this bot do?" });
    const lang = h("select", { class: "input" }, ["python", "javascript"].map((l) => h("option", { value: l, selected: l === (prefs.discord_default_language || "python") }, l === "python" ? "Python (discord.py)" : "JavaScript (discord.js)")));
    const prefix = h("input", { class: "input", value: prefs.discord_default_prefix || "!", style: { maxWidth: "80px" } });
    const boxes = Object.entries(feats).map(([k, d]) => { const cb = h("input", { type: "checkbox", checked: ["moderation", "admin", "welcome"].includes(k) }); return { k, cb, el: h("label", { class: "row", style: { gap: "8px" } }, cb, h("span", {}, h("b", {}, k.replace("_", " ")), h("span", { class: "muted" }, ` – ${d}`))) }; });
    const ok = await modal("New Discord bot", h("div", { class: "col" }, h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "Description", desc), h("label", { class: "field" }, "Language", lang),
      h("label", { class: "field" }, "Prefix (for prefix commands)", prefix), h("b", {}, "Features"), ...boxes.map((b) => b.el),
      h("div", { class: "muted" }, "Slash commands and prefix commands are both generated (Python: every command is hybrid; JavaScript: slash commands, plus prefix for core and custom commands).")), [{ label: "Generate bot" }]);
    if (!ok || !name.value.trim()) return;
    const r = await call(() => post("/api/discord/bots", { name: name.value.trim(), language: lang.value, features: boxes.filter((b) => b.cb.checked).map((b) => b.k), description: desc.value, prefix: prefix.value }), "Bot generated");
    if (r) { cur = r.slug; sessionStorage.setItem("jarvis_bot", cur); loadBots(); }
  }

  async function drawBot() {
    if (!cur) return set(right, card(null, empty("Create a bot to begin.")));
    const b = bots.find((x) => x.slug === cur);
    const head = card(null, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("h3", { style: { margin: 0 } }, b.name), pill(b.language), b.running ? pill("running", "ok") : pill("stopped"), pill(b.token_set ? "token saved" : "no token", b.token_set ? "ok" : "warn"), pill(b.deps_installed ? "dependencies installed" : "dependencies missing", b.deps_installed ? "ok" : "warn")),
      h("div", { class: "muted" }, `Features: ${b.features.join(", ")}`),
      isDesktop ? h("div", { class: "row wrap" },
        btn("Set token…", async () => { const f = await form("Bot token", [{ name: "t", label: "Bot token (Developer Portal → Bot → Reset Token)", type: "password" }], "Save securely"); if (f) { await call(() => put(`/api/discord/bots/${cur}/token`, { token: f.t }), "Token stored encrypted"); loadBots(); } }, "sm"),
        b.token_set ? btn("Remove token", async () => { await call(() => del(`/api/discord/bots/${cur}/token`), "Token removed"); loadBots(); }, "sm") : null,
        btn("Install dependencies", async () => { if (await call(() => post(`/api/discord/bots/${cur}/deps`))) { tab = "deps"; drawBot(); } }, "sm"),
        btn("Check code", async () => { tab = "test"; await drawBot(); }, "sm"),
        b.running ? btn("■ Stop", async () => { await call(() => post(`/api/discord/bots/${cur}/stop`), "Stopped"); loadBots(); }, "danger sm") : btn("▶ Start", async () => { if (await call(() => post(`/api/discord/bots/${cur}/start`), "Bot started")) { tab = "logs"; } loadBots(); }, "ok sm"),
        btn("Export .zip", exportZip, "sm"),
        btn("Delete", async () => { if (await modal("Delete bot?", h("div", {}, `Delete project "${b.name}" and its stored token?`), [{ label: "Delete", class: "danger" }])) { await call(() => del(`/api/discord/bots/${cur}`), "Deleted"); cur = null; loadBots(); } }, "sm danger"))
        : h("div", { class: "muted" }, "Start/stop, token and edits are desktop-only.")));
    const tabs = h("div", { class: "tabs" }, [["editor", "Editor"], ["deps", "Dependencies"], ["test", "Test"], ["logs", "Logs"]].map(([k, l]) => h("button", { class: `tab ${tab === k ? "active" : ""}`, onclick: () => { tab = k; drawBot(); } }, l)));
    const body = h("div");
    set(right, head, tabs, body);
    if (tab === "editor") await editor(body);
    else if (tab === "deps") await deps(body);
    else if (tab === "test") await test(body);
    else await logs(body);
  }

  async function editor(box) {
    const tree = await get(`/api/discord/bots/${cur}/tree`);
    const area = h("textarea", { class: "input code-area", spellcheck: "false", oninput: () => { dirty = true; saveBtn.disabled = false; } });
    const saveBtn = btn("Save", async () => { if (await call(() => put(`/api/discord/bots/${cur}/file`, { path: file, content: area.value }), "Saved")) { dirty = false; saveBtn.disabled = true; } }, "primary sm");
    saveBtn.disabled = true;
    const title = h("b", { class: "mono" }, "Select a file");
    const ft = h("div", { class: "filetree" });
    const open = async (p) => {
      if (dirty && !(await modal("Discard unsaved changes?", h("div", {}, "The open file has unsaved edits."), [{ label: "Discard", class: "danger" }]))) return;
      try { const r = await get(`/api/discord/bots/${cur}/file?path=${encodeURIComponent(p)}`); area.value = r.content; file = p; dirty = false; title.textContent = p; saveBtn.disabled = true; drawTree(); area.readOnly = !isDesktop; }
      catch (e) { toast({ title: "Cannot open", body: e.message, level: "error" }); }
    };
    const drawTree = () => set(ft, tree.filter((t) => !t.dir).map((t) => h("a", { class: `f ${t.path === file ? "sel" : ""}`, onclick: () => open(t.path), title: `${t.size} bytes` }, t.path)));
    drawTree();
    set(box, h("div", { class: "pg-split" }, card("Files", ft), card(null, h("div", { class: "col" }, h("div", { class: "row wrap" }, title, h("span", { style: { marginLeft: "auto" } }), isDesktop ? saveBtn : null), area))));
    if (!file) open(tree.find((t) => t.path === "main.py" || t.path === "index.js")?.path || tree.find((t) => !t.dir)?.path);
  }

  async function deps(box) {
    const pre = h("pre", { class: "out", style: { maxHeight: "50vh", overflow: "auto" } }), st = h("div");
    set(box, card("Dependencies", h("div", { class: "col" }, st, pre)));
    const t = poller(async () => {
      if (!document.body.contains(pre)) return t.stop();
      const d = await get(`/api/discord/bots/${cur}/deps`).catch(() => null); if (!d) return;
      set(st, pill(d.state, d.state === "done" ? "ok" : d.state === "failed" ? "err" : "info"), " ", pill(d.installed ? "installed and importable" : "not installed", d.installed ? "ok" : "warn"));
      pre.textContent = d.log || "No install has been run yet. Press “Install dependencies”."; pre.scrollTop = pre.scrollHeight;
      if (d.state === "done" || d.state === "failed") { t.stop(); loadBotsQuiet(); }
    }, 1500); t.start(); pollers.push(t);
  }

  async function test(box) {
    set(box, card("Test – syntax check with the real interpreter", h("div", { class: "col" }, empty("Checking…"))));
    const r = await call(() => post(`/api/discord/bots/${cur}/check`)); if (!r) return;
    set(box, card("Test – syntax check with the real interpreter", h("div", { class: "col" }, h("div", { class: `banner ${r.ok ? "ok" : "err"}` }, r.ok ? `All ${r.files.length} files compile.` : "Errors found – the bot will not start until they are fixed."),
      r.files.filter((f) => !f.ok).map((f) => h("div", {}, h("b", { class: "mono" }, f.file), h("pre", { class: "out" }, f.error))), h("div", { class: "muted" }, "Starting a bot also runs this check first. Connecting to Discord needs your token and happens only when you press Start."))));
  }

  async function logs(box) {
    set(box, card("Bot logs (token redacted)", logsPre));
    const t = poller(async () => {
      if (!document.body.contains(logsPre)) return t.stop();
      const r = await get(`/api/discord/bots/${cur}/logs?lines=300`).catch(() => null); if (!r) return;
      const atEnd = logsPre.scrollTop + logsPre.clientHeight >= logsPre.scrollHeight - 30;
      logsPre.textContent = r.text || (r.running ? "(no output yet)" : "(bot has not been started)"); if (atEnd) logsPre.scrollTop = logsPre.scrollHeight;
    }, 2000); t.start(); pollers.push(t);
  }

  async function exportZip() {
    const res = await api(`/api/discord/bots/${cur}/export`, { raw: true });
    if (!res.ok) return toast({ title: "Export failed", body: res.statusText, level: "error" });
    const url = URL.createObjectURL(await res.blob()); const a = h("a", { href: url, download: `${cur}.zip` }); document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  }

  const pollers = [];
  const loadBotsQuiet = async () => { bots = await get("/api/discord/bots"); drawLeft(); };
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Discord Bot Creator"), h("div", { class: "sub" }, "Generates working discord.py / discord.js projects. The token is stored encrypted and passed to the bot only as an environment variable."))),
    h("div", { class: "pg-split" }, left, right));
  await loadBots();
  return lifecycle(() => pollers.forEach((p) => p.stop()), { onHide: () => pollers.forEach((p) => p.stop()), onShow: () => drawBot() });
}
