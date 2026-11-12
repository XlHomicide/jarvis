// Shared helpers for views: run a tool from a button with busy state and feedback.
import { tool } from "../api.js";
import { h, clear, icon } from "../util.js";
import { toast } from "../ui/overlays.js";

export async function runTool(btn, name, args = {}, { quiet = false, okMsg } = {}) {
  const original = btn ? [...btn.childNodes] : null;
  if (btn) { btn.disabled = true; clear(btn, h("span", { class: "spin" }), original.map((n) => n.textContent).join("").trim() || "…"); }
  try {
    const r = await tool(name, args);
    if (!quiet) {
      if (r.ok) toast(okMsg || r.summary || "Done", r.verified === false ? "Result could not be verified." : "", r.verified === false ? "warning" : "success");
      else toast("Failed", r.error || "The action did not succeed.", "error");
    }
    return r;
  } catch (e) {
    toast(e.status === 403 ? "Not permitted" : "Error", e.message, "error");
    return { ok: false, error: e.message };
  } finally {
    if (btn) { btn.disabled = false; clear(btn, original); }
  }
}

export function section(title, body, { actions = [], cls = "", sub = "" } = {}) {
  return h("section", { class: `panel ${cls}` },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, title, sub ? h("small", {}, sub) : null), h("span", { class: "grow" }), ...actions),
    h("div", { class: "panel-body" }, body));
}

export function viewHead(title, sub, ...actions) {
  return h("div", { class: "view-head" }, h("div", {}, h("div", { class: "view-title" }, title), sub ? h("div", { class: "view-sub" }, sub) : null),
    h("span", { class: "grow" }), ...actions);
}

export function btn(label, onclick, { cls = "", ic = null, title = "" } = {}) {
  return h("button", { class: `btn ${cls}`, onclick, title }, ic ? icon(ic) : null, label);
}

export function resultBox(r) {
  if (!r) return h("div");
  const box = h("div", { class: `callout ${r.ok ? "" : "err"}`, style: { marginTop: "10px" } });
  box.append(h("div", { style: { fontWeight: 600, color: r.ok ? "var(--text)" : "var(--danger)" } }, r.ok ? (r.summary || "Done") : (r.error || "Failed")));
  if (r.data !== undefined && r.data !== null) {
    box.append(h("details", {}, h("summary", { style: { cursor: "pointer", fontSize: "12px", marginTop: "6px", color: "var(--accent)" } }, "Details"),
      h("pre", { class: "code" }, typeof r.data === "string" ? r.data : JSON.stringify(r.data, null, 2))));
  }
  return box;
}
