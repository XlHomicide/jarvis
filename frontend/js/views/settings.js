// Settings centre — generated from the backend's settings schema so every option is real and persisted.
import { get, post, patch, del } from "../api.js";
import { h, clear, tag, loading } from "../util.js";
import { toast } from "../ui/overlays.js";
import { applyAppearance } from "../app.js";
import { viewHead, btn } from "./common.js";

const SECTIONS = [
  ["ai", "AI"], ["voice", "Voice"], ["desktop", "Desktop"], ["agents", "Agents"], ["security", "Security"], ["remote", "Remote"],
  ["monitor", "Monitoring"], ["memory", "Memory"], ["system", "System"], ["backup", "Backups"], ["updates", "Updates"], ["appearance", "Appearance"], ["server", "Server"],
];
const HELP = {
  "ai.model": "Model used by the agents. Use “Fetch models” to list what your key can access.",
  "ai.fast_model": "Optional cheaper model for summaries, planning and memory extraction.",
  "ai.api_mode": "Responses API (recommended for OpenAI) or Chat Completions (for OpenAI-compatible local servers).",
  "ai.base_url": "Only for OpenAI-compatible providers (e.g. a local server). Leave empty for OpenAI.",
  "ai.fast_path": "Instantly handle unambiguous commands like “open terminal” without an AI round-trip.",
  "security.medium_risk_policy": "Medium = editing code, installing packages, restarting services, moving files.",
  "security.high_risk_policy": "High-risk actions can never be auto-approved.",
  "remote.bind_host": "Your Tailscale / LAN IP for the TLS listener. Never 0.0.0.0. Prefer `tailscale serve` (see docs).",
  "voice.input_device": "Leave empty for the system default. Use the device list below.",
  "system.project_scan_roots": "Folders scanned when discovering projects and bots (one per line).",
  "appearance.accent": "Hex colour (theme default if unchanged).",
};

function label(k) { return k.replace(/_/g, " ").replace(/\bai\b/i, "AI").replace(/\btts\b/i, "TTS").replace(/\bstt\b/i, "STT").replace(/\bvad\b/i, "VAD").replace(/\burl\b/i, "URL").replace(/\btls\b/i, "TLS"); }

function resolveRef(schema, prop) {
  if (prop.$ref) return schema.$defs[prop.$ref.split("/").pop()];
  if (prop.anyOf) { const nn = prop.anyOf.find((x) => x.type !== "null"); return { ...prop, ...nn, nullable: true }; }
  return prop;
}

export function render(container) {
  const tabs = h("div", { class: "tabs" });
  const body = h("div", {}, loading());
  container.append(viewHead("Settings", "All settings persist across restarts"), tabs, body);
  let data, schema;
  let active = location.hash.split("/")[1] || "ai";

  async function load() {
    try {
      const r = await get("/api/settings");
      data = r.settings; schema = r.schema;
      renderTabs(); show(active);
    } catch (e) { clear(body, h("div", { class: "callout err" }, e.status === 403 ? "Only the laptop owner can change settings." : e.message)); }
  }
  function renderTabs() {
    clear(tabs, SECTIONS.map(([k, t]) => h("button", { class: `tab ${k === active ? "active" : ""}`, onclick: () => { active = k; history.replaceState(null, "", `#settings/${k}`); renderTabs(); show(k); } }, t)));
  }

  function field(sectionKey, key, propRaw, value, inputs) {
    const prop = resolveRef(schema, propRaw);
    const id = `${sectionKey}.${key}`;
    let input, getVal;
    if (prop.type === "boolean") {
      input = h("input", { type: "checkbox", checked: !!value });
      getVal = () => input.checked;
      inputs[key] = getVal;
      return h("label", { class: "inline-check", title: HELP[id] || "" }, input, label(key));
    }
    if (prop.enum) {
      input = h("select", {}, prop.enum.map((v) => h("option", { value: v, selected: v === value }, v === "" ? "(default)" : v)));
      getVal = () => input.value;
    } else if (prop.type === "number" || prop.type === "integer") {
      input = h("input", { type: "number", value: value ?? "", min: prop.minimum ?? prop.exclusiveMinimum, max: prop.maximum, step: prop.type === "integer" ? "1" : "any", placeholder: prop.nullable ? "default" : "" });
      if (prop.minimum !== undefined && prop.maximum !== undefined && prop.maximum <= 2) {
        const out = h("span", { class: "mono dim" }, String(value ?? ""));
        input.type = "range"; input.step = "0.05"; input.addEventListener("input", () => (out.textContent = input.value));
        getVal = () => (input.value === "" ? null : Number(input.value));
        inputs[key] = getVal;
        return h("label", { class: "field" }, h("span", {}, label(key), " ", out), input, HELP[id] ? h("span", { class: "field-help" }, HELP[id]) : null);
      }
      getVal = () => (input.value === "" ? (prop.nullable ? null : prop.default) : Number(input.value));
    } else if (prop.type === "array") {
      input = h("textarea", { rows: "3" }, (value || []).join("\n"));
      getVal = () => input.value.split("\n").map((s) => s.trim()).filter(Boolean);
    } else if (prop.type === "object") {
      input = h("textarea", { rows: "4" }, JSON.stringify(value || {}, null, 2));
      getVal = () => JSON.parse(input.value || "{}");
    } else {
      input = h("input", { type: "text", value: value ?? "" });
      getVal = () => input.value;
    }
    inputs[key] = getVal;
    input.name = key;
    return h("label", { class: "field" }, h("span", {}, label(key)), input, HELP[id] ? h("span", { class: "field-help" }, HELP[id]) : null);
  }

  function sectionForm(key, skip = []) {
    const def = resolveRef(schema, schema.properties[key]);
    const inputs = {};
    const values = data[key] || {};
    const fields = Object.entries(def.properties || {}).filter(([k]) => !skip.includes(k)).map(([k, p]) => field(key, k, p, values[k], inputs));
    const bools = fields.filter((f) => f.classList.contains("inline-check"));
    const others = fields.filter((f) => !f.classList.contains("inline-check"));
    const save = btn("Save", async () => {
      const patchBody = {};
      try { for (const [k, g] of Object.entries(inputs)) patchBody[k] = g(); }
      catch (e) { toast("Invalid value", e.message, "error"); return; }
      try {
        const r = await patch("/api/settings", { [key]: patchBody });
        data = r.settings;
        if (key === "appearance") applyAppearance(data.appearance);
        toast("Settings saved", label(key), "success");
      } catch (e) { toast("Not saved", e.message, "error"); }
    }, { cls: "primary" });
    return h("div", {}, h("div", { class: "form-grid" }, others), bools.length ? h("div", { class: "form-grid", style: { marginTop: "14px" } }, bools) : null,
      h("div", { class: "btn-row", style: { marginTop: "16px" } }, save));
  }

  async function show(key) {
    const panel = h("section", { class: "panel" }, h("div", { class: "panel-body" }));
    const pb = panel.firstChild;
    clear(body, panel);
    if (key === "agents") { pb.append(await agentsForm()); return; }
    if (key === "ai") pb.append(await aiExtras());
    if (key === "voice") pb.append(await voiceExtras());
    if (key === "remote") pb.append(h("div", { class: "callout", style: { marginBottom: "14px" } }, "Recommended: keep JARVIS on 127.0.0.1 and run ", h("code", {}, "tailscale serve --bg 8770"),
      " — your iPhone reaches it over WireGuard with a valid HTTPS certificate and JARVIS is never exposed to the public internet. Then pair the phone in Security → Remote devices. See docs/REMOTE_ACCESS.md."));
    pb.append(sectionForm(key, key === "agents" ? ["agents"] : []));
    if (key === "ai") pb.querySelector('[name="model"]')?.setAttribute("list", "model-list");
    if (key === "server") pb.append(h("div", { class: "callout warn", style: { marginTop: "12px" } }, "Server changes take effect after restarting JARVIS."));
  }

  async function aiExtras() {
    const box = h("div", { style: { marginBottom: "18px", display: "grid", gap: "12px" } });
    let secrets = { secrets: [] };
    try { secrets = await get("/api/secrets"); } catch { /* ignore */ }
    const has = secrets.secrets.find((s) => s.name === "OPENAI_API_KEY");
    const keyIn = h("input", { type: "password", placeholder: has ? `configured (${has.hint}) — enter a new key to replace` : "sk-…", autocomplete: "off" });
    const out = h("div");
    const models = h("datalist", { id: "model-list" });
    let usage = null;
    try { usage = await get("/api/ai/usage"); } catch { /* ignore */ }
    box.append(h("div", { class: "panel-title" }, "OpenAI API key"),
      h("div", { class: "btn-row" }, h("div", { style: { flex: 1, minWidth: "240px" } }, keyIn),
        btn("Save key", async () => { if (!keyIn.value.trim()) return; try { await post("/api/secrets", { name: "OPENAI_API_KEY", value: keyIn.value.trim() }); keyIn.value = ""; toast("API key stored (encrypted)", "", "success"); show("ai"); } catch (e) { toast("Failed", e.message, "error"); } }, { cls: "primary" }),
        has ? btn("Remove", async () => { await del("/api/secrets/OPENAI_API_KEY"); show("ai"); }, { cls: "ghost" }) : null,
        btn("Test connection", async (e) => { e.currentTarget.disabled = true; const r = await post("/api/ai/test").catch((err) => ({ ok: false, error: err.message })); e.currentTarget.disabled = false;
          clear(out, h("div", { class: `callout ${r.ok ? "" : "err"}` }, r.ok ? `Connected — ${r.model} replied “${r.reply}” in ${r.latency_ms} ms.` : `Failed: ${r.error}`)); }),
        btn("Fetch models", async () => { try { const r = await get("/api/ai/models"); clear(models, r.models.map((m) => h("option", { value: m }))); toast(`${r.models.length} models available`, "Start typing in the model field to pick one.", "success"); } catch (e) { toast("Couldn't list models", e.message, "error"); } })),
      h("div", { class: "field-help" }, "Stored encrypted in the JARVIS secret store — never in settings, logs or backups."), out, models,
      usage?.last_24h ? h("div", { class: "faint", style: { fontSize: "12px" } }, `Token usage — last 24h: ${usage.last_24h.i.toLocaleString()} in / ${usage.last_24h.o.toLocaleString()} out (${usage.last_24h.n} requests) · all time: ${usage.all_time.i.toLocaleString()} in / ${usage.all_time.o.toLocaleString()} out`) : null,
      h("hr", { style: { border: "none", borderTop: "1px solid var(--line)", width: "100%" } }));
    return box;
  }

  async function voiceExtras() {
    const box = h("div", { style: { marginBottom: "18px", display: "grid", gap: "12px" } });
    const out = h("div");
    let st = {}, devs = { devices: [] };
    try { st = await get("/api/voice/status"); devs = await get("/api/voice/devices"); } catch { /* ignore */ }
    const av = st.availability || {};
    box.append(h("div", { class: "btn-row" }, h("span", { class: "panel-title" }, "Voice service"), tag(st.state || "off", st.state === "error" ? "err" : st.state && st.state !== "off" ? "ok" : ""),
      st.engines ? h("span", { class: "dim", style: { fontSize: "12px" } }, `wake: ${st.engines.wake || "none"} · STT: ${st.engines.stt || "none"} · TTS: ${st.engines.tts || "none"}`) : null,
      h("span", { class: "grow" }),
      btn("Start listening", async () => { const r = await post("/api/voice/start"); toast(`Voice: ${r.state}`, r.detail || (r.errors || []).join("; "), r.state === "error" ? "error" : "success"); show("voice"); }, { cls: "primary" }),
      btn("Stop", async () => { await post("/api/voice/stop"); show("voice"); }),
      btn("Test microphone", async (e) => { e.currentTarget.disabled = true; clear(out, loading("Recording 3 seconds — speak now…")); const r = await post("/api/voice/test-mic", { seconds: 3 }).catch((err) => ({ ok: false, error: err.message })); e.currentTarget.disabled = false;
        clear(out, h("div", { class: `callout ${r.ok ? "" : "err"}` }, r.error ? r.error : `${r.verdict} — peak ${r.peak_dbfs} dBFS, average ${r.average_dbfs} dBFS, noise floor ${r.noise_floor_dbfs} dBFS`,
          r.diagnostics?.hints?.length ? h("ul", {}, r.diagnostics.hints.map((x) => h("li", {}, x))) : null)); }),
      btn("Test voice", async () => { const r = await post("/api/voice/speak", { text: "Good evening. All systems are operational." }).catch((err) => ({ ok: false, error: err.message })); if (!r.ok) toast("Speech failed", r.error, "error"); })),
      out,
      (st.errors || []).length ? h("div", { class: "callout warn" }, h("ul", { style: { margin: 0, paddingLeft: "18px" } }, st.errors.map((e) => h("li", {}, e)))) : null,
      h("div", { class: "panel-title" }, "Engines on this laptop"),
      h("table", { class: "data" }, h("tbody", {}, Object.entries(av).map(([k, v]) => h("tr", {}, h("td", {}, k.replace("_", " ")), h("td", {}, tag(v.available ? "available" : "unavailable", v.available ? "ok" : "")), h("td", { class: "dim", style: { fontSize: "12px" } }, v.hint || v.model || ""))))),
      h("div", { class: "panel-title" }, `Microphones ${devs.server ? `(${devs.server})` : ""}`),
      devs.devices.length ? h("table", { class: "data" }, h("tbody", {}, devs.devices.map((d) => h("tr", {}, h("td", {}, d.name), h("td", { class: "mono", style: { fontSize: "11px" } }, d.id),
        h("td", {}, d.muted ? tag("muted", "err") : null, d.id === devs.default ? tag("default", "ok") : null),
        h("td", {}, btn("Use", async () => { await patch("/api/settings", { voice: { input_device: d.id, input_backend: d.backend } }); toast("Microphone selected", d.name, "success"); show("voice"); }, { cls: "sm" })))))) :
        h("div", { class: "callout warn" }, "No microphones detected. Check that PulseAudio/PipeWire is running and the mic is connected (see Test microphone for diagnostics)."),
      h("hr", { style: { border: "none", borderTop: "1px solid var(--line)", width: "100%" } }));
    return box;
  }

  async function agentsForm() {
    const agents = await get("/api/agents");
    const cfg = data.agents.agents || {};
    const rows = agents.map((a) => {
      const en = h("input", { type: "checkbox", checked: (cfg[a.name]?.enabled ?? true), disabled: a.name === "jarvis" });
      const steps = h("input", { type: "number", min: "1", max: "100", value: cfg[a.name]?.max_steps ?? "", placeholder: "default", style: { width: "90px" } });
      const model = h("input", { type: "text", value: cfg[a.name]?.model ?? "", placeholder: "default model", style: { width: "170px" } });
      return { a, en, steps, model, el: h("tr", {}, h("td", {}, en), h("td", {}, h("b", {}, a.title), h("div", { class: "dim", style: { fontSize: "12px" } }, a.description)), h("td", {}, tag(a.max_risk, `risk-${a.max_risk}`)), h("td", { class: "num" }, a.tool_count), h("td", {}, steps), h("td", {}, model)) };
    });
    const par = h("input", { type: "number", min: "1", max: "8", value: data.agents.max_parallel_steps, style: { width: "90px" } });
    return h("div", {}, h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["On", "Agent", "Max risk", "Tools", "Max steps", "Model override"].map((x) => h("th", {}, x)))), h("tbody", {}, rows.map((r) => r.el))),
      h("div", { class: "btn-row", style: { marginTop: "12px" } }, h("label", { class: "field" }, h("span", {}, "Max parallel task steps"), par),
        btn("Save", async () => {
          const out = {};
          for (const r of rows) out[r.a.name] = { enabled: r.en.checked, max_steps: r.steps.value ? Number(r.steps.value) : null, model: r.model.value.trim() };
          try { const res = await patch("/api/settings", { agents: { agents: out, max_parallel_steps: Number(par.value) } }); data = res.settings; toast("Agent settings saved", "", "success"); } catch (e) { toast("Not saved", e.message, "error"); }
        }, { cls: "primary" })));
  }

  load();
  return () => {};
}
