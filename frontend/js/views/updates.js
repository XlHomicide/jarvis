// Update centre: version, update check, self-improvement proposals, rollback, backups.
import { get, post, del } from "../api.js";
import { h, clear, tag, stateClass, empty, loading, time, bytes, diffView } from "../util.js";
import { confirmDialog, toast } from "../ui/overlays.js";
import { runTool, section, viewHead, btn, resultBox } from "./common.js";

export function render(container) {
  const version = h("div", {}, loading());
  const proposals = h("div");
  const detail = h("div");
  const backups = h("div");
  const review = h("div");

  container.append(viewHead("Update centre", "Self-improvement, version control, rollback and backups — every change is recoverable",
    btn("Check for updates", async (e) => { const r = await runTool(e.currentTarget, "check_for_updates", {}, { quiet: true }); clear(review, resultBox(r)); }, { ic: "refresh" }),
    btn("Run self-review", async (e) => {
      clear(review, loading("Running static analysis, duplicate detection and the regression suite…"));
      const r = await runTool(e.currentTarget, "self_review", {}, { quiet: true });
      clear(review, resultBox(r), h("div", { class: "faint", style: { fontSize: "12px", marginTop: "6px" } }, "For AI-proposed patches, ask JARVIS: “review your own code and identify improvements”."));
    }, { cls: "primary" })),
  h("div", { class: "grid cols-3" }, section("Version", version), section("Self-review & checks", review, { cls: "span-2" })),
  h("div", { class: "grid cols-2", style: { marginTop: "14px" } }, section("Proposed & applied updates", proposals), section("Change preview", detail)),
  h("div", { style: { marginTop: "14px" } }, section("Data backups", backups, { actions: [btn("Create backup", async (e) => { await runTool(e.currentTarget, "create_backup", { label: "manual" }); loadBackups(); }, { cls: "sm primary" })] })));
  clear(review, h("div", { class: "faint" }, "Run a self-review to check JARVIS' own code and tests."));
  clear(detail, empty("Select an update to preview its diff."));

  async function load() {
    try {
      const d = await get("/api/updates");
      const v = d.version;
      clear(version, h("dl", { class: "kv" }, ...[["Version", v.version], ["Git", v.describe || "—"], ["Branch", v.branch || "—"], ["Last commit", v.last_commit || "—"], ["Local changes", v.local_changes ?? "—"], ["Python", v.python]].flatMap(([k, x]) => [h("dt", {}, k), h("dd", {}, String(x))])));
      clear(proposals, d.updates.length ? d.updates.map((u) => h("div", { class: "task-card", style: { cursor: "pointer" }, onclick: () => show(u.id) },
        h("div", { class: "head" }, h("span", { class: "title" }, u.title), u.critical ? tag("critical", "err") : null, tag(u.status, stateClass(u.status))),
        h("div", { class: "stage" }, h("span", {}, u.files.join(", ")), h("span", {}, time(u.created_at))))) : empty("No proposals yet."));
    } catch (e) { clear(version, empty(e.message)); }
  }
  async function show(id) {
    const u = await get(`/api/updates/${id}`);
    const out = h("div");
    clear(detail, h("div", { class: "md" }, h("h3", {}, u.title), h("p", {}, u.description || "")),
      h("div", { class: "btn-row", style: { margin: "8px 0" } }, tag(u.status, stateClass(u.status)), u.critical ? tag("critical runtime", "err") : tag("non-critical"), tag(`by ${u.author || "?"}`)),
      ["proposed", "failed", "rolled_back"].includes(u.status) ? h("div", { class: "btn-row" },
        btn("Apply (backup → test → auto-rollback)", async (e) => { const r = await runTool(e.currentTarget, "apply_update", { update_id: id }, { quiet: true }); clear(out, resultBox(r)); load(); }, { cls: "primary" }),
        u.status === "proposed" ? btn("Reject", async () => { await post(`/api/updates/${id}/reject`); load(); show(id); }) : null) : null,
      u.status === "applied" ? btn("Roll back", async (e) => { const r = await runTool(e.currentTarget, "rollback_update", { update_id: id }, { quiet: true }); clear(out, resultBox(r)); load(); }, { cls: "danger" }) : null,
      out, diffView(u.diff), u.test_output ? h("details", {}, h("summary", { style: { cursor: "pointer", color: "var(--accent)" } }, "Apply log / test output"), h("pre", { class: "code" }, u.test_output)) : null);
  }
  async function loadBackups() {
    try {
      const rows = await get("/api/backups");
      clear(backups, rows.length ? h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Backup", "Kind", "Size", "Created", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((b) => h("tr", {}, h("td", { class: "mono", style: { fontSize: "11.5px" } }, b.name), h("td", {}, tag(b.kind)), h("td", { class: "num" }, bytes(b.size)), h("td", { class: "dim" }, time(b.created)),
          h("td", {}, h("div", { class: "btn-row" },
            h("button", { class: "btn sm ghost", onclick: async () => { const r = await post(`/api/backups/${encodeURIComponent(b.name)}/validate`); toast(r.valid ? "Backup valid" : "Backup INVALID", (r.problems || []).join("; "), r.valid ? "success" : "error"); } }, "Validate"),
            h("button", { class: "btn sm ghost", onclick: async (e) => { const r = await runTool(e.currentTarget, "restore_backup", { name: b.name }); if (r.ok) toast("Restored", "Restart JARVIS to reload everything.", "warning", true); } }, "Restore"),
            h("button", { class: "btn sm ghost", onclick: async () => { if (await confirmDialog({ title: "Delete backup", body: b.name, confirmText: "Delete", danger: true })) { await del(`/api/backups/${encodeURIComponent(b.name)}`); loadBackups(); } } }, "Delete"))))))) : empty("No backups yet."));
    } catch (e) { clear(backups, empty(e.message)); }
  }
  load(); loadBackups();
}
