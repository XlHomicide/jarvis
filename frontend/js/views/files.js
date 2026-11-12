// Files & storage: browser, usage analysis, duplicate project versions, cleanup proposals.
import { get } from "../api.js";
import { h, clear, bytes, tag, loading, empty, time, icon } from "../util.js";
import { toast } from "../ui/overlays.js";
import { runTool, section, viewHead, btn, resultBox } from "./common.js";

export function render(container) {
  const browser = h("div", {}, loading());
  const analysis = h("div", {}, h("div", { class: "faint" }, "Choose an analysis. Nothing is ever deleted without your explicit approval."));
  const reports = h("div");
  let cwd = "~";
  let showHidden = false;

  container.append(viewHead("Files & storage", "Browse, analyse storage and review cleanup proposals"),
    h("div", { class: "grid cols-2" }, section("Browser", browser, { actions: [
      h("label", { class: "inline-check", style: { fontSize: "12px" } }, h("input", { type: "checkbox", onchange: (e) => { showHidden = e.target.checked; browse(cwd); } }), "hidden"),
      btn("", () => browse(cwd), { cls: "sm ghost", ic: "refresh" })] }),
    section("Storage analysis", h("div", {},
      h("div", { class: "btn-row" },
        btn("What's using space?", (e) => analyse(e.currentTarget, "directory_sizes", { path: cwd, depth: 1 })),
        btn("Large files", (e) => analyse(e.currentTarget, "find_large_files", { root: cwd, min_size_mb: 100 })),
        btn("Duplicate files", (e) => analyse(e.currentTarget, "find_duplicate_files", { root: cwd, min_size_mb: 5 })),
        btn("Duplicate project versions", (e) => analyse(e.currentTarget, "find_project_versions", {})),
        btn("Organise Downloads", (e) => organise(e.currentTarget)),
        btn("Cleanup proposal", (e) => cleanup(e.currentTarget), { cls: "primary" })),
      h("div", { class: "faint", style: { fontSize: "12px", margin: "6px 0" } }, "Analyses run on the folder open in the browser."),
      analysis))),
    h("div", { style: { marginTop: "14px" } }, section("Cleanup reports", reports)));

  async function browse(path) {
    try {
      const d = await get(`/api/files/list?path=${encodeURIComponent(path)}&hidden=${showHidden}`);
      cwd = d.path;
      const parts = d.path.split("/").filter(Boolean);
      const crumbs = h("div", { class: "crumbs" }, h("button", { onclick: () => browse("/") }, "/"),
        parts.map((p, i) => [h("button", { onclick: () => browse("/" + parts.slice(0, i + 1).join("/")) }, p), "/"]));
      clear(browser, crumbs, h("div", { class: "table-wrap", style: { maxHeight: "460px", marginTop: "8px" } }, h("table", { class: "data" },
        h("tbody", {}, d.path !== "/" ? h("tr", { class: "file-row", onclick: () => browse(d.parent) }, h("td", {}, icon("up"), " .."), h("td"), h("td")) : null,
          d.entries.map((e) => h("tr", { class: "file-row", ondblclick: () => e.dir ? browse(e.path) : openPath(e.path), onclick: () => e.dir && browse(e.path) },
            h("td", {}, icon(e.dir ? "folder" : "file"), " ", e.name), h("td", { class: "num dim" }, e.dir ? "" : bytes(e.size)),
            h("td", {}, h("button", { class: "btn sm ghost", onclick: (ev) => { ev.stopPropagation(); openPath(e.path); } }, "Open"))))))),
      d.truncated ? h("div", { class: "faint" }, `Showing ${d.entries.length} of ${d.total}`) : null);
    } catch (e) { toast("Cannot open folder", e.message, "error"); }
  }
  const openPath = (p) => runTool(null, "open_path", { target: p });

  async function analyse(button, name, args) {
    clear(analysis, loading("Analysing… this can take a while on large folders"));
    const r = await runTool(button, name, args, { quiet: true });
    if (!r.ok) { clear(analysis, resultBox(r)); return; }
    const d = r.data;
    if (name === "directory_sizes") {
      clear(analysis, h("div", { class: "callout" }, r.summary), d.entries.map((e) => h("div", { class: "disk" },
        h("div", { class: "top" }, h("span", { class: "path", style: { cursor: "pointer" }, onclick: () => browse(e.path) }, e.path), h("span", { class: "mono dim" }, `${e.size_human} · ${e.percent}%`)),
        h("div", { class: "bar" }, h("i", { style: { width: `${e.percent}%` } })))));
    } else if (name === "find_large_files") {
      clear(analysis, h("div", { class: "callout" }, r.summary), table(["File", "Size", "Modified"], d.files.map((f) => [h("span", { class: "mono", style: { fontSize: "11px" } }, f.path), f.size_human, f.modified])));
    } else if (name === "find_duplicate_files") {
      clear(analysis, h("div", { class: "callout" }, r.summary), d.groups.slice(0, 40).map((g) => h("div", { style: { marginBottom: "8px" } }, h("div", {}, tag(g.size_human), " ", `${g.files.length} copies · ${g.reclaimable_human} reclaimable`),
        h("pre", { class: "code", style: { maxHeight: "120px" } }, g.files.join("\n")))));
    } else if (name === "find_project_versions") {
      clear(analysis, h("div", { class: "callout" }, r.summary), d.groups.map((g) => h("div", { style: { marginBottom: "10px" } }, h("div", { class: "panel-title" }, `${g.name} — ${g.total_human}`),
        table(["Copy", "Size", "Modified", "Git", "In use"], g.versions.map((v) => [h("span", { class: "mono", style: { fontSize: "11px" } }, v.path), v.size_human, v.modified, v.git_last_commit || "—",
          v.in_use ? tag("in use", "warn") : tag("no")])))));
    }
  }

  async function organise(button) {
    const r = await runTool(button, "plan_organize_folder", { folder: "~/Downloads" }, { quiet: true });
    if (!r.ok) { clear(analysis, resultBox(r)); return; }
    clear(analysis, h("div", { class: "callout" }, r.summary), table(["File", "→ Folder"], r.data.moves.slice(0, 100).map((m) => [m.from.split("/").pop(), m.category])),
      h("div", { class: "btn-row", style: { marginTop: "8px" } }, btn("Apply organisation", async (e) => { await runTool(e.currentTarget, "apply_organize_folder", { folder: "~/Downloads" }); browse("~/Downloads"); }, { cls: "primary" })));
  }

  async function cleanup(button) {
    clear(analysis, loading("Building cleanup proposal (old backups, duplicate versions, large old files, duplicates, caches)…"));
    const r = await runTool(button, "storage_report", { roots: [cwd] }, { quiet: true });
    if (!r.ok) { clear(analysis, resultBox(r)); return; }
    clear(analysis, h("div", { class: "callout" }, r.summary));
    loadReports(r.data.report_id);
  }

  async function loadReports(openId) {
    try {
      const rows = await get("/api/files/cleanup-reports");
      clear(reports, rows.length ? h("div", { class: "btn-row" }, rows.slice(0, 8).map((rp) => h("button", { class: "btn sm", onclick: () => showReport(rp.id) },
        `${time(rp.created_at)} · ${rp.summary?.items ?? "?"} items · ${rp.status}`))) : empty("No cleanup reports yet."));
      if (openId) showReport(openId);
    } catch (e) { clear(reports, empty(e.message)); }
  }

  async function showReport(id) {
    const rp = await get(`/api/files/cleanup-reports/${id}`);
    const checks = new Map();
    const totalSel = h("span", { class: "mono" }, "0 B");
    const recompute = () => { let t = 0; for (const [, c] of checks) if (c.cb.checked) t += c.item.size; totalSel.textContent = bytes(t); };
    const rows = (rp.items || []).map((it) => {
      const cb = h("input", { type: "checkbox", disabled: it.protected, onchange: recompute });
      if (it.proposed_action === "trash" && !it.protected && !it.in_use) cb.checked = true;
      checks.set(it.id, { cb, item: it });
      return h("tr", {}, h("td", {}, cb), h("td", { class: "mono", style: { fontSize: "11px", wordBreak: "break-all" } }, it.path), h("td", { class: "num" }, it.size_human), h("td", {}, it.modified),
        h("td", { class: "dim", style: { fontSize: "12px" } }, it.reason), h("td", {}, it.in_use ? tag("in use", "warn") : (it.protected ? tag("protected", "err") : tag("no"))),
        h("td", {}, tag(it.proposed_action, it.proposed_action === "trash" ? "info" : it.proposed_action === "keep" ? "ok" : "warn")));
    });
    recompute();
    const resultEl = h("div");
    clear(reports, h("div", { class: "btn-row", style: { marginBottom: "8px" } }, btn("← Reports", () => loadReports()), tag(rp.status), h("span", { class: "dim" }, `Created ${time(rp.created_at)}`)),
      rp.result ? h("div", { class: "callout" }, h("b", {}, "Applied: "), `${rp.result.succeeded} succeeded, ${rp.result.failed} failed. `, Object.entries(rp.result.free_space_change || {}).map(([m, v]) => `${m}: ${v.human} freed. `), rp.result.note) : null,
      h("div", { class: "table-wrap", style: { maxHeight: "480px" } }, h("table", { class: "data" },
        h("thead", {}, h("tr", {}, ["", "Path", "Size", "Modified", "Reason", "In use", "Proposed"].map((x) => h("th", {}, x)))), h("tbody", {}, rows))),
      rp.status === "proposed" ? h("div", { class: "btn-row", style: { marginTop: "10px" } }, h("span", {}, "Selected: ", totalSel),
        btn("Move selected to Trash", (e) => apply(e.currentTarget, "trash")), btn("Delete selected permanently", (e) => apply(e.currentTarget, "delete"), { cls: "danger" })) : null, resultEl);

    async function apply(button, mode) {
      const ids = [...checks.values()].filter((c) => c.cb.checked).map((c) => c.item.id);
      if (!ids.length) { toast("Nothing selected", "", "warning"); return; }
      const r = await runTool(button, "apply_cleanup", { report_id: id, item_ids: ids, mode }, { quiet: true });
      clear(resultEl, resultBox(r));
      if (r.ok || r.data) showReport(id);
    }
  }

  function table(headers, rows) {
    return h("div", { class: "table-wrap", style: { maxHeight: "420px" } }, h("table", { class: "data" }, h("thead", {}, h("tr", {}, headers.map((x) => h("th", {}, x)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
  }

  browse("~");
  loadReports();
}
