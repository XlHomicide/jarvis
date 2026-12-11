// Automation Studio – "when this happens, do that": schedules, intervals, CPU/RAM/disk thresholds and new files trigger
// JARVIS tool steps. Steps run through the normal approval policy (dangerous ones ask every time); nothing is approved
// automatically. Saving goes through the automation_* tools so remote devices get the same checks as chat.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";
import { workflowStudio } from "./workflows.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const RISK = { safe: "ok", moderate: "warn", dangerous: "err", forbidden: "err", depends: "" };
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const TEMPLATES = [
  { name: "Morning internet check", trigger: { type: "daily", at: "08:00", days: [0, 1, 2, 3, 4] },
    steps: [{ tool: "internet_check", args: {} }, { tool: "send_notification", args: { title: "Good morning", body: "Checked your connection at {time}." } }] },
  { name: "High memory warning", trigger: { type: "metric", metric: "mem", above: 90, cooldown_minutes: 30 },
    steps: [{ tool: "memory_by_app", args: {} }, { tool: "send_notification", args: { title: "Memory at {value}%", body: "See System Control Centre → Memory for what is using it.", level: "warning" } }] },
  { name: "New PDF in Downloads", trigger: { type: "file", folder: "~/Downloads", pattern: "*.pdf" },
    steps: [{ tool: "send_notification", args: { title: "New PDF downloaded", body: "{name}" } }] },
];

async function tool(name, args) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message || "", level: "warning" });
  else if (!r.ok) toast({ title: "Not done", body: r.error || r.message || "", level: "error" });
  return r;
}

async function rules(root) {
  const list = h("div"), side = h("div");
  root.append(h("div", { class: "row", style: { marginBottom: "8px" } }, h("span", { class: "muted" }, "When this happens, JARVIS does that – every step follows your approval rules"), h("span", { style: { marginLeft: "auto" } }), btn("+ New automation", () => editor(null), "primary")),
    h("div", { class: "au" }, list, side));
  let tools = [];
  get("/api/automations/tools").then((t) => { tools = t; }).catch(() => {});

  async function load() {
    const items = await get("/api/automations");
    set(list, items.length ? items.map((a) => h("div", { class: "card au-item" },
      h("div", { class: "row", style: { gap: "8px" } },
        h("label", { class: "switch", title: a.enabled ? "On" : "Off" }, h("input", { type: "checkbox", checked: a.enabled, onchange: async (e) => {
          const r = await tool("automation_set_enabled", { id: a.id, enabled: e.target.checked }); if (!r.ok) e.target.checked = !e.target.checked; load();
        } }), h("span")),
        h("div", { class: "grow" }, h("div", { class: "title" }, a.name), h("div", { class: "muted" }, a.describe)),
        a.last_status ? pill(a.last_status, a.last_status === "ok" ? "ok" : a.last_status.startsWith("waiting") ? "warn" : "err") : pill("never run", "")),
      h("div", { class: "au-steps" }, a.steps.map((s, i) => h("span", { class: "au-step mono" }, `${i + 1}. ${s.tool}`))),
      h("div", { class: "row", style: { gap: "6px" } },
        h("span", { class: "muted grow", style: { fontSize: "12px" } }, a.last_run ? `last run ${ago(a.last_run)} · ${a.run_count} runs` : `${a.created_via === "remote" ? "created from a remote device · " : ""}not run yet`),
        btn("Run now", async () => { const r = await tool("automation_run_now", { id: a.id }); if (r.ok) toast({ title: a.name, body: r.result.status }); load(); history(a); }, "sm"),
        btn("History", () => history(a), "sm"), btn("Edit", () => editor(a), "sm"),
        btn("Delete", async () => {
          if (!await modal(`Delete "${a.name}"?`, h("div", {}, "The automation and its run history are removed."), [{ label: "Delete", class: "danger" }])) return;
          await tool("automation_delete", { id: a.id }); set(side); load();
        }, "sm danger")))) : card("No automations yet", h("div", { class: "col" }, h("div", { class: "muted" }, "Start from an example or build your own:"),
      h("div", { class: "row wrap" }, TEMPLATES.map((t) => btn(t.name, () => editor(null, t), "sm"))))));
  }

  async function history(a) {
    const rows = await get(`/api/automations/runs?id=${a.id}&limit=30`);
    set(side, card(`History – ${a.name}`, rows.length ? h("div", { class: "list" }, rows.map((r) => h("div", { class: "item" },
      h("div", { class: "grow" }, h("div", { class: "title" }, pill(r.status, r.status === "ok" ? "ok" : r.status.startsWith("waiting") ? "warn" : "err"), " ", r.reason || ""),
        h("div", { class: "muted", style: { fontSize: "12px" } }, `${ago(r.ts)} · ${r.ms} ms`),
        r.steps.map((s) => h("div", { class: "mono muted", style: { fontSize: "11px" } }, `${s.status === "ok" ? "✓" : s.status === "awaiting approval" ? "…" : "✗"} ${s.tool}${s.approval_id ? ` (approval #${s.approval_id})` : ""}${s.detail ? ` – ${s.detail.slice(0, 140)}` : ""}`)))))) : empty("Not run yet.")));
  }

  function editor(a, tpl) {
    const src = a || tpl || { name: "", trigger: { type: "daily", at: "08:00", days: [0, 1, 2, 3, 4, 5, 6] }, steps: [{ tool: "send_notification", args: { title: "" } }] };
    const st = { trigger: JSON.parse(JSON.stringify(src.trigger)), steps: JSON.parse(JSON.stringify(src.steps)) };
    const name = h("input", { class: "input", value: src.name, placeholder: "Name, e.g. Morning check" });
    const trigBox = h("div", { class: "col" }), stepsBox = h("div", { class: "col" }), check = h("div");
    const typeSel = h("select", { class: "input", onchange: () => { st.trigger = { type: typeSel.value, ...({ daily: { at: "08:00", days: [0, 1, 2, 3, 4, 5, 6] }, interval: { minutes: 60 }, metric: { metric: "mem", above: 90, cooldown_minutes: 30 }, file: { folder: "~/Downloads", pattern: "*" } })[typeSel.value] }; drawTrig(); } },
      [["daily", "At a time of day"], ["interval", "Every N minutes"], ["metric", "When CPU / memory / disk is high"], ["file", "When a new file appears"], ["manual", "Only when I run it"]]
        .map(([v, l]) => h("option", { value: v, selected: st.trigger.type === v }, l)));
    const field = (label, el) => h("label", { class: "col au-field" }, h("span", { class: "muted" }, label), el);
    const bind = (key, el, conv = (x) => x) => { el.addEventListener("input", () => { st.trigger[key] = conv(el.value); }); return el; };
    function drawTrig() {
      const t = st.trigger;
      set(trigBox, typeSel,
        t.type === "daily" ? h("div", { class: "row wrap" }, field("Time", bind("at", h("input", { class: "input", type: "time", value: t.at }))),
          h("div", { class: "row wrap au-days" }, DAYS.map((d, i) => h("label", {}, h("input", { type: "checkbox", checked: (t.days || []).includes(i), onchange: (e) => {
            t.days = e.target.checked ? [...new Set([...(t.days || []), i])].sort() : (t.days || []).filter((x) => x !== i); } }), d)))) : null,
        t.type === "interval" ? field("Every (minutes, at least 5)", bind("minutes", h("input", { class: "input", type: "number", min: 5, value: t.minutes }), Number)) : null,
        t.type === "metric" ? h("div", { class: "row wrap" }, field("Measure", bind("metric", h("select", { class: "input" }, [["cpu", "CPU"], ["mem", "Memory"], ["disk", "Disk (/)"]].map(([v, l]) => h("option", { value: v, selected: t.metric === v }, l))))),
          field("Above (%)", bind("above", h("input", { class: "input", type: "number", min: 1, max: 100, value: t.above }), Number)),
          field("Then wait (minutes)", bind("cooldown_minutes", h("input", { class: "input", type: "number", min: 5, value: t.cooldown_minutes }), Number))) : null,
        t.type === "file" ? h("div", { class: "row wrap" }, field("Folder (inside your home)", bind("folder", h("input", { class: "input", value: t.folder }))),
          field("Files matching", bind("pattern", h("input", { class: "input", value: t.pattern, style: { width: "120px" } })))) : null,
        h("div", { class: "muted", style: { fontSize: "12px" } }, t.type === "file" ? "Use {file} (full path) or {name} in step settings. Files already there don't count." :
          t.type === "metric" ? "Use {value} in step settings for the measured percentage." : "Use {time} or {date} in step settings."));
    }
    function argInputs(step, def) {
      const props = def?.parameters?.properties || {}, req = def?.parameters?.required || [];
      const keys = Object.keys(props);
      if (!keys.length) return h("div", { class: "muted", style: { fontSize: "12px" } }, "No settings.");
      return h("div", { class: "row wrap" }, keys.map((k) => {
        const p = props[k], v = step.args[k];
        let el;
        if (p.enum) el = h("select", { class: "input" }, h("option", { value: "" }, "–"), p.enum.map((o) => h("option", { value: o, selected: v === o }, o)));
        else if (p.type === "boolean") el = h("select", { class: "input" }, h("option", { value: "" }, "–"), h("option", { value: "true", selected: v === true }, "yes"), h("option", { value: "false", selected: v === false }, "no"));
        else if (p.type === "object" || p.type === "array") el = h("input", { class: "input mono", value: v === undefined ? "" : JSON.stringify(v), placeholder: "JSON" });
        else el = h("input", { class: "input", value: v ?? "", type: p.type === "integer" || p.type === "number" ? "number" : "text", placeholder: p.description || "" });
        el.addEventListener("change", () => {
          const raw = el.value;
          if (raw === "") delete step.args[k];
          else if (p.type === "boolean") step.args[k] = raw === "true";
          else if (p.type === "integer" || p.type === "number") step.args[k] = Number(raw);
          else if (p.type === "object" || p.type === "array") { try { step.args[k] = JSON.parse(raw); el.classList.remove("bad"); } catch { el.classList.add("bad"); } }
          else step.args[k] = raw;
        });
        return field(`${k}${req.includes(k) ? " *" : ""}`, el);
      }));
    }
    function drawSteps() {
      set(stepsBox, st.steps.map((s, i) => {
        const def = tools.find((t) => t.name === s.tool);
        const sel = h("select", { class: "input", onchange: () => { s.tool = sel.value; s.args = {}; drawSteps(); } },
          [...new Set(tools.map((t) => t.agent))].map((ag) => h("optgroup", { label: ag }, tools.filter((t) => t.agent === ag).map((t) => h("option", { value: t.name, selected: t.name === s.tool }, t.name)))));
        if (!def) sel.prepend(h("option", { value: s.tool, selected: true }, `${s.tool} (unavailable)`));
        return h("div", { class: "au-stepedit" }, h("div", { class: "row", style: { gap: "6px" } }, h("b", {}, `${i + 1}.`), sel, def ? pill(def.risk, RISK[def.risk]) : null, h("span", { class: "grow" }),
            i > 0 ? btn("↑", () => { [st.steps[i - 1], st.steps[i]] = [st.steps[i], st.steps[i - 1]]; drawSteps(); }, "sm") : null,
            btn("✕", () => { st.steps.splice(i, 1); drawSteps(); }, "sm")),
          def ? h("div", { class: "muted", style: { fontSize: "12px" } }, def.description) : null, argInputs(s, def));
      }), st.steps.length < 10 ? btn("+ Add step", () => { st.steps.push({ tool: "send_notification", args: {} }); drawSteps(); }, "sm") : null);
    }
    const payload = () => ({ name: name.value, trigger: st.trigger, steps: st.steps });
    async function doCheck() {
      try {
        const r = await post("/api/automations/check", payload());
        set(check, h("div", { class: "col au-check" }, h("div", {}, h("b", {}, "Runs "), r.describe),
          r.risks.map((x, i) => h("div", { class: "row", style: { gap: "6px" } }, pill(x.risk, RISK[x.risk]), h("span", { class: "mono" }, `${i + 1}. ${x.tool}`),
            h("span", { class: "muted", style: { fontSize: "12px" } }, x.risk === "dangerous" ? "asks for your approval every run" : x.risk === "moderate" ? "runs without asking (approval needed if saved from a remote device)" : "runs freely")))));
        return true;
      } catch (e) { set(check, h("div", { class: "db-error" }, e.message)); return false; }
    }
    async function save() {
      if (!await doCheck()) return;
      const r = a ? await tool("automation_update", { id: a.id, ...payload() }) : await tool("automation_create", payload());
      if (r.ok) { toast({ title: a ? "Automation updated" : "Automation created", body: r.result.describe }); set(side); load(); }
    }
    drawTrig(); drawSteps();
    set(side, card(a ? `Edit – ${a.name}` : "New automation", h("div", { class: "col" }, field("Name", name),
      h("b", {}, "When"), trigBox, h("b", {}, "Do"), stepsBox, check,
      h("div", { class: "row", style: { gap: "6px" } }, btn("Check", doCheck, "sm"), btn(a ? "Save changes" : "Create", save, "primary sm"), btn("Cancel", () => set(side), "sm")))));
    if (!tools.length) get("/api/automations/tools").then((t) => { tools = t; drawSteps(); });
  }

  await load();
}

// Automation Studio = visual Workflows (connected steps, conditions, schedules, live runs) + the original simple trigger→steps rules.
export async function automation(root) {
  let tab = sessionStorage.getItem("jarvis_auto_tab") || "workflows", cleanup = null;
  const tabs = h("div", { class: "tabs" }), box = h("div");
  async function mount() {
    cleanup?.(); cleanup = null; set(box);
    sessionStorage.setItem("jarvis_auto_tab", tab);
    set(tabs, [["workflows", "Workflows (visual)"], ["rules", "Simple rules"]].map(([k, l]) => h("button", { class: `tab ${tab === k ? "active" : ""}`, onclick: () => { tab = k; mount(); } }, l)));
    const r = await (tab === "workflows" ? workflowStudio(box) : rules(box));
    cleanup = typeof r === "function" ? r : null;
  }
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Automation Studio"), h("div", { class: "sub" }, "Build workflows of connected steps with conditions and schedules, or keep using simple “when this, do that” rules. Dangerous steps always wait for your approval."))), tabs, box);
  await mount();
  return () => cleanup?.();
}
