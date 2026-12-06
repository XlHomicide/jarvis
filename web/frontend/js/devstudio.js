// Developer Studio – projects, file tree, editor tabs, git, run tasks and "Ask JARVIS" about the code.
// Open tabs (including unsaved edits) live at module level, so leaving the page and coming back loses nothing.
// Saves, git changes and runs go through the developer agent's tools: same approvals and audit as voice and chat.
import { get, post } from "./api.js";
import { createEditor, langOf } from "./editor.js";
import { ago, empty, form, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "", title = "") => h("button", { class: `btn ${cls}`, onclick, title }, label);
const S = { project: null, tabs: [], active: null, side: "files", bottom: "run", expanded: new Set(), conv: null, job: null };
window.addEventListener("beforeunload", (e) => { if (S.tabs.some((t) => t.dirty)) { e.preventDefault(); e.returnValue = ""; } });

async function tool(name, args) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message || "", level: "warning" });
  else if (!r.ok) toast({ title: `${name.replace(/_/g, " ")} failed`, body: r.error || r.message || "", level: "error" });
  return r;
}
const rel = (p) => S.project && p.startsWith(S.project + "/") ? p.slice(S.project.length + 1) : p;

export async function devstudio(root) {
  const q = new URLSearchParams(location.hash.split("?")[1] || "");
  const projSel = h("select", { class: "input ds-proj", onchange: (e) => { if (e.target.value === "__open") openFolder(); else if (e.target.value) openProject(e.target.value); } });
  const branchPill = h("span"), sideBox = h("div", { class: "ds-side-body" }), tabBar = h("div", { class: "ds-tabs" }), edBox = h("div", { class: "ds-editor" });
  const status = h("div", { class: "ds-status muted" }), bottomBox = h("div", { class: "ds-bottom-body" });
  const sideTabs = h("div", { class: "row ds-sidetabs" }, ...[["files", "Files"], ["git", "Git"]].map(([k, l]) => btn(l, () => { S.side = k; drawSide(); }, "sm")));
  const bottomTabs = h("div", { class: "row ds-bottomtabs" }, ...[["run", "Run"], ["ask", "Ask JARVIS"]].map(([k, l]) => btn(l, () => { S.bottom = k; drawBottom(); }, "sm")));
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Developer Studio"), h("div", { class: "sub" }, "Edit code, use git, run tasks and ask JARVIS – changes to JARVIS's own code need your approval")),
      h("div", { class: "actions row" }, projSel, branchPill)),
    h("div", { class: "ds" },
      h("div", { class: "ds-side card" }, sideTabs, sideBox),
      h("div", { class: "ds-main card" }, tabBar, edBox, status),
      h("div", { class: "ds-bottom card" }, bottomTabs, bottomBox)));

  async function loadProjects(select) {
    set(projSel, h("option", { value: "" }, "Loading projects…"));
    const ps = await get("/api/dev/projects");
    set(projSel, h("option", { value: "" }, "Choose a project…"), ps.map((p) => h("option", { value: p.path, selected: p.path === (select || S.project) },
      `${p.name}${p.branch ? ` (${p.branch})` : ""} – ${p.path.replace(/^\/home\/[^/]+/, "~")}`)), h("option", { value: "__open" }, "Open another folder…"));
  }
  async function openFolder() {
    const v = await form("Open folder as project", [{ name: "p", label: "Folder path", value: "~/" }], "Open");
    if (v?.p) openProject(v.p); else projSel.value = S.project || "";
  }
  async function openProject(path) {
    try { const r = await post("/api/dev/recent", { path }); S.project = r[0]; } catch (e) { return toast({ title: "Can't open", body: e.message, level: "error" }); }
    S.expanded = new Set([S.project]);
    await loadProjects(S.project); drawSide(); drawBottom(); refreshBranch();
  }
  async function refreshBranch() {
    if (!S.project) return set(branchPill);
    const r = await post("/api/tools/execute", { tool: "git_overview", args: { path: S.project } });
    set(branchPill, r.ok ? pill(`⎇ ${r.result.branch}${r.result.changes.length ? ` · ${r.result.changes.length} changed` : ""}`, r.result.changes.length ? "warn" : "ok") : pill("not a git repo"));
    return r.ok ? r.result : null;
  }

  // ---------------------------------------------------------------- side: file tree
  async function tree(dir, depth) {
    let d; try { d = await get(`/api/files/list?path=${encodeURIComponent(dir)}&hidden=false`); } catch (e) { return [h("div", { class: "muted" }, e.message)]; }
    const rows = [];
    for (const it of d.items.filter((i) => !["node_modules", "__pycache__", ".venv", "venv", "bin", "obj"].includes(i.name))) {
      const open = S.expanded.has(it.path);
      rows.push(h("div", { class: `ds-node ${S.active?.path === it.path ? "active" : ""}`, style: { paddingLeft: `${8 + depth * 14}px` }, title: it.path,
        onclick: async () => { if (it.dir) { open ? S.expanded.delete(it.path) : S.expanded.add(it.path); drawSide(); } else openFile(it.path); } },
        h("span", { class: "muted" }, it.dir ? (open ? "▾ " : "▸ ") : "  "), it.name));
      if (it.dir && open) rows.push(...await tree(it.path, depth + 1));
    }
    return rows;
  }
  async function drawSide() {
    sideTabs.querySelectorAll("button").forEach((b, i) => b.classList.toggle("active", ["files", "git"][i] === S.side));
    if (!S.project) return set(sideBox, empty("Choose a project above."));
    if (S.side === "files") {
      const nodes = await tree(S.project, 0);
      set(sideBox, h("div", { class: "row", style: { gap: "4px", marginBottom: "6px", flexWrap: "wrap" } },
        btn("+ File", newFile, "sm"), btn("⟳", drawSide, "sm"), btn("Open in File Commander", () => tool("open_in_file_commander", { path: S.project }), "sm")), h("div", { class: "ds-tree" }, nodes));
    } else await drawGit();
  }
  async function newFile() {
    const v = await form("New file", [{ name: "p", label: `Path inside ${S.project.split("/").pop()}`, placeholder: "src/new_file.py" }], "Create");
    if (!v?.p) return;
    const path = `${S.project}/${v.p.replace(/^\/+/, "")}`;
    const r = await tool("write_code_file", { path, content: "", create: true });
    if (r.ok) { await drawSide(); openFile(path); }
  }

  // ---------------------------------------------------------------- side: git
  async function drawGit() {
    const g = await refreshBranch();
    if (!g) return set(sideBox, empty("This folder isn't a git repository."));
    const msg = h("textarea", { class: "input", rows: 3, placeholder: "Commit message" });
    const staged = g.changes.filter((c) => c.staged), unstaged = g.changes.filter((c) => !c.staged || c.worktree !== " ");
    const row = (c, isStaged) => h("div", { class: "ds-change" },
      h("input", { type: "checkbox", checked: isStaged, title: isStaged ? "Unstage" : "Stage", onchange: async () => { await tool("git_stage", { path: S.project, files: [c.path], unstage: isStaged }); drawGit(); } }),
      h("a", { href: "#", class: "grow", onclick: (e) => { e.preventDefault(); showDiff(c.path, isStaged); } }, c.path), pill(c.state, c.state === "conflict" ? "err" : c.state === "untracked" ? "" : "warn"));
    set(sideBox,
      h("div", { class: "row", style: { gap: "4px", flexWrap: "wrap", marginBottom: "6px" } },
        h("select", { class: "input", style: { width: "auto", flex: 1 }, onchange: async (e) => { if (e.target.value && e.target.value !== g.branch) { await tool("git_switch_branch", { path: S.project, branch: e.target.value }); drawGit(); } } },
          g.branches.map((b) => h("option", { value: b, selected: b === g.branch }, `⎇ ${b}`))),
        btn("+ Branch", async () => { const v = await form("New branch", [{ name: "b", label: "Name" }], "Create"); if (v?.b) { await tool("git_switch_branch", { path: S.project, branch: v.b, create: true }); drawGit(); } }, "sm")),
      h("div", { class: "muted", style: { fontSize: "12px" } }, g.upstream ? `↔ ${g.upstream}${g.ahead_behind ? ` [${g.ahead_behind}]` : " (in sync)"}` : "no upstream"),
      h("div", { class: "row", style: { gap: "4px", margin: "6px 0" } }, btn("Pull", async () => { const r = await tool("git_pull", { path: S.project }); if (r.ok) toast({ title: "Pulled", body: r.result.output.slice(-200) }); drawGit(); }, "sm"),
        btn("Push", async () => { const r = await tool("git_push", { path: S.project }); if (r.ok) toast({ title: "Pushed" }); drawGit(); }, "sm", "Always needs your approval"), btn("⟳", drawGit, "sm")),
      h("b", {}, `Staged (${staged.length})`), staged.length ? staged.map((c) => row(c, true)) : h("div", { class: "muted" }, "Nothing staged."),
      h("b", { style: { display: "block", marginTop: "8px" } }, `Changes (${unstaged.length})`),
      unstaged.length ? [btn("Stage all", async () => { await tool("git_stage", { path: S.project, files: unstaged.map((c) => c.path) }); drawGit(); }, "sm"), ...unstaged.map((c) => row(c, false))] : h("div", { class: "muted" }, "Working tree clean."),
      h("div", { style: { marginTop: "8px" } }, msg, btn(`Commit ${staged.length} file${staged.length === 1 ? "" : "s"}`, async () => {
        if (!staged.length) return toast({ title: "Stage some changes first", level: "warning" });
        const r = await tool("git_commit", { path: S.project, message: msg.value });
        if (r.ok) toast({ title: `Committed ${r.result.commit}` }); drawGit();
      }, "primary sm")),
      h("b", { style: { display: "block", marginTop: "10px" } }, "History"),
      g.log.map((c) => h("div", { class: "ds-log" }, h("span", { class: "mono" }, c.hash), " ", c.subject, h("div", { class: "muted", style: { fontSize: "11px" } }, `${c.author} · ${c.when}`))));
  }
  async function showDiff(file, staged) {
    const r = await tool("git_diff", { path: S.project, file, staged });
    if (!r.ok) return;
    const id = `diff:${staged ? "s" : "w"}:${file}`;
    let t = S.tabs.find((x) => x.id === id);
    if (!t) { t = { id, path: id, name: `Δ ${file.split("/").pop()}`, diff: true }; S.tabs.push(t); }
    t.content = r.result.diff || "(no changes)";
    activate(t);
  }

  // ---------------------------------------------------------------- editor tabs
  async function openFile(path, line) {
    let t = S.tabs.find((x) => x.path === path);
    if (!t) {
      const r = await tool("read_code_file", { path });
      if (!r.ok) return;
      t = { id: path, path, name: path.split("/").pop(), content: r.result.content, saved: r.result.content, hash: r.result.hash, writable: r.result.writable, dirty: false };
      S.tabs.push(t);
    }
    activate(t);
    if (line) setTimeout(() => t.editor?.goto(line), 50);
  }
  function activate(t) { S.active = t; drawTabs(); drawEditor(); if (S.side === "files") drawSide(); }
  function closeTab(t) {
    if (t.dirty && !confirm(`${t.name} has unsaved changes. Close anyway?`)) return;
    const i = S.tabs.indexOf(t); S.tabs.splice(i, 1);
    if (S.active === t) S.active = S.tabs[i] || S.tabs[i - 1] || null;
    drawTabs(); drawEditor();
  }
  function drawTabs() {
    set(tabBar, S.tabs.map((t) => h("div", { class: `ds-tab ${S.active === t ? "active" : ""}`, title: t.path, onclick: () => activate(t), onauxclick: (e) => { if (e.button === 1) closeTab(t); } },
      h("span", {}, t.name, t.dirty ? " ●" : ""), h("span", { class: "ds-x", onclick: (e) => { e.stopPropagation(); closeTab(t); } }, "×"))),
      S.active && !S.active.diff ? h("div", { class: "ds-tabactions" }, btn("Save (Ctrl+S)", () => save(S.active), "sm primary"), btn("Reload", () => reload(S.active), "sm")) : null);
  }
  function drawEditor() {
    const t = S.active;
    if (!t) { set(status); return set(edBox, empty(S.project ? "Open a file from the tree (or + File)." : "Choose a project to start.")); }
    if (t.diff) {
      set(status, `Diff · ${t.path.slice(7)}`);
      return set(edBox, h("pre", { class: "ds-diff" }, t.content.split("\n").map((l) => h("div", { class: l.startsWith("+") && !l.startsWith("+++") ? "d-add" : l.startsWith("-") && !l.startsWith("---") ? "d-del" : l.startsWith("@@") ? "d-hunk" : "" }, l || " "))));
    }
    const ed = createEditor({ value: t.content, name: t.name, readOnly: !t.writable,
      onChange: (v) => { t.content = v; const d = v !== t.saved; if (d !== t.dirty) { t.dirty = d; drawTabs(); } },
      onSave: () => save(t),
      onCursor: (c) => set(status, `${rel(t.path)} · Ln ${c.line}, Col ${c.col}${c.selected ? ` (${c.selected} selected)` : ""} · ${c.lines} lines · ${c.lang}${t.writable ? "" : " · read-only"}`) });
    t.editor = ed;
    set(edBox, ed.el);
    set(status, `${rel(t.path)} · ${langOf(t.name)}${t.writable ? "" : " · read-only (no write permission)"}`);
    ed.focus();
  }
  async function save(t) {
    if (!t || t.diff) return;
    const r = await tool("write_code_file", { path: t.path, content: t.content, expected_hash: t.hash });
    if (r.ok) { t.hash = r.result.hash; t.saved = t.content; t.dirty = false; drawTabs(); toast({ title: `Saved ${t.name}`, body: "Undo from File Commander → History." }); refreshBranch(); }
    else if ((r.error || "").includes("changed outside the editor")) {
      if (await modal("File changed elsewhere", h("div", {}, `${t.name} was modified outside the editor since you opened it. Reload it (your unsaved edits are lost) or keep editing and copy your changes first.`), [{ label: "Reload from disk", class: "danger" }])) reload(t, true);
    }
  }
  async function reload(t, force = false) {
    if (t.dirty && !force && !confirm(`Discard unsaved changes to ${t.name}?`)) return;
    const r = await tool("read_code_file", { path: t.path });
    if (r.ok) { Object.assign(t, { content: r.result.content, saved: r.result.content, hash: r.result.hash, dirty: false }); drawTabs(); drawEditor(); }
  }

  // ---------------------------------------------------------------- bottom: run + ask
  async function drawBottom() {
    bottomTabs.querySelectorAll("button").forEach((b, i) => b.classList.toggle("active", ["run", "ask"][i] === S.bottom));
    if (!S.project) return set(bottomBox, empty("No project open."));
    if (S.bottom === "run") {
      const r = await tool("project_tasks", { path: S.project });
      const out = h("pre", { class: "out ds-out" }, S.job ? "" : "Output appears here.");
      set(bottomBox, h("div", { class: "row wrap", style: { gap: "6px", marginBottom: "6px" } },
        r.ok && r.result.length ? r.result.map((t) => btn(`▶ ${t.label}`, async () => {
          const x = await tool("run_project_task", { path: S.project, task_id: t.id });
          if (x.ok) { S.job = x.result.job_id; follow(out); }
        }, "sm")) : h("span", { class: "muted" }, "No runnable tasks detected (npm scripts, pytest, make, main.py, dotnet, cargo, go)."),
        S.job ? btn("■ Stop", async () => { await tool("stop_job", { job_id: S.job }); }, "sm danger") : null), out);
      if (S.job) follow(out);
    } else {
      const input = h("textarea", { class: "input", rows: 3, placeholder: "Ask about the open file or selection – e.g. “explain this function”, “why does this fail?”, “add type hints” (JARVIS asks before saving changes)" });
      const log = h("div", { class: "ds-ask-log" });
      const send = async () => {
        const t = S.active, sel = t?.editor?.selection() || "";
        if (!input.value.trim()) return;
        const ctx = t && !t.diff ? `\n\n[Developer Studio – project ${S.project}; file ${t.path}${t.dirty ? " (has UNSAVED edits shown below)" : ""}]\n` +
          (sel ? `Selected code:\n\`\`\`\n${sel.slice(0, 12000)}\n\`\`\`` : `File content${t.content.length > 16000 ? " (first 16000 chars)" : ""}:\n\`\`\`\n${t.content.slice(0, 16000)}\n\`\`\``) : `\n\n[Developer Studio – project ${S.project}]`;
        log.append(h("div", { class: "ds-q" }, input.value));
        const pending = h("div", { class: "ds-a muted" }, "Thinking…"); log.append(pending); log.scrollTop = log.scrollHeight;
        const msg = input.value; input.value = "";
        try {
          const r = await post("/api/chat", { message: msg + ctx, conversation_id: S.conv });
          S.conv = r.conversation_id || S.conv;
          set(pending, h("div", { style: { whiteSpace: "pre-wrap" } }, r.reply), r.actions?.length ? h("div", { class: "muted", style: { fontSize: "11px" } }, `tools: ${r.actions.map((a) => a.tool).join(", ")}`) : null);
          pending.classList.remove("muted");
          if (r.actions?.some((a) => a.tool === "write_code_file") && t && !t.dirty) reload(t, true);
        } catch (e) { set(pending, `Failed: ${e.message}`); }
        log.scrollTop = log.scrollHeight;
      };
      input.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); } });
      set(bottomBox, log, h("div", { class: "row", style: { gap: "6px", alignItems: "flex-end" } }, input, btn("Ask (Ctrl+Enter)", send, "primary sm")));
    }
  }
  async function follow(out) {
    const my = S.job;
    while (S.job === my && document.body.contains(out)) {
      let j; try { j = await get(`/api/jobs/${my}`); } catch { break; }
      out.textContent = `$ ${j.command}\n${j.output_tail || ""}` + (j.status !== "running" ? `\n[${j.status}${j.exit_code != null ? `, exit code ${j.exit_code}` : ""}]` : "");
      out.scrollTop = out.scrollHeight;
      if (j.status !== "running") break;
      await new Promise((r) => setTimeout(r, 2000));
    }
  }

  // ---------------------------------------------------------------- start
  const want = q.get("project");
  await loadProjects(want || S.project);
  if (want && want !== S.project) await openProject(want);
  else { drawSide(); drawBottom(); refreshBranch(); }
  drawTabs(); drawEditor();
  if (q.get("file")) openFile(q.get("file"));
}
