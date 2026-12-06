// Database Manager – SQLite databases: tables, data grid (paging, sorting, filtering), structure, SQL console with CSV
// export, approved writes with automatic backup, and restore. Reads use read-only connections; JARVIS's credential
// columns always come back empty and its protected tables can't be changed (enforced by SQLite, see core/dbmanager.py).
import { get, post } from "./api.js";
import { ago, bytes, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const S = { db: null, table: null, tab: "data", offset: 0, order: null, desc: false, col: "", val: "", sql: "", lastResult: null };

async function tool(name, args) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: "Approve it at the computer – a backup is taken before the change.", level: "warning" });
  else if (!r.ok) toast({ title: "Not done", body: r.error || r.message || "", level: "error" });
  return r;
}
const cellView = (v) => v === null ? h("span", { class: "muted" }, "NULL") : typeof v === "string" && v.startsWith("<blob ") ? h("span", { class: "muted" }, v) : String(v);
function grid(cols, rows, { onSort, order, desc } = {}) {
  return h("div", { class: "db-grid" }, h("table", { class: "table" },
    h("tr", {}, cols.map((c) => h("th", { onclick: onSort ? () => onSort(c) : null, style: { cursor: onSort ? "pointer" : "" } }, c, order === c ? (desc ? " ▼" : " ▲") : ""))),
    rows.map((r) => h("tr", {}, r.map((v) => h("td", { class: "mono", title: v === null ? "NULL" : String(v) }, cellView(v)))))));
}
function csv(cols, rows) {
  const q = (v) => v === null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
  const blob = new Blob([[cols.map(q).join(","), ...rows.map((r) => r.map(q).join(","))].join("\n")], { type: "text/csv" });
  const a = h("a", { href: URL.createObjectURL(blob), download: `query-${Date.now()}.csv` }); document.body.append(a); a.click(); a.remove();
}

export async function database(root) {
  const q = new URLSearchParams(location.hash.split("?")[1] || "");
  const dbList = h("div", { class: "db-list" }), tables = h("div", { class: "db-tables" }), main = h("div", { class: "db-main" });
  const tabs = h("div", { class: "tabs" }, [["data", "Data"], ["structure", "Structure"], ["sql", "SQL"], ["backups", "Backups"]].map(([t, l]) =>
    h("button", { "data-t": t, onclick: () => { S.tab = t; drawMain(); } }, l)));
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Database Manager"),
      h("div", { class: "sub" }, "SQLite databases – read-only by default; changes need approval and are backed up first"))),
    h("div", { class: "db" }, h("div", { class: "card db-side" }, h("b", {}, "Databases"), dbList, h("b", { style: { display: "block", marginTop: "10px" } }, "Tables"), tables),
      h("div", { class: "card db-body" }, tabs, main)));
  let schema = null;

  async function loadDbs() {
    set(dbList, h("div", { class: "muted" }, "Looking for databases…"));
    const ds = await get("/api/db/list");
    set(dbList, ds.map((d) => h("div", { class: `db-item ${S.db === d.path ? "active" : ""}`, title: d.path, onclick: () => openDb(d.path) },
      h("div", {}, d.jarvis ? "◎ " : "⛁ ", d.name, d.jarvis ? pill("JARVIS", "ok") : null), h("div", { class: "muted", style: { fontSize: "11px" } }, `${bytes(d.size)} · ${d.path.replace(/^\/home\/[^/]+/, "~").replace(/\/[^/]+$/, "")}`))),
      btn("Open another file…", async () => {
        const v = prompt("Path to an SQLite file:", "~/"); if (v) openDb(v);
      }, "sm"));
  }
  async function openDb(path) {
    try { schema = await get(`/api/db/schema?path=${encodeURIComponent(path)}`); } catch (e) { return toast({ title: "Can't open", body: e.message, level: "error" }); }
    S.db = schema.path; S.table = schema.tables[0]?.name || null; S.offset = 0; S.order = null; S.col = ""; S.val = "";
    loadDbs(); drawTables(); drawMain();
  }
  function drawTables() {
    set(tables, schema.tables.length ? schema.tables.map((t) => h("div", { class: `db-item ${S.table === t.name ? "active" : ""}`, onclick: () => { S.table = t.name; S.offset = 0; S.order = null; S.col = ""; S.val = ""; if (S.tab === "sql" || S.tab === "backups") S.tab = "data"; drawTables(); drawMain(); } },
      h("span", {}, t.type === "view" ? "◇ " : "▦ ", t.name), h("span", { class: "muted", style: { float: "right", fontSize: "11px" } }, t.rows ?? "?", t.protected ? " 🔒" : ""))) : empty("No tables."));
  }
  async function drawMain() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === S.tab));
    if (!schema) return set(main, empty("Choose a database on the left."));
    const note = schema.jarvis ? h("div", { class: "muted db-note" }, `JARVIS's own database: credential columns (${schema.sensitive_columns.join(", ")}) always read as NULL; 🔒 tables can't be changed here.`) : null;
    if (S.tab === "data") {
      if (!S.table) return set(main, note, empty("No table selected."));
      const t = schema.tables.find((x) => x.name === S.table);
      const colSel = h("select", { class: "input", style: { width: "auto" } }, h("option", { value: "" }, "Filter column…"), t.columns.map((c) => h("option", { value: c.name, selected: S.col === c.name }, c.name)));
      const valIn = h("input", { class: "input", placeholder: "contains…", value: S.val, style: { width: "200px" } });
      const apply = () => { S.col = colSel.value; S.val = valIn.value; S.offset = 0; drawMain(); };
      valIn.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(); });
      let r;
      try { r = await get(`/api/db/rows?${new URLSearchParams({ path: S.db, table: S.table, offset: S.offset, limit: 100, ...(S.order ? { order: S.order, desc: S.desc } : {}), ...(S.col && S.val ? { col: S.col, val: S.val } : {}) })}`); }
      catch (e) { return set(main, note, empty(e.message)); }
      set(main, note, h("div", { class: "row wrap", style: { gap: "6px", margin: "6px 0" } }, colSel, valIn, btn("Filter", apply, "sm"), S.val ? btn("Clear", () => { S.col = ""; S.val = ""; drawMain(); }, "sm") : null,
          h("span", { class: "grow" }), h("span", { class: "muted" }, `rows ${r.rows.length ? S.offset + 1 : 0}–${S.offset + r.rows.length}${r.total != null ? ` of ${r.total}` : ""}`),
          btn("◀", () => { S.offset = Math.max(0, S.offset - 100); drawMain(); }, "sm"), btn("▶", () => { if (r.rows.length === 100) { S.offset += 100; drawMain(); } }, "sm")),
        r.rows.length ? grid(r.columns, r.rows, { order: S.order, desc: S.desc, onSort: (c) => { S.desc = S.order === c ? !S.desc : false; S.order = c; drawMain(); } }) : empty("No rows."));
    } else if (S.tab === "structure") {
      const t = schema.tables.find((x) => x.name === S.table);
      set(main, note, t ? [card(`${t.type} ${t.name}`, h("table", { class: "table" }, h("tr", {}, ["Column", "Type", "Primary key", "Not null", "Default"].map((x) => h("th", {}, x))),
        t.columns.map((c) => h("tr", {}, h("td", { class: "mono" }, c.name), h("td", {}, c.type || "–"), h("td", {}, c.pk ? "✓" : ""), h("td", {}, c.notnull ? "✓" : ""), h("td", { class: "mono muted" }, c.default ?? "")))),
        `${t.rows ?? "?"} rows${t.protected ? " · protected" : ""}`),
        h("div", { style: { height: "10px" } }), card("Definition", h("pre", { class: "out" }, t.sql || "(none)"), t.indexes.length ? `indexes: ${t.indexes.join(", ")}` : "")] : empty("No table selected."));
    } else if (S.tab === "sql") {
      const ta = h("textarea", { class: "input mono db-sql", rows: 6, placeholder: "SELECT * FROM … LIMIT 50", value: S.sql || (S.table ? `SELECT * FROM "${S.table}" LIMIT 50` : "") });
      ta.value = S.sql || (S.table ? `SELECT * FROM "${S.table}" LIMIT 50` : "");
      const out = h("div");
      const showResult = (r) => { S.lastResult = r; set(out, h("div", { class: "row", style: { gap: "8px", margin: "6px 0" } }, h("span", { class: "muted" }, `${r.rows.length} row${r.rows.length === 1 ? "" : "s"}${r.truncated ? " (more not shown)" : ""} · ${r.ms} ms`),
        r.columns.length ? btn("Export CSV", () => csv(r.columns, r.rows), "sm") : null), r.columns.length ? grid(r.columns, r.rows) : empty("Statement ran; no rows returned.")); };
      const run = async () => {
        S.sql = ta.value; set(out, h("div", { class: "muted" }, "Running…"));
        const r = await post("/api/tools/execute", { tool: "db_query", args: { path: S.db, sql: ta.value, limit: 1000 } });
        if (r.ok) showResult(r.result); else set(out, h("div", { class: "db-error" }, r.error || r.message));
      };
      const write = async () => {
        S.sql = ta.value;
        if (!await modal("Run as a change?", h("div", { class: "col" }, h("pre", { class: "out" }, ta.value), h("div", {}, "A full backup of the database is taken first; you can restore it from Backups."),
          schema.jarvis ? h("div", { class: "muted" }, "JARVIS's database: only personal-data tables can be changed.") : null), [{ label: "Request approval & run", class: "danger" }])) return;
        const r = await tool("db_write", { path: S.db, sql: ta.value });
        if (r.ok) { toast({ title: `${r.result.changed_rows} row(s) changed`, body: `Backup: ${r.result.backup.split("/").pop()}` }); openDb(S.db); }
      };
      ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); run(); } });
      set(main, note, ta, h("div", { class: "row", style: { gap: "6px", margin: "6px 0" } }, btn("Run query (Ctrl+Enter)", run, "primary sm"), btn("Run as change…", write, "sm danger"),
        h("span", { class: "muted", style: { fontSize: "12px" } }, "Queries are read-only, one statement, max 1000 rows / 10 s.")), out);
      if (S.lastResult) showResult(S.lastResult);
    } else {
      const r = await post("/api/tools/execute", { tool: "db_backups", args: { path: S.db } });
      const list = r.ok ? r.result : [];
      set(main, note, card("Backups of this database", list.length ? h("table", { class: "table" }, h("tr", {}, ["Taken", "File", "Size", ""].map((x) => h("th", {}, x))),
        list.map((b) => h("tr", {}, h("td", {}, ago(b.ts)), h("td", { class: "mono" }, b.file.split("/").pop()), h("td", {}, bytes(b.size)),
          h("td", {}, schema.jarvis ? h("span", { class: "muted" }, "restore manually") : btn("Restore", async () => {
            if (!await modal("Restore this backup?", h("div", {}, `${schema.path} will be replaced by the backup from ${ago(b.ts)}. Its current state is backed up first.`), [{ label: "Request approval & restore", class: "danger" }])) return;
            const x = await tool("db_restore", { backup: b.file }); if (x.ok) { toast({ title: "Restored" }); openDb(S.db); }
          }, "sm"))))) : empty("No backups yet – one is taken automatically before every change.")));
    }
  }
  await loadDbs();
  if (q.get("path")) openDb(q.get("path"));
  else if (S.db) openDb(S.db);
  else drawMain();
}
