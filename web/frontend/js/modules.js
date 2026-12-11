// Modules – integrated open-source capabilities: status, enable/disable, configuration, install/update, health.
import { bus, del, get, isDesktop, post, put } from "./api.js";
import { ago, card, empty, form, h, modal, pill, toast } from "./ui.js";
import { discoveryPanel } from "./discovery.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const STATUS = { operational: "ok", disabled: "", stopped: "warning", not_configured: "warning", not_installed: "warning", unavailable: "error", error: "error" };
const yn = (v, label) => pill(`${label}: ${v === null || v === undefined ? "n/a" : v ? "yes" : "no"}`, v === null || v === undefined ? "" : v ? "ok" : "warning");

async function call(fn, okMsg) {
  try {
    const r = await fn();
    if (r && r.pending_approval) toast({ title: "Approval requested", body: `Request #${r.approval_id}: approve it in Approvals (desktop).`, level: "warning" }, 9000);
    else if (r && r.job_id) toast({ title: "Started", body: "Running in the background – progress is shown on the module card." });
    else if (r && r.ok === false) toast({ title: "Failed", body: r.error || r.detail || "See details", level: "error" }, 9000);
    else if (okMsg) toast({ title: okMsg });
    return r;
  } catch (e) { toast({ title: "Error", body: e.message, level: "error" }, 9000); return null; }
}

export async function modules(root) {
  const list = h("div", { class: "col" });
  const prefsBox = h("div");
  const jobs = {};
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Modules"),
    h("div", { class: "sub" }, "Integrated capabilities – a module counts as operational only when its live health check succeeds")),
    h("div", { class: "actions" }, btn("Check all", () => load(true), "primary"))), prefsBox, list, h("div", { style: { marginTop: "16px" } }, discoveryPanel()));

  let data = [];
  async function load(refresh = false) {
    if (!data.length) set(list, card(null, empty(refresh ? "Checking every module…" : "Loading…")));
    const r = await get(`/api/modules${refresh ? "?refresh=1" : ""}`);
    data = r.modules;
    r.jobs.forEach((j) => { jobs[j.id] = { ...(jobs[j.id] || {}), ...j }; });
    await renderPrefs();
    set(list, data.map(moduleCard));
  }

  async function renderPrefs() {
    const s = (await get("/api/settings")).preferences;
    const ollamaOk = data.find((m) => m.id === "ollama")?.health.operational;
    const whisperOk = data.find((m) => m.id === "whisper")?.health.operational;
    const sel = (key, opts, value, disabledOpt) => h("select", { class: "input", style: { maxWidth: "280px" }, onchange: async (e) => {
      if (await call(() => put("/api/settings", { preferences: { [key]: e.target.value } }), "Saved")) renderPrefs(); else e.target.value = value; } },
      opts.map(([v, l]) => h("option", { value: v, selected: v === value, disabled: v === disabledOpt }, l)));
    set(prefsBox, card("Providers", h("div", { class: "grid g2" },
      h("div", { class: "col" }, h("b", {}, "AI model for conversations"),
        h("div", {}, `Ollama is ${ollamaOk ? "running and can be chosen" : "not operational"} as a conversation model.`),
        h("a", { href: "#/settings", class: "btn sm" }, "Choose in Settings → AI model"),
        h("div", { class: "muted" }, "Self-development and speech recognition always use OpenAI.")),
      h("div", { class: "col" }, h("b", {}, "Speech recognition"),
        sel("stt_provider", [["auto", "Fish Audio → OpenAI (default)"], ["whisper", `Whisper – local first${whisperOk ? "" : " (not operational)"}`]], s.stt_provider || "auto", whisperOk ? null : "whisper"),
        h("div", { class: "muted" }, "Whisper falls back to the default chain if it fails.")))));
  }

  function moduleCard(m) {
    const hl = m.health;
    const job = Object.values(jobs).filter((j) => j.module === m.id).sort((a, b) => (b.started || 0) - (a.started || 0))[0];
    const logBox = h("pre", { class: "out", style: { maxHeight: "180px", overflow: "auto", display: job && job.log && job.log.length ? "" : "none" } }, (job?.log || []).slice(-30).join("\n"));
    const toggle = h("label", { class: "row", style: { gap: "6px", cursor: "pointer" } },
      h("input", { type: "checkbox", checked: hl.enabled, onchange: async (e) => {
        const r = await call(() => post(`/api/modules/${m.id}/enable`, { enabled: e.target.checked }), e.target.checked ? `${m.name} enabled` : `${m.name} disabled`);
        if (!r) e.target.checked = !e.target.checked; else load(); } }), h("span", {}, "Enabled"));
    const actions = h("div", { class: "row wrap" },
      btn("Health check", async () => { await call(() => post(`/api/modules/${m.id}/check`)); load(); }, "sm"),
      m.install.supported && !hl.installed ? btn("Install…", () => install(m), "primary sm") : null,
      m.install.supported && hl.installed ? btn("Update", async () => { await call(() => post(`/api/modules/${m.id}/update`)); load(); }, "sm") : null,
      m.service_unit && hl.installed && hl.running !== null ? [
        hl.running ? btn("Restart", () => svc(m, "restart"), "sm") : btn("Start", () => svc(m, "start"), "ok sm"),
        hl.running ? btn("Stop", () => svc(m, "stop"), "sm") : null] : null,
      m.launch_tool && hl.operational ? btn("▶ Open", async () => {
        const r = await call(() => post(`/api/modules/${m.id}/launch`));
        if (r?.ok && r.result?.already_open) toast({ title: m.name, body: "Already open on the desktop." });
        else if (r?.ok) toast({ title: m.name, body: r.result?.window_shown ? `Open on the desktop: ${r.result.window}` : (r.result?.note || "Started.") });
        else if (r && !r.pending_approval) toast({ title: m.name, body: r.error || "Could not open", level: "error" });
        load(); }, "primary sm") : null,
      hl.operational ? btn("Run self-test", async () => { await call(() => post(`/api/modules/${m.id}/selftest`)); }, "sm") : null,
      isDesktop && ["home-assistant", "n8n", "anythingllm"].includes(m.id) && hl.installed ? btn("Reveal owner password", () => reveal(m), "sm") : null,
      btn("Configure", () => configure(m), "sm"));
    return card(null, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("h3", { style: { margin: 0 } }, m.name), pill(hl.status.replace("_", " "), STATUS[hl.status] || ""),
        hl.version ? pill(`v${hl.version}`) : null, h("span", { class: "muted" }, m.kind), h("span", { style: { marginLeft: "auto" } }, toggle)),
      h("div", {}, m.description, " ", h("a", { href: m.homepage, target: "_blank", rel: "noopener" }, "↗")),
      h("div", { class: "row wrap" }, yn(hl.installed, "installed"), yn(hl.configured, "configured"), yn(hl.running, "running"), yn(hl.connected, "connected"),
        h("span", { class: "muted" }, `checked ${ago(hl.checked_at)} · ${hl.ms} ms`)),
      h("div", { class: "muted" }, hl.connected ? hl.connected_detail : (hl.connected_detail || "")),
      hl.error ? h("div", { class: "error-text", style: { color: "var(--err, #e55)" } }, "Error: ", hl.error) : null,
      !hl.installed ? h("div", { class: "muted" }, hl.installed_detail, " – ", m.requirements) : null,
      !hl.configured && hl.installed ? h("div", { class: "muted" }, hl.configured_detail) : null,
      m.instructions ? h("details", {}, h("summary", { class: "muted" }, "How to set up"), h("div", {}, m.instructions)) : null,
      m.tools.length ? h("details", {}, h("summary", { class: "muted" }, `${m.tools.length} JARVIS tools`), h("div", { class: "row wrap" }, m.tools.map((t) => pill(t)))) : null,
      job ? h("div", { class: "row" }, pill(`${job.action}: ${job.status}`, job.status === "done" ? "ok" : job.status === "error" ? "error" : "info"), job.error ? h("span", { class: "muted" }, job.error) : null) : null,
      logBox, actions,
      m.id === "ollama" && hl.operational ? ollamaPanel() : null,
      m.id === "mem0" && hl.operational ? mem0Panel() : null));
  }

  async function install(m) {
    const p = m.install;
    const ok = await modal(`Install ${m.name}?`, h("div", { class: "col" },
      h("ol", {}, p.steps.map((s) => h("li", {}, s))),
      h("div", { class: "muted" }, `Download ≈ ${p.download_mb || "?"} MB. ${p.needs_sudo ? "Needs administrator rights." : "No sudo needed."} ${p.notes || ""}`),
      h("div", { class: "muted" }, "Installing software needs approval from the desktop (Approvals).")), [{ label: "Request install", value: true, cls: "primary" }]);
    if (ok) { await call(() => post(`/api/modules/${m.id}/install`)); load(); }
  }
  async function svc(m, action) { await call(() => post(`/api/modules/${m.id}/service`, { action }), `${m.name}: ${action}`); setTimeout(() => load(true), 1500); }
  async function reveal(m) {
    const r = await call(() => get(`/api/modules/${m.id}/owner-password`));
    if (r) modal(`${m.name} owner password`, h("div", { class: "col" }, h("code", { class: "mono" }, r.password), h("div", { class: "muted" }, "Generated by JARVIS and stored encrypted. Revealing is audited.")));
  }
  async function configure(m) {
    const fields = m.config.map((c) => ({ name: c.key, label: c.label + (c.desktop_only || c.secret ? (isDesktop ? "" : " (desktop only)") : ""),
      type: c.kind === "select" ? "select" : c.kind === "list" ? "textarea" : c.kind === "bool" ? "select" : c.secret ? "password" : c.kind === "number" ? "number" : "text",
      options: c.kind === "bool" ? ["true", "false"] : c.options, placeholder: c.secret && c.set ? "•••  (stored – leave blank to keep)" : c.help,
      value: c.secret ? "" : c.kind === "list" ? (c.value || []).join("\n") : String(c.value ?? "") }));
    const f = await form(`Configure ${m.name}`, fields);
    if (!f) return;
    const values = {};
    m.config.forEach((c) => {
      const v = f[c.key];
      if (c.secret) { if (v) values[c.key] = v; return; }
      if ((c.desktop_only) && !isDesktop) return;
      const cur = c.kind === "list" ? (c.value || []).join("\n") : String(c.value ?? "");
      if (v !== cur) values[c.key] = v;
    });
    if (Object.keys(values).length && await call(() => put(`/api/modules/${m.id}/config`, { values }), "Saved")) load();
  }

  function ollamaPanel() {
    const box = h("div", { class: "col" }, empty("Loading models…"));
    get("/api/modules/ollama/models").then((ms) => set(box, h("b", {}, "Local models"),
      ms.length ? h("table", { class: "table" }, h("tr", {}, h("th", {}, "Model"), h("th", {}, "Size"), h("th", { class: "hide-sm" }, "Params")),
        ms.map((x) => h("tr", {}, h("td", {}, x.name), h("td", {}, `${x.size_mb} MB`), h("td", { class: "hide-sm" }, x.params || "")))) : empty("No models pulled."),
      h("div", {}, btn("Pull model…", async () => { const f = await form("Pull Ollama model", [{ name: "model", label: "Model", placeholder: "e.g. llama3.2:1b, qwen2.5:1.5b" }], "Pull");
        if (f && f.model) await call(() => post("/api/modules/ollama/pull", { model: f.model })); }, "sm")))).catch((e) => set(box, empty(e.message)));
    return h("div", { style: { borderTop: "1px solid var(--line, #333)", paddingTop: "10px" } }, box);
  }

  function mem0Panel() {
    const box = h("div", { class: "col" });
    const q = h("input", { class: "input", placeholder: "Search memories…", style: { maxWidth: "320px" }, onkeydown: (e) => e.key === "Enter" && show() });
    async function show() {
      set(box, empty("Loading memories…"));
      try {
        const ms = await get(`/api/modules/mem0/memories${q.value ? `?q=${encodeURIComponent(q.value)}` : ""}`);
        set(box, ms.length ? h("table", { class: "table" }, h("tr", {}, h("th", {}, "Memory"), h("th", { class: "hide-sm" }, "Updated"), h("th", {}, "")),
          ms.map((x) => h("tr", {}, h("td", {}, x.memory, x.score != null ? h("span", { class: "muted" }, `  (${x.score})`) : null),
            h("td", { class: "hide-sm" }, (x.updated_at || x.created_at || "").slice(0, 16).replace("T", " ")),
            h("td", {}, h("div", { class: "row" },
              btn("Edit", async () => { const f = await form("Edit memory", [{ name: "text", label: "Memory", type: "textarea", value: x.memory }]);
                if (f && f.text && await call(() => put(`/api/modules/mem0/memories/${x.id}`, { text: f.text }), "Updated")) show(); }, "sm"),
              btn("History", async () => { const hs = await get(`/api/modules/mem0/memories/${x.id}/history`);
                modal("Memory history", h("pre", { class: "out" }, hs.map((e) => `${e.at || ""}  ${e.event}: ${e.old || ""} → ${e.new || ""}`).join("\n") || "No history")); }, "sm"),
              btn("Forget", async () => { if (await call(() => del(`/api/modules/mem0/memories/${x.id}`), "Forgotten")) show(); }, "danger sm")))))) : empty("No long-term memories yet."));
      } catch (e) { set(box, empty(e.message)); }
    }
    show();
    return h("div", { class: "col", style: { borderTop: "1px solid var(--line, #333)", paddingTop: "10px" } },
      h("div", { class: "row" }, h("b", {}, "Long-term memories"), q, btn("Search", show, "sm"), btn("Add…", async () => {
        const f = await form("Remember", [{ name: "text", label: "Fact", type: "textarea" }]);
        if (f && f.text) { await call(() => post("/api/modules/mem0/memories", { text: f.text }), "Stored"); show(); } }, "sm")), box);
  }

  let timer = null;
  const offs = [
    bus.on("module.job", (j) => {
      const cur = jobs[j.id] || { id: j.id, module: j.module, action: j.action, status: "running", log: [], started: Date.now() / 1000 };
      if (j.line) cur.log = [...(cur.log || []), j.line].slice(-200);
      if (j.status) { cur.status = j.status; cur.error = j.error; }
      jobs[j.id] = cur;
      clearTimeout(timer);
      timer = setTimeout(() => set(list, data.map(moduleCard)), 300);
      if (j.status) { toast({ title: `${j.module} ${j.action}: ${j.status}`, body: j.error || "", level: j.status === "done" ? "info" : "error" }, 8000); load(); }
    }),
    bus.on("module.status", () => load()),
  ];
  await load();
  return () => { clearTimeout(timer); offs.forEach((off) => typeof off === "function" && off()); };
}
