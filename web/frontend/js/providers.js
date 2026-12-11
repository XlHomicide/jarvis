// AI Providers – the one place to enter, test, change and remove API keys, pick the primary and fallback provider and models.
// A saved key can never be shown again: the server only ever returns "••••last4". Every status here comes from the provider
// itself (an authenticated model-list request); a green tick means the provider answered, nothing else.
import { del, get, isDesktop, post, put } from "./api.js";
import { ago, card, empty, form, h, modal, pill, toast } from "./ui.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const money = (n) => (n == null ? null : `$${Number(n).toFixed(2)}`);
const fail = (e) => toast({ title: "AI Providers", body: e.message, level: "error" }, 12000);

export async function providersCard() {
  const box = h("div");
  let st = null; const models = {};                      // pid -> { list, error }

  async function load() { st = await get("/api/ai/providers"); draw(); }

  async function loadModels(pid, refresh = false) {
    models[pid] = { loading: true }; draw();
    try { const r = await get(`/api/ai/models/${pid}${refresh ? "?refresh=true" : ""}`); models[pid] = { list: r.models, error: r.error }; }
    catch (e) { models[pid] = { list: [], error: e.message }; }
    draw();
  }

  function providerCard(p) {
    const keyIn = h("input", { class: "input", type: "password", autocomplete: "off", spellcheck: "false", placeholder: p.key_set ? `saved ${p.key_hint} – type a new key to replace it` : "Paste your API key", "aria-label": `${p.name} API key` });
    const showBtn = btn("Show", () => { const on = keyIn.type === "password"; keyIn.type = on ? "text" : "password"; showBtn.textContent = on ? "Hide" : "Show"; }, "sm");
    const t = p.last_test;
    const state = !p.configured ? pill(p.needs_key && !p.key_set ? "no key" : "not ready", "warn") : !t ? pill("not tested", "") : t.ok ? pill("connected ✔", "ok") : pill(`failed: ${t.kind || "error"}`, "err");
    const m = models[p.id];
    const modelSel = h("select", { class: "input", style: { maxWidth: "320px" }, "aria-label": `${p.name} model` }, h("option", { value: "" }, m?.list?.length ? "Choose a model…" : (m?.loading ? "Loading models…" : "Load models →")),
      ...(m?.list || []).map((x) => h("option", { value: x, selected: x === p.model }, x)));
    const needKey = p.needs_key && !p.key_set;
    return h("div", { class: "card", style: { marginTop: "10px" } }, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("h3", { style: { margin: 0 } }, p.name), state, p.is_primary ? pill("primary", "ok") : null, p.is_fallback ? pill("fallback", "info") : null,
        p.kind === "custom" ? pill("added by you") : null, h("span", { style: { marginLeft: "auto" } }), p.model ? h("span", { class: "mono muted" }, p.model) : h("span", { class: "muted" }, "no model chosen")),
      p.base_url ? h("div", { class: "mono muted", style: { fontSize: "11px" } }, p.base_url) : null,
      t ? h("div", { class: t.ok ? "muted" : "banner err", style: { fontSize: "12px" } }, `${new Date(t.at * 1000).toLocaleString()} (${ago(t.at)}) – ${t.detail}`) : null,
      p.spend_30d?.calls ? h("div", { class: "muted", style: { fontSize: "12px" } }, `Last 30 days: ${p.spend_30d.calls} call(s)${money(p.spend_30d.cost) ? `, about ${money(p.spend_30d.cost)} (estimate)` : ""}`) : null,
      isDesktop && (p.needs_key || p.id === "custom") ? h("div", { class: "row wrap" }, h("div", { style: { flex: 1, minWidth: "220px" } }, keyIn), showBtn,
        btn(p.key_set ? "Update key" : "Save key", async () => { try { await put(`/api/ai/providers/${p.id}/key`, { key: keyIn.value }); keyIn.value = ""; toast({ title: `${p.name} key saved`, body: "Press Test connection to check it." }); await load(); } catch (e) { fail(e); } }, "primary sm"),
        p.key_set ? btn("Remove key", async () => { if (await modal(`Remove the ${p.name} key?`, h("div", {}, "The key is deleted from this computer. Anything using this provider stops working until you add a key again."), [{ label: "Remove key", class: "danger" }])) { try { await del(`/api/ai/providers/${p.id}/key`); delete models[p.id]; await load(); } catch (e) { fail(e); } } }, "danger sm") : null)
        : (!isDesktop && p.needs_key ? h("div", { class: "muted" }, "Keys can only be entered from the desktop app.") : null),
      h("div", { class: "row wrap" },
        btn("Test connection", async (e) => { e.target.disabled = true; try { const r = await post(`/api/ai/providers/${p.id}/test`, { model: p.model || null }); toast({ title: r.ok ? `${p.name}: connected` : `${p.name}: not connected`, body: r.detail, level: r.ok ? "info" : "error" }, r.ok ? 6000 : 14000); if (r.ok) loadModels(p.id, true); } catch (x) { fail(x); } await load(); }, "sm"),
        p.configured ? btn(m?.list ? "Refresh models" : "Load models", () => loadModels(p.id, true), "sm") : null,
        p.configured && p.model ? btn("Send test message", async (e) => { e.target.disabled = true; try { const r = await post("/api/ai/test", { provider: p.id, model: p.model }); toast({ title: r.ok ? `${p.name} replied` : `${p.name} did not reply`, body: r.ok ? `“${r.reply}” in ${r.seconds}s (uses a few tokens)` : r.error, level: r.ok ? "info" : "error" }, r.ok ? 7000 : 14000); } catch (x) { fail(x); } e.target.disabled = false; }, "sm") : null),
      p.configured && (m?.list?.length || m?.loading || m?.error) ? h("div", { class: "col" }, m.error ? h("div", { class: "banner warn" }, m.error) : null,
        h("div", { class: "row wrap" }, modelSel, btn("Use as primary", async () => { if (!modelSel.value) return toast({ title: "Choose a model first", level: "warning" }); try { await put("/api/ai/default", { provider: p.id, model: modelSel.value }); toast({ title: `Primary: ${p.name}`, body: modelSel.value }); await load(); } catch (e) { fail(e); } }, "sm primary"),
          isDesktop ? btn("Use as fallback", async () => { if (!modelSel.value) return toast({ title: "Choose a model first", level: "warning" }); try { await put("/api/ai/providers/fallback", { provider: p.id, model: modelSel.value }); toast({ title: `Fallback: ${p.name}`, body: modelSel.value }); await load(); } catch (e) { fail(e); } }, "sm") : null)) : null,
      p.kind === "custom" && isDesktop ? btn("Delete this provider", async () => { if (await modal(`Delete ${p.name}?`, h("div", {}, "Its key is deleted and any agent, default or fallback using it is reset."), [{ label: "Delete", class: "danger" }])) { try { st = await del(`/api/ai/providers/custom/${p.id}`); draw(); } catch (e) { fail(e); } } }, "danger sm") : null,
      p.id === "custom" && isDesktop ? customUrl() : null));
  }

  function customUrl() {
    const url = h("input", { class: "input", placeholder: "https://your-server/v1", value: st.providers.find((x) => x.id === "custom")?.base_url || "" });
    return h("div", { class: "row wrap" }, h("small", { class: "muted" }, "Server address"), h("div", { style: { flex: 1, minWidth: "220px" } }, url),
      btn("Save address", async () => { try { await put("/api/ai/options", { custom_ai_base_url: url.value }); toast({ title: "Address saved" }); await load(); } catch (e) { fail(e); } }, "sm"));
  }

  async function addCustom() {
    const f = await form("Add an OpenAI-compatible provider", [{ name: "name", label: "Name (e.g. My LLM server)" }, { name: "url", label: "Server address (https://…/v1)" }, { name: "key", label: "API key (optional, stored encrypted)", type: "password" }], "Add provider");
    if (!f) return;
    try { st = await post("/api/ai/providers/custom", { name: f.name, base_url: f.url, key: f.key || null }); toast({ title: "Provider added", body: "Now press Test connection." }); draw(); } catch (e) { fail(e); }
  }

  function draw() {
    if (!st) return;
    const prim = st.providers.find((p) => p.is_primary), fb = st.fallback;
    set(box, card("AI Providers & API keys", h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("b", {}, "Primary:"), primaryPill(), h("b", {}, "Fallback:"), fb ? pill(`${st.providers.find((p) => p.id === fb.provider)?.name || fb.provider} · ${fb.model}`, "info") : pill("none", ""),
        fb && isDesktop ? btn("Clear fallback", async () => { try { st = await put("/api/ai/providers/fallback", {}); draw(); } catch (e) { fail(e); } }, "sm") : null,
        h("span", { style: { marginLeft: "auto" } }), isDesktop ? btn("+ Add provider", addCustom, "sm primary") : null),
      h("div", { class: "muted", style: { fontSize: "12px" } }, "Keys are stored encrypted on this computer and never shown again – only the last four characters. “Connected” means the provider itself accepted the key. If the primary model fails, JARVIS tells you, and uses the fallback only if you set one. Models for individual agents are chosen in AI model below."),
      st.providers.map(providerCard), h("div", { class: "muted", style: { fontSize: "11px" } }, st.note))));
    function primaryPill() { return prim ? pill(`${prim.name}${prim.model ? " · " + prim.model : ""}`, "ok") : pill(st.primary === "auto" ? "Auto (best model per task)" : st.primary, "ok"); }
  }

  await load().catch((e) => set(box, card("AI Providers & API keys", empty(`Unavailable: ${e.message}`))));
  return box;
}
