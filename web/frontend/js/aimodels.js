// AI model selection: Settings → AI model (default model, providers, per-agent models, test) and the
// conversation model switcher in the Command Centre / Chat. Everything goes through /api/ai; API keys stay in
// Settings → API keys (desktop only) and never reach this page.
import { get, isDesktop, post, put } from "./api.js";
import { card, h, modal, pill, toast } from "./ui.js";

const PNAMES = { openai: "OpenAI", anthropic: "Claude", gemini: "Gemini", ollama: "Ollama", custom: "Custom" };
export const label = (spec) => { if (!spec) return "–"; if (spec === "auto" || spec === "auto:auto") return "Auto · best per task"; const i = spec.indexOf(":"); return `${PNAMES[spec.slice(0, i)] || spec.slice(0, i)} · ${spec.slice(i + 1)}`; };

async function modelOptions(pid, current) {
  const r = await get(`/api/ai/models/${pid}`).catch((e) => ({ models: [], manual: [], error: e.message }));
  const ids = [...new Set([current, ...(r.manual || []), ...(r.models || [])].filter(Boolean))];
  return { ids, listed: new Set(r.models || []), error: r.error, discovered: r.discovered };
}

// provider + model chooser used by every picker; resolves {provider, model} or null
async function chooseModel(title, state, preset, extra, allowAuto = false) {
  const provSel = h("select", { class: "input" },
    allowAuto ? h("option", { value: "auto", selected: preset.provider === "auto" }, "Auto – JARVIS picks the best model for each task") : null,
    state.providers.map((p) =>
    h("option", { value: p.id, selected: p.id === preset.provider, disabled: !p.configured }, `${p.name}${p.configured ? "" : ` – ${p.status}`}`)));
  const modelField = h("label", { class: "field" }, "Model");
  const modelSel = h("select", { class: "input" });
  const typed = h("input", { class: "input", placeholder: "…or type a model id" });
  const note = h("div", { class: "muted", style: { fontSize: "12px" } });
  const fill = async () => {
    const isAuto = provSel.value === "auto";
    modelField.hidden = isAuto; typed.hidden = isAuto;
    if (isAuto) {
      note.textContent = "Checking what Auto can use…";
      const plan = await get("/api/ai/auto").catch(() => null);
      note.replaceChildren(h("div", {}, "Auto sorts each request and uses the strongest suitable model you have. The reason is shown on every reply; within an ongoing task it keeps the same model. If a model fails, Auto moves to the next one and tells you."),
        ...(plan ? Object.values(plan).map((t) => h("div", { class: "mono", style: { fontSize: "11.5px" } }, `${t.label}: ${t.candidates.map(label).join("  →  ") || "nothing configured"}`)) : []));
      return;
    }
    const p = state.providers.find((x) => x.id === provSel.value);
    const cur = p.id === preset.provider ? preset.model : p.model;
    note.textContent = "Loading models…";
    const o = await modelOptions(p.id, cur);
    modelSel.replaceChildren(...o.ids.map((id) => h("option", { value: id, selected: id === cur }, o.listed.has(id) || !o.discovered ? id : `${id} (not listed by ${p.name})`)));
    note.textContent = o.error ? `Model list unavailable: ${o.error}` : `${o.ids.length} models available from ${p.name}.`;
  };
  provSel.addEventListener("change", fill);
  await fill();
  modelField.append(modelSel);
  const ok = await modal(title, h("div", { class: "col" }, h("label", { class: "field" }, "Provider", provSel),
    modelField, typed, note, extra || null), [{ label: "Use this model" }]);
  if (!ok) return null;
  if (provSel.value === "auto") return { provider: "auto", model: "auto" };
  return { provider: provSel.value, model: typed.value.trim() || modelSel.value };
}

// Small "provider · model" button for a conversation; onChange(spec) after a switch.
export function modelSwitcher(getCid, onChange) {
  const b = h("button", { class: "btn sm model-pill", title: "AI model for this conversation (history is kept when you switch)" }, "AI …");
  const refresh = async () => {
    const cid = getCid();
    try {
      const m = cid ? (await get(`/api/ai/conversation/${cid}`)).model : await get("/api/ai").then((s) => s.default.provider === "auto" ? "auto" : `${s.default.provider}:${s.default.model}`);
      b.textContent = label(m); b.dataset.spec = m; onChange && onChange(m);
    } catch { b.textContent = "AI model ?"; }
  };
  b.addEventListener("click", async () => {
    const state = await get("/api/ai");
    const cid = getCid();
    const spec = b.dataset.spec || "";
    const i = spec === "auto" ? 4 : spec.indexOf(":");
    const makeDefault = h("input", { type: "checkbox" });
    const pick = await chooseModel(cid ? "AI model for this conversation" : "Default AI model", state,
      { provider: spec.slice(0, i) || state.default.provider, model: spec.slice(i + 1) || state.default.model },
      h("div", { class: "col" }, h("label", { class: "switch" }, makeDefault, "Also make it the default for new conversations"),
        h("div", { class: "muted", style: { fontSize: "12px" } }, "The conversation so far is kept: the new model reads the same history and memories.")), true);
    if (!pick) return;
    try {
      if (cid) await put(`/api/ai/conversation/${cid}`, pick);
      if (!cid || makeDefault.checked) await put("/api/ai/default", pick);
      toast({ title: "AI model", body: `Now using ${label(pick.provider === "auto" ? "auto" : `${pick.provider}:${pick.model}`)}` });
      refresh();
    } catch (e) { toast({ title: "AI model", body: e.message, level: "error" }); }
  });
  refresh();
  return { el: b, refresh };
}

// Settings → AI model
export async function aiCard() {
  const box = h("div", {});
  const render = async () => {
    const st = await get("/api/ai");
    const rows = st.providers.map((p) => {
      const test = h("button", { class: "btn sm", disabled: !p.configured }, "Test");
      const result = h("span", { class: "muted", style: { fontSize: "12px" } });
      test.addEventListener("click", async () => {
        test.disabled = true; result.textContent = `asking ${p.model}…`;
        try {
          const r = await post("/api/ai/test", { provider: p.id, model: p.model });
          result.replaceChildren(r.ok ? pill(`works · ${r.seconds}s · “${r.reply}”`, "ok") : pill(r.error, "err"));
        } catch (e) { result.replaceChildren(pill(e.message, "err")); }
        finally { test.disabled = false; }
      });
      const choose = h("button", { class: "btn sm", disabled: !p.configured }, "Choose model");
      choose.addEventListener("click", async () => {
        const pick = await chooseModel(`${p.name} model`, { providers: [p] }, { provider: p.id, model: p.model },
          h("div", { class: "muted", style: { fontSize: "12px" } }, "Becomes the default model."));
        if (pick) { try { await put("/api/ai/default", pick); toast({ title: "Default model", body: label(`${pick.provider}:${pick.model}`) }); render(); } catch (e) { toast({ title: "AI model", body: e.message, level: "error" }); } }
      });
      const isDefault = st.default.provider === p.id;   // with Auto as the default no single provider is
      return h("div", { class: "row wrap", style: { gap: "8px", padding: "6px 0", borderBottom: "1px solid var(--line, #1c2a3a)" } },
        h("b", { style: { minWidth: "150px" } }, p.name), pill(p.configured ? "ready" : p.status, p.configured ? "ok" : ""),
        h("span", { class: "mono" }, p.model || "no model"), isDefault ? pill("default", "ok") : null, choose, test, result);
    });
    const effort = h("select", { class: "input", style: { maxWidth: "160px" } }, ["low", "medium", "high"].map((e) => h("option", { value: e, selected: e === st.effort }, e)));
    effort.addEventListener("change", () => put("/api/ai/options", { effort: effort.value }).then(() => toast({ title: "Saved", body: `Claude effort: ${effort.value}` })).catch((e) => toast({ title: "AI", body: e.message, level: "error" })));
    const url = h("input", { class: "input", value: st.custom_ai_base_url || "", placeholder: "https://openrouter.ai/api/v1 or http://127.0.0.1:1234/v1", disabled: !isDesktop });
    const saveUrl = h("button", { class: "btn sm", disabled: !isDesktop }, "Save");
    saveUrl.addEventListener("click", () => put("/api/ai/options", { custom_ai_base_url: url.value }).then(() => { toast({ title: "Saved", body: "Custom server address" }); render(); }).catch((e) => toast({ title: "AI", body: e.message, level: "error" })));
    const agentRows = st.agents.map((a) => {
      const spec = st.agent_models[a];
      const b = h("button", { class: "btn sm" }, spec ? label(spec) : "default model");
      b.addEventListener("click", async () => {
        const i = spec ? spec.indexOf(":") : -1;
        const pick = await chooseModel(`Model for the ${a} agent`, st, i > 0 ? { provider: spec.slice(0, i), model: spec.slice(i + 1) } : st.default);
        if (pick) { await put("/api/ai/agent", { agent: a, ...pick }).catch((e) => toast({ title: "AI", body: e.message, level: "error" })); render(); }
      });
      const reset = spec ? h("button", { class: "btn sm", onclick: async () => { await put("/api/ai/agent", { agent: a }); render(); } }, "Use default") : null;
      return h("div", { class: "row", style: { gap: "8px" } }, h("span", { style: { minWidth: "130px" } }, a === "background" ? "background work" : a), b, reset);
    });
    box.replaceChildren(card("AI model", h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("span", {}, "Default for new conversations:"), pill(label(st.default.provider === "auto" ? "auto" : `${st.default.provider}:${st.default.model}`), "ok"),
        st.default.provider === "auto" ? null : h("button", { class: "btn sm", onclick: async () => { await put("/api/ai/default", { provider: "auto", model: "auto" }); toast({ title: "Default model", body: "Auto – best model per task" }); render(); } }, "Use Auto")),
      h("div", { class: "muted", style: { fontSize: "12px" } }, "Switch a single conversation from the model button above the conversation – its history is kept. A model you pick yourself is never changed: if it fails, JARVIS tells you what failed. Auto (opt-in) picks per task, shows why on each reply, and moves to the next model if one fails. API keys: Settings → API keys (desktop)."),
      ...rows,
      h("label", { class: "field" }, "Claude thinking effort (low = fastest replies)", effort),
      h("label", { class: "field" }, "Custom OpenAI-compatible server (desktop only)", h("div", { class: "row" }, url, saveUrl)),
      h("details", {}, h("summary", {}, "Models for specialist agents and background work"),
        h("div", { class: "col", style: { marginTop: "8px" } }, h("div", { class: "muted", style: { fontSize: "12px" } },
          "Agents delegated to by JARVIS, and background work (briefings, summaries), can use their own model. Self-development and speech recognition stay on OpenAI."), ...agentRows)))));
  };
  render().catch((e) => box.replaceChildren(card("AI model", h("div", { class: "muted" }, `Unavailable: ${e.message}`))));
  return box;
}
