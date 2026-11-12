// Developer mode: project registry, whole-project understanding, analysis, tests, git.
import { get, del } from "../api.js";
import { h, clear, tag, loading, empty, ago, md } from "../util.js";
import { confirmDialog, promptDialog } from "../ui/overlays.js";
import { runTool, section, viewHead, btn, resultBox } from "./common.js";

export function render(container) {
  const list = h("div", {}, loading());
  const detail = h("div", {}, h("div", { class: "empty" }, "Select a project."));
  let current = null;

  container.append(viewHead("Projects", "Developer mode — JARVIS understands whole projects, not isolated files",
    btn("Discover", async (e) => discover(e.currentTarget), { ic: "search" }),
    btn("Register project", async () => {
      const path = await promptDialog({ title: "Register project", label: "Project directory", placeholder: "~/projects/omnix" });
      if (!path) return;
      const name = await promptDialog({ title: "Register project", label: "Name", value: path.replace(/\/+$/, "").split("/").pop() });
      if (!name) return;
      const r = await runTool(null, "register_project", { name, path });
      if (r.ok) load(name);
    }, { ic: "plus", cls: "primary" })),
  h("div", { class: "grid", style: { gridTemplateColumns: "minmax(220px, 300px) minmax(0, 1fr)" } }, section("Registered", list), detail));

  async function load(select) {
    try {
      const rows = await get("/api/projects");
      clear(list, rows.length ? rows.map((p) => h("div", { class: "mini-list" }, h("div", { class: "row", style: { cursor: "pointer" }, onclick: () => open(p.name) },
        h("span", { class: `dot ${p.exists ? "ok" : "err"}` }), h("span", { class: "name" }, p.name), h("span", { class: "faint", style: { fontSize: "11px" } }, (p.kind || "").split(",")[0])))) : empty("No projects yet."));
      if (select) open(select); else if (!current && rows[0]) open(rows[0].name);
    } catch (e) { clear(list, empty(e.message)); }
  }

  async function open(name) {
    current = name;
    clear(detail, loading());
    let ov;
    try { ov = await get(`/api/projects/${encodeURIComponent(name)}`); } catch (e) { clear(detail, empty(e.message)); return; }
    const p = ov.project;
    const out = h("div");
    const run = (label, toolName, args, render) => h("button", { class: "btn sm", onclick: async (e) => {
      clear(out, loading(`${label}…`));
      const r = await runTool(e.currentTarget, toolName, { project: p.name, ...args }, { quiet: true });
      clear(out, render && r.ok ? render(r) : resultBox(r));
    } }, label);
    const g = ov.git || {};
    clear(detail, h("div", { class: "grid" },
      section(p.name, h("div", {},
        h("div", { class: "kv" }, ...[["Path", h("span", { class: "mono" }, p.path)], ["Type", p.kind], ["Files", `${ov.file_count} (${ov.total_lines} lines)`],
          ["Indexed", p.indexed_at ? ago(p.indexed_at) : "no"], ["Git", g.git ? `${g.branch}${g.dirty ? ` · ${g.changes.length} uncommitted change(s)` : " · clean"}` : "not a repository"],
          ["Entry point", p.meta?.entrypoint || "—"], ["Virtualenv", p.meta?.venv || "none"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        h("div", { class: "btn-row", style: { marginTop: "12px" } },
          run("Re-index", "index_project", {}),
          run("Syntax check", "syntax_check", {}, (r) => h("div", {}, h("div", { class: `callout ${r.data.errors.length ? "err" : ""}` }, r.summary),
            r.data.errors.length ? h("table", { class: "data" }, h("tbody", {}, r.data.errors.map((x) => h("tr", {}, h("td", { class: "mono" }, `${x.file}:${x.line ?? ""}`), h("td", {}, x.error))))) : null)),
          run("Static analysis", "static_analysis", {}, (r) => h("div", {}, h("div", { class: "callout" }, r.summary),
            h("div", { class: "table-wrap", style: { maxHeight: "360px" } }, h("table", { class: "data" }, h("tbody", {}, r.data.issues.map((x) => h("tr", {}, h("td", { class: "mono" }, `${x.file}:${x.line}`), h("td", {}, x.code ? tag(x.code) : null, " ", x.message)))))))),
          run("Dependencies", "dependency_report", {}, (r) => h("div", {}, h("div", { class: "callout" }, r.summary),
            h("div", { class: "kv", style: { marginTop: "8px" } }, h("dt", {}, "Undeclared"), h("dd", {}, r.data.imported_but_not_declared.map((x) => `${x.module} (${x.suggested_package})`).join(", ") || "none"),
              h("dt", {}, "Unused"), h("dd", {}, r.data.declared_but_not_imported.join(", ") || "none"),
              h("dt", {}, "Not installed"), h("dd", {}, (r.data.not_installed_in_venv || []).join(", ") || (r.data.venv ? "none" : "no venv"))))),
          run("Duplicates", "find_duplicate_code", {}, (r) => h("div", {}, h("div", { class: "callout" }, r.summary),
            Object.keys(r.data.duplicate_discord_commands).length ? h("table", { class: "data" }, h("tbody", {}, Object.entries(r.data.duplicate_discord_commands).map(([k, v]) => h("tr", {}, h("td", { class: "mono" }, k), h("td", {}, v.map((x) => `${x.file}:${x.line}`).join(", ")))))) : null,
            h("details", {}, h("summary", { style: { cursor: "pointer", color: "var(--accent)" } }, "Functions defined in several files"), h("pre", { class: "code" }, JSON.stringify(r.data.functions_defined_in_multiple_files, null, 2))))),
          run("Run tests", "run_tests", {}, (r) => h("div", {}, h("div", { class: `callout ${r.ok ? "" : "err"}` }, r.summary || r.error), h("pre", { class: "code" }, r.data?.output_tail || ""))),
          run("Git checkpoint", "git_checkpoint", { label: "manual" }),
          run("Backup", "backup_project", {}),
          run("Changelog", "generate_changelog", {}, (r) => h("div", { class: "md", html: md(r.data.markdown || "_No commits._") })),
          h("button", { class: "btn sm", onclick: (e) => runTool(e.currentTarget, "open_project", { project: p.name, with_app: "editor" }) }, "Open in editor"),
          h("button", { class: "btn sm", onclick: (e) => runTool(e.currentTarget, "open_project", { project: p.name, with_app: "file_manager" }) }, "Open folder"),
          h("button", { class: "btn sm", onclick: (e) => runTool(e.currentTarget, "open_project", { project: p.name, with_app: "terminal" }) }, "Terminal here"),
          h("button", { class: "btn sm ghost", onclick: async () => { if (await confirmDialog({ title: "Unregister project", body: `Remove ${p.name} from the registry? Files are not touched.`, confirmText: "Unregister" })) { await del(`/api/projects/${encodeURIComponent(p.name)}`); current = null; load(); } } }, "Unregister")),
        out)),
      h("div", { class: "grid cols-2" },
        section("Structure", h("pre", { class: "code", style: { maxHeight: "380px" } }, (ov.tree || []).join("\n") || "(empty)")),
        section("Recent commits & changes", h("div", {}, g.git ? [h("pre", { class: "code" }, (g.recent_commits || []).join("\n") || "no commits"), g.changes?.length ? h("pre", { class: "code" }, g.changes.join("\n")) : null] : empty("Not a git repository.")))),
      ov.readme_excerpt ? section("README", h("div", { class: "md", html: md(ov.readme_excerpt) })) : null));
  }

  async function discover(button) {
    const r = await runTool(button, "discover_projects", {}, { quiet: true });
    if (!r.ok) return;
    const rows = r.data;
    const ov = h("div", { class: "overlay", onclick: (e) => { if (e.target === ov) ov.remove(); } }, h("section", { class: "panel modal", style: { width: "min(900px, 100%)" } },
      h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, `Discovered projects (${rows.length})`), h("span", { class: "grow" }), h("button", { class: "btn sm ghost", onclick: () => ov.remove() }, "Close")),
      h("div", { class: "panel-body" }, rows.length ? h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Name", "Path", "Type", ""].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((p) => h("tr", {}, h("td", {}, p.name), h("td", { class: "mono", style: { fontSize: "11px" } }, p.path), h("td", {}, p.kind),
          h("td", {}, p.registered ? tag("registered", "ok") : h("button", { class: "btn sm primary", onclick: async (e) => { const res = await runTool(e.currentTarget, "register_project", { name: p.name, path: p.path }); if (res.ok) { e.target.replaceWith(tag("registered", "ok")); load(); } } }, "Register")))))) : empty("No projects found."))));
    document.body.append(ov);
  }

  load();
}
