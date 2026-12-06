// File Commander – two independent panels, keyboard driven, with preview, properties, search, archives and undo.
// Every change goes through the file agent's tools (/api/tools/execute): the same risk rules, approvals and audit as
// voice and chat. Changes outside the home folder need privileged approval; the recycle bin makes deletes reversible.
import { api, get, isDesktop, post } from "./api.js";
import { ago, bytes, card, empty, form, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "", title = "") => h("button", { class: `btn ${cls}`, onclick, title }, label);
const join = (dir, name) => (dir.endsWith("/") ? dir : dir + "/") + name;
const ext = (n) => (n.includes(".") ? n.split(".").pop().toLowerCase() : "");
const KIND = {
  image: ["png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "avif"], video: ["mp4", "webm", "mkv", "mov", "m4v", "ogv"],
  audio: ["mp3", "wav", "ogg", "flac", "m4a", "opus", "aac"], pdf: ["pdf"],
  archive: ["zip", "tar", "gz", "tgz", "bz2", "tbz2", "xz", "txz"],
  code: ["py", "js", "ts", "json", "sh", "c", "cpp", "h", "cs", "java", "go", "rs", "rb", "php", "html", "css", "yml", "yaml", "toml", "xml", "sql", "md", "txt", "log", "ini", "conf", "csv"],
};
const kindOf = (it) => it.dir ? "dir" : Object.entries(KIND).find(([, l]) => l.includes(ext(it.name)))?.[0] || "file";
const ICON = { dir: "▸", image: "▣", video: "▶", audio: "♪", pdf: "▤", archive: "▦", code: "≡", file: "·" };

async function tool(name, args) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message || "", level: "warning" });
  else if (!r.ok) toast({ title: `${name.replace(/_/g, " ")} failed`, body: r.error || r.message || "", level: "error" });
  return r;
}

function makePanel(cmd, side, start) {
  const P = { side, path: start, items: [], sel: new Set(), cursor: 0, hidden: false, sort: "name", desc: false, filter: "", history: [], search: null };
  const pathInput = h("input", { class: "input mono fc-path", onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); go(pathInput.value.trim() || "~"); } } });
  const filterInput = h("input", { class: "input fc-filter", placeholder: "Filter…", oninput: (e) => { P.filter = e.target.value.toLowerCase(); draw(); } });
  const crumbs = h("div", { class: "fc-crumbs" }), list = h("div", { class: "fc-list", tabindex: 0 }), status = h("div", { class: "fc-status muted" });
  const placesSel = h("select", { class: "input fc-places", onchange: (e) => { if (e.target.value) go(e.target.value); e.target.value = ""; } });
  const el = h("div", { class: "fc-panel card", onclick: () => cmd.activate(P) },
    h("div", { class: "row fc-bar" }, btn("←", () => back(), "sm", "Back"), btn("↑", () => go(parent()), "sm", "Parent folder (Backspace)"), placesSel, pathInput),
    crumbs, h("div", { class: "row fc-bar" }, filterInput,
      ...[["name", "Name"], ["size", "Size"], ["modified", "Date"]].map(([k, l]) => btn(l, () => { P.desc = P.sort === k ? !P.desc : k !== "name"; P.sort = k; draw(); }, "sm fc-sort", `Sort by ${l.toLowerCase()}`)),
      btn(".*", () => { P.hidden = !P.hidden; load(); }, "sm", "Show hidden files")),
    list, status);
  P.el = el; P.list = list;
  const parent = () => P.path === "/" ? "/" : P.path.replace(/\/[^/]+\/?$/, "") || "/";
  function back() { const prev = P.history.pop(); if (prev) go(prev, false); }
  async function go(path, remember = true) {
    const old = P.path;
    try {
      const d = await get(`/api/files/list?path=${encodeURIComponent(path)}&hidden=${P.hidden}`);
      if (remember && d.path !== old) P.history.push(old);
      P.path = d.path; P.items = d.items; P.search = null; P.sel.clear(); P.cursor = 0; P.filter = ""; filterInput.value = "";
      draw(); cmd.changed(P);
    } catch (e) { toast({ title: "Can't open folder", body: e.message, level: "error" }); }
  }
  async function load() { await go(P.path, false); }
  function visible() {
    let v = P.items.filter((i) => !P.filter || i.name.toLowerCase().includes(P.filter));
    const k = P.sort, m = P.desc ? -1 : 1;
    v = [...v].sort((a, b) => (b.dir - a.dir) || m * (k === "name" ? a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }) : (a[k] || 0) - (b[k] || 0)));
    return v;
  }
  function selected() {
    const v = visible();
    const s = v.filter((i) => P.sel.has(i.path));
    return s.length ? s : v[P.cursor] ? [v[P.cursor]] : [];
  }
  function open(it) {
    if (!it) return;
    if (it.dir) go(it.path);
    else cmd.preview(it);
  }
  function draw() {
    pathInput.value = P.search ? `Search: “${P.search}” in ${P.path}` : P.path;
    const parts = P.path.split("/").filter(Boolean);
    set(crumbs, h("a", { href: "#", onclick: (e) => { e.preventDefault(); go("/"); } }, "/"),
      ...parts.flatMap((p, i) => [h("span", { class: "muted" }, " › "), h("a", { href: "#", onclick: (e) => { e.preventDefault(); go("/" + parts.slice(0, i + 1).join("/")); } }, p)]));
    el.querySelectorAll(".fc-sort").forEach((b, i) => b.classList.toggle("active", ["name", "size", "modified"][i] === P.sort));
    const v = visible();
    if (P.cursor >= v.length) P.cursor = Math.max(0, v.length - 1);
    set(list, v.length ? v.map((it, i) => {
      const row = h("div", { class: `fc-row ${P.sel.has(it.path) ? "sel" : ""} ${i === P.cursor && cmd.active === P ? "cur" : ""}`, draggable: true, title: it.path,
        onclick: (e) => { cmd.activate(P);
          if (e.ctrlKey || e.metaKey) P.sel.has(it.path) ? P.sel.delete(it.path) : P.sel.add(it.path);
          else if (e.shiftKey) { const [a, b] = [Math.min(P.cursor, i), Math.max(P.cursor, i)]; v.slice(a, b + 1).forEach((x) => P.sel.add(x.path)); }
          else P.sel.clear();
          P.cursor = i; draw(); },
        ondblclick: () => open(it),
        oncontextmenu: (e) => { e.preventDefault(); cmd.activate(P); if (!P.sel.has(it.path)) { P.sel.clear(); P.cursor = i; } draw(); cmd.menu(e.clientX, e.clientY); },
        ondragstart: (e) => { if (!P.sel.has(it.path)) { P.sel.clear(); P.sel.add(it.path); } e.dataTransfer.setData("text/jarvis-files", JSON.stringify({ from: P.side, paths: selected().map((x) => x.path) })); } },
        h("span", { class: `fc-ico k-${kindOf(it)}` }, ICON[kindOf(it)]), h("span", { class: "fc-name" }, it.name),
        h("span", { class: "fc-size mono muted" }, it.dir ? "" : bytes(it.size)), h("span", { class: "fc-date muted" }, it.modified ? ago(it.modified) : ""));
      return row;
    }) : empty(P.search ? "Nothing found." : P.filter ? "No matches." : "Empty folder."));
    const sel = v.filter((i) => P.sel.has(i.path));
    status.textContent = sel.length ? `${sel.length} selected · ${bytes(sel.reduce((a, i) => a + (i.dir ? 0 : i.size), 0))}`
      : `${v.filter((i) => i.dir).length} folders · ${v.filter((i) => !i.dir).length} files · ${bytes(v.reduce((a, i) => a + (i.dir ? 0 : i.size), 0))}`;
    list.querySelector(".cur")?.scrollIntoView({ block: "nearest" });
  }
  list.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("text/jarvis-files")) { e.preventDefault(); list.classList.add("drop"); } });
  list.addEventListener("dragleave", () => list.classList.remove("drop"));
  list.addEventListener("drop", (e) => { list.classList.remove("drop"); const d = JSON.parse(e.dataTransfer.getData("text/jarvis-files") || "{}");
    if (d.paths?.length && d.from !== P.side) { e.preventDefault(); cmd.transfer(d.paths, P.path, e.shiftKey ? "move" : "copy"); } });
  function fillPlaces(pl) { set(placesSel, h("option", { value: "" }, "Places…"), pl.map((p) => h("option", { value: p.path }, `${p.icon} ${p.name}`))); }
  Object.assign(P, { go, load, draw, visible, selected, open, back, parent, fillPlaces,
    async find(q) {
      status.textContent = `Searching for “${q}”…`;
      const r = await tool("search_files", { query: q, root: P.path });
      if (!r.ok) return draw();
      P.search = q; P.sel.clear(); P.cursor = 0;
      P.items = r.result.filter((x) => x.path).map((x) => ({ name: x.path.slice(P.path.length).replace(/^\//, "") || x.path, path: x.path, dir: x.dir, size: 0, modified: 0 }));
      draw();
    } });
  return P;
}

export async function commander(container, opts = {}) {
  const q = new URLSearchParams((location.hash.split("?")[1]) || "");
  const left = q.get("left") || opts.path || "~", right = q.get("right") || "~/Downloads";
  const cmd = { active: null };
  const L = makePanel(cmd, "left", left), R = makePanel(cmd, "right", right);
  const other = (P) => (P === L ? R : L);
  const menuEl = h("div", { class: "fc-menu", hidden: true });
  cmd.activate = (P) => { if (cmd.active !== P) { cmd.active = P; L.el.classList.toggle("active", P === L); R.el.classList.toggle("active", P === R); L.draw(); R.draw(); } };
  cmd.changed = (P) => opts.onPath?.(P === L ? P.path : L.path);
  const refresh = () => Promise.all([L.load(), R.load()]);

  cmd.transfer = async (paths, dest, op) => {
    const name = op === "move" ? "move_file" : "copy_file";
    let ok = 0;
    for (const p of paths) { const r = await tool(name, { src: p, dst: dest }); if (r.ok) ok++; else if (r.pending_approval) break; }
    if (ok) toast({ title: `${op === "move" ? "Moved" : "Copied"} ${ok} item${ok > 1 ? "s" : ""}`, body: op === "move" ? "Undo from History." : "" });
    refresh();
  };
  const A = {
    copy: () => { const s = cmd.active.selected(); if (s.length) confirmXfer(s, "copy"); },
    move: () => { const s = cmd.active.selected(); if (s.length) confirmXfer(s, "move"); },
    async mkdir() { const v = await form("New folder", [{ name: "n", label: "Name" }], "Create"); if (v?.n) { await tool("create_folder", { path: join(cmd.active.path, v.n) }); cmd.active.load(); } },
    async rename() { const [it] = cmd.active.selected(); if (!it) return; const v = await form("Rename", [{ name: "n", label: "New name", value: it.name }], "Rename");
      if (v?.n && v.n !== it.name) { await tool("rename_file", { path: it.path, new_name: v.n }); cmd.active.load(); } },
    async recycle() { const s = cmd.active.selected(); if (!s.length) return;
      if (!await modal(`Move ${s.length} item${s.length > 1 ? "s" : ""} to the recycle bin?`, h("div", { class: "col" }, h("div", { class: "mono", style: { maxHeight: "30vh", overflow: "auto" } }, s.map((x) => h("div", {}, x.path))), h("div", { class: "muted" }, "Restorable from History.")), [{ label: "Recycle", class: "danger" }])) return;
      let n = 0; for (const it of s) { const r = await tool("recycle_file", { path: it.path }); if (r.ok) n++; else if (r.pending_approval) break; }
      if (n) toast({ title: `${n} item${n > 1 ? "s" : ""} recycled`, body: "Undo from History." }); cmd.active.load(); },
    preview: () => { const [it] = cmd.active.selected(); if (it && !it.dir) cmd.preview(it); else if (it) cmd.active.open(it); },
    async info() { const [it] = cmd.active.selected(); const path = it?.path || cmd.active.path;
      const r = await tool("file_info", { path }); if (!r.ok) return; const i = r.result;
      const kv = (k, v) => h("tr", {}, h("td", { class: "muted" }, k), h("td", { class: "mono" }, v ?? "–"));
      modal(i.name, h("table", { class: "table" }, kv("Location", i.path), kv("Type", i.dir ? "Folder" : i.mime), kv("Size", `${i.human}${i.dir ? ` · ${i.files} files, ${i.folders} folders${i.complete ? "" : " (partial – time limit)"}` : ""}`),
        kv("Permissions", `${i.permissions} (${i.octal})`), kv("Owner", `${i.owner}:${i.group}`), kv("Writable by JARVIS", i.writable ? "yes" : "no"),
        i.symlink ? kv("Link to", i.target) : null, kv("Modified", new Date(i.modified * 1000).toLocaleString()), kv("Accessed", new Date(i.accessed * 1000).toLocaleString())), []); },
    async compress() { const s = cmd.active.selected(); if (!s.length) return;
      const v = await form(`Compress ${s.length} item${s.length > 1 ? "s" : ""}`, [{ name: "name", label: "Archive name", value: (s.length === 1 ? s[0].name : "Archive") }, { name: "fmt", label: "Format", type: "select", options: ["zip", "tar.gz"] }], "Compress");
      if (!v?.name) return; const fname = v.name.endsWith(v.fmt === "zip" ? ".zip" : ".tar.gz") ? v.name : `${v.name}.${v.fmt}`;
      const r = await tool("compress_files", { paths: s.map((x) => x.path), dest: join(cmd.active.path, fname), format: v.fmt });
      if (r.ok) toast({ title: "Archive created", body: `${r.result.archive} (${r.result.size})` }); cmd.active.load(); },
    async extract() { const [it] = cmd.active.selected(); if (!it || kindOf(it) !== "archive") return toast({ title: "Select an archive to extract", level: "warning" });
      const r = await tool("extract_archive", { archive: it.path, dest: other(cmd.active).path === cmd.active.path ? undefined : cmd.active.path });
      if (r.ok) toast({ title: "Extracted", body: `${r.result.items} items → ${r.result.extracted_to}` }); cmd.active.load(); },
    async search() { const v = await form(`Search in ${cmd.active.path}`, [{ name: "q", label: "Name contains" }], "Search"); if (v?.q) cmd.active.find(v.q); },
    sync: () => other(cmd.active).go(cmd.active.path),
    swap: () => { const a = L.path, b = R.path; L.go(b); R.go(a); },
    openSystem: () => { const [it] = cmd.active.selected(); tool("open_url_or_path", { target: it?.path || cmd.active.path }); },
    async download() { const [it] = cmd.active.selected(); if (!it || it.dir) return;
      const res = await api(`/api/files/download?path=${encodeURIComponent(it.path)}`, { raw: true }); if (!res.ok) return toast({ title: "Download failed", level: "error" });
      const url = URL.createObjectURL(await res.blob()); const a = h("a", { href: url, download: it.name }); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000); },
    selectAll: () => { const P = cmd.active; P.visible().forEach((i) => P.sel.add(i.path)); P.draw(); },
  };
  async function confirmXfer(s, op) {
    const dest = other(cmd.active).path;
    if (!await modal(`${op === "move" ? "Move" : "Copy"} ${s.length} item${s.length > 1 ? "s" : ""}?`, h("div", { class: "col" },
      h("div", {}, "To ", h("span", { class: "mono" }, dest)), h("div", { class: "mono muted", style: { maxHeight: "30vh", overflow: "auto" } }, s.map((x) => h("div", {}, x.name)))), [{ label: op === "move" ? "Move" : "Copy" }])) return;
    cmd.transfer(s.map((x) => x.path), dest, op);
  }
  cmd.menu = (x, y) => {
    const it = cmd.active.selected()[0];
    const item = (label, fn, key = "") => h("div", { class: "fc-mi", onclick: () => { menuEl.hidden = true; fn(); } }, h("span", {}, label), h("span", { class: "muted" }, key));
    set(menuEl, it && !it.dir ? item("Preview", A.preview, "F3") : item("Open", () => cmd.active.open(it), "Enter"),
      item("Copy to other panel", A.copy, "F5"), item("Move to other panel", A.move, "F6"), item("Rename", A.rename, "F2"),
      item("Compress…", A.compress), it && kindOf(it) === "archive" ? item("Extract here", A.extract) : null,
      it && !it.dir ? item("Download", A.download) : null, isDesktop ? item("Open with system app", A.openSystem) : null,
      item("Properties", A.info, "Alt+Enter"), item("Move to recycle bin", A.recycle, "Del"));
    Object.assign(menuEl.style, { left: `${Math.min(x, innerWidth - 240)}px`, top: `${Math.min(y, innerHeight - 340)}px` });
    menuEl.hidden = false;
  };
  const closeMenu = (e) => { if (!menuEl.contains(e.target)) menuEl.hidden = true; };
  document.addEventListener("mousedown", closeMenu);

  cmd.preview = async (it) => {
    const k = kindOf(it), body = h("div", { class: "fc-preview" }, h("div", { class: "muted" }, "Loading…"));
    modal(it.name, body, []);
    try {
      if (["image", "video", "audio", "pdf"].includes(k)) {
        if (it.size > 200 * 2 ** 20) return set(body, empty(`Too large to preview here (${bytes(it.size)}).`));
        const res = await api(`/api/files/raw?path=${encodeURIComponent(it.path)}`, { raw: true });
        if (!res.ok) return set(body, empty((await res.text()) || "Can't read this file."));
        const url = URL.createObjectURL(await res.blob());
        new MutationObserver((_, o) => { if (!document.body.contains(body)) { URL.revokeObjectURL(url); o.disconnect(); } }).observe(document.body, { childList: true });
        set(body, k === "image" ? h("img", { src: url, style: { maxWidth: "100%", maxHeight: "70vh" } })
          : k === "video" ? h("video", { src: url, controls: true, style: { maxWidth: "100%", maxHeight: "70vh" } })
          : k === "audio" ? h("audio", { src: url, controls: true })
          : h("iframe", { src: url, style: { width: "min(80vw, 900px)", height: "70vh", border: 0, background: "#fff" } }));
      } else {
        const r = await post("/api/tools/execute", { tool: "read_document", args: { path: it.path } });
        set(body, r.ok ? h("pre", { class: "out", style: { maxHeight: "65vh", maxWidth: "80vw" } }, r.result.text || "(empty)") : empty(r.error || "No preview for this file type."));
      }
    } catch (e) { set(body, empty(e.message)); }
  };

  const key = (e) => {
    if (!document.body.contains(root)) return document.removeEventListener("keydown", key);
    if (e.target.closest("input, textarea, select, .modal-bg") || document.querySelector(".modal-bg")) return;
    const P = cmd.active, v = P.visible();
    const k = e.key, map = {
      ArrowDown: () => { P.cursor = Math.min(v.length - 1, P.cursor + 1); if (e.shiftKey) P.sel.add(v[P.cursor].path); P.draw(); },
      ArrowUp: () => { P.cursor = Math.max(0, P.cursor - 1); if (e.shiftKey) P.sel.add(v[P.cursor].path); P.draw(); },
      Home: () => { P.cursor = 0; P.draw(); }, End: () => { P.cursor = v.length - 1; P.draw(); },
      PageDown: () => { P.cursor = Math.min(v.length - 1, P.cursor + 15); P.draw(); }, PageUp: () => { P.cursor = Math.max(0, P.cursor - 15); P.draw(); },
      Enter: () => e.altKey ? A.info() : P.open(v[P.cursor]), Backspace: () => P.go(P.parent()), Tab: () => cmd.activate(other(P)),
      " ": () => { const it = v[P.cursor]; if (it) { P.sel.has(it.path) ? P.sel.delete(it.path) : P.sel.add(it.path); P.cursor = Math.min(v.length - 1, P.cursor + 1); P.draw(); } },
      Insert: () => map[" "](), F2: A.rename, F3: A.preview, F5: A.copy, F6: A.move, F7: A.mkdir, F8: A.recycle, Delete: A.recycle,
      Escape: () => { P.sel.clear(); P.draw(); },
    };
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "a") { e.preventDefault(); return A.selectAll(); }
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "f") { e.preventDefault(); return A.search(); }
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "r") { e.preventDefault(); return refresh(); }
    if (e.altKey && k === "ArrowLeft") { e.preventDefault(); return P.back(); }
    if (map[k]) { e.preventDefault(); map[k](); }
  };
  document.addEventListener("keydown", key);

  const tb = (label, fn, title) => btn(label, fn, "sm", title);
  const root = h("div", { class: "fc" },
    h("div", { class: "row wrap fc-toolbar" }, tb("F3 Preview", A.preview, "Preview the selected file"), tb("F5 Copy →", A.copy, "Copy selection to the other panel"),
      tb("F6 Move →", A.move, "Move selection to the other panel"), tb("F7 New folder", A.mkdir), tb("F2 Rename", A.rename), tb("Del Recycle", A.recycle),
      tb("Compress", A.compress), tb("Extract", A.extract), tb("Search", A.search, "Ctrl+F"), tb("Properties", A.info, "Alt+Enter"),
      tb("⇆ Swap", A.swap, "Swap the panels' folders"), tb("= Same folder", A.sync, "Show this folder in the other panel too"), tb("⟳", refresh, "Refresh (Ctrl+R)")),
    h("div", { class: "fc-panes" }, L.el, R.el),
    h("div", { class: "muted fc-help" }, "Tab switches panel · ↑↓ move · Space/Ctrl-click/Shift-click select · Enter open · Backspace up · drag to the other panel to copy (Shift = move) · right-click for more. Every change is logged; moves, renames and recycles can be undone from History."),
    menuEl);
  set(container, root);
  cmd.activate(L);
  get("/api/files/places").then((pl) => { L.fillPlaces(pl); R.fillPlaces(pl); }).catch(() => {});
  await Promise.all([L.go(left, false), R.go(right, false)]);
  return { left: L, right: R, cmd };
}
