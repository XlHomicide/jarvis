// Memory: search, edit, pin, delete, export/import.
import { get, post, patch, del, api } from "../api.js";
import { h, clear, tag, empty, ago, debounce } from "../util.js";
import { confirmDialog, toast } from "../ui/overlays.js";
import { section, viewHead, btn } from "./common.js";

const KINDS = ["", "fact", "preference", "project", "decision", "command", "error_resolution", "location", "bot", "task", "episodic", "note"];

export function render(container) {
  const q = h("input", { type: "search", placeholder: "Search memories…" });
  const kind = h("select", { style: { width: "auto" } }, KINDS.map((k) => h("option", { value: k }, k || "all kinds")));
  const list = h("div");
  const stats = h("span", { class: "dim" });
  const fileIn = h("input", { type: "file", accept: "application/json", class: "hidden", onchange: importFile });

  container.append(viewHead("Memory", "What JARVIS remembers between sessions. Secrets are never stored here.",
    btn("Add memory", addMemory, { ic: "plus", cls: "primary" }),
    btn("Export", async () => {
      const res = await api("GET", "/api/memory/export", undefined, { raw: true });
      const url = URL.createObjectURL(await res.blob());
      h("a", { href: url, download: "jarvis-memory.json" }).click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    }), btn("Import", () => fileIn.click()), fileIn),
  section("Memories", h("div", {}, h("div", { class: "btn-row", style: { marginBottom: "10px" } }, h("div", { style: { flex: "1", minWidth: "200px" } }, q), kind, stats), list)));

  async function load() {
    try {
      const d = await get(`/api/memory?q=${encodeURIComponent(q.value)}&kind=${kind.value}&limit=300`);
      stats.textContent = `${d.stats.total} total`;
      clear(list, d.items.length ? h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["", "Memory", "Kind", "Project", "Updated", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, d.items.map((m) => h("tr", {},
          h("td", {}, h("button", { class: "btn sm ghost", title: m.pinned ? "Unpin" : "Pin (always in context)", onclick: async () => { await patch(`/api/memory/${m.id}`, { pinned: !m.pinned }); load(); } }, m.pinned ? "★" : "☆")),
          h("td", {}, m.content), h("td", {}, tag(m.kind)), h("td", {}, m.project || "—"), h("td", { class: "dim" }, ago(m.updated_at)),
          h("td", {}, h("div", { class: "btn-row" },
            h("button", { class: "btn sm ghost", onclick: () => edit(m) }, "Edit"),
            h("button", { class: "btn sm ghost", onclick: async () => { if (await confirmDialog({ title: "Delete memory", body: m.content, confirmText: "Delete", danger: true })) { await del(`/api/memory/${m.id}`); load(); } } }, "Delete"))))))) : empty("No memories match."));
    } catch (e) { clear(list, empty(e.message)); }
  }

  function form(m = {}, onSave) {
    const content = h("textarea", { style: { fontFamily: "var(--font-body)", minHeight: "90px" } }, m.content || "");
    const k = h("select", {}, KINDS.slice(1).map((x) => h("option", { value: x, selected: x === (m.kind || "fact") }, x)));
    const proj = h("input", { type: "text", value: m.project || "" });
    const imp = h("input", { type: "number", min: "1", max: "5", value: m.importance || 3 });
    const ov = h("div", { class: "overlay" }, h("section", { class: "panel modal" },
      h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, m.id ? "Edit memory" : "Add memory")),
      h("div", { class: "panel-body" }, h("label", { class: "field" }, h("span", {}, "Content"), content),
        h("div", { class: "form-grid", style: { marginTop: "10px" } }, h("label", { class: "field" }, h("span", {}, "Kind"), k), h("label", { class: "field" }, h("span", {}, "Project"), proj), h("label", { class: "field" }, h("span", {}, "Importance (1–5)"), imp))),
      h("div", { class: "modal-foot" }, h("button", { class: "btn ghost", onclick: () => ov.remove() }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => {
          try { await onSave({ content: content.value, kind: k.value, project: proj.value, importance: +imp.value }); ov.remove(); load(); }
          catch (e) { toast("Not saved", e.message, "error"); }
        } }, "Save"))));
    document.body.append(ov);
    content.focus();
  }
  function addMemory() { form({}, (v) => post("/api/memory", v)); }
  function edit(m) { form(m, (v) => patch(`/api/memory/${m.id}`, v)); }
  async function importFile() {
    const f = fileIn.files[0];
    if (!f) return;
    try { const r = await post("/api/memory/import", JSON.parse(await f.text())); toast("Imported", `${r.added} added, ${r.skipped} skipped`, "success"); load(); }
    catch (e) { toast("Import failed", e.message, "error"); }
  }
  q.addEventListener("input", debounce(load, 250));
  kind.addEventListener("change", load);
  load();
}
