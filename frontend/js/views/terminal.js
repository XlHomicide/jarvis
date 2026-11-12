// Command centre: secure console (every command analysed + permission-checked), app launcher, quick actions.
import { get, post, on, tool } from "../api.js";
import { h, clear, debounce, tag } from "../util.js";
import { toast } from "../ui/overlays.js";
import { runTool, section, viewHead, btn } from "./common.js";

const history = [];
export function render(container) {
  const term = h("div", { class: "term", "aria-live": "polite" }, h("span", { class: "sys" }, "JARVIS secure console — commands are risk-analysed; risky ones ask for approval. Interactive programs open in a real terminal.\n"));
  const input = h("input", { type: "text", placeholder: "Type a command and press Enter (e.g. df -h, docker ps, git -C ~/projects/omnix status)", spellcheck: "false", autocomplete: "off" });
  const cwd = h("input", { type: "text", placeholder: "working directory (default: home)", style: { maxWidth: "260px" } });
  const risk = h("span");
  const running = h("div");
  const apps = h("div", { class: "app-grid" });
  const appSearch = h("input", { type: "search", placeholder: "Search installed applications…" });
  let histIdx = -1;
  let currentRun = null;

  container.append(viewHead("Command centre", "Terminal, application launcher and quick system controls",
    btn("Open terminal window", (e) => runTool(e.currentTarget, "open_terminal", {}), { ic: "terminal" }),
    btn("File manager", (e) => runTool(e.currentTarget, "open_path", { target: "~" }), { ic: "folder" }),
    btn("Screenshot", (e) => runTool(e.currentTarget, "take_screenshot", {}), { ic: "camera" })),
  h("div", { class: "grid cols-3" },
    section("Console", h("div", { style: { display: "flex", flexDirection: "column", height: "520px" } }, term,
      h("div", { class: "term-input" }, h("span", { class: "mono", style: { color: "var(--accent)" } }, "❯"), input, risk), h("div", { class: "term-input" }, cwd)), { cls: "span-2" }),
    section("Running commands", running)),
  h("div", { style: { marginTop: "14px" } }, section("Applications", h("div", {}, h("div", { style: { marginBottom: "10px" } }, appSearch), apps))));

  const write = (text, cls = "") => { term.append(h("span", { class: cls }, text)); term.scrollTop = term.scrollHeight; };

  async function exec(cmd) {
    history.unshift(cmd);
    histIdx = -1;
    write(`\n❯ ${cmd}\n`, "cmd");
    input.disabled = true;
    try {
      const r = await tool("run_command", { command: cmd, cwd: cwd.value.trim() || undefined });
      const d = r.data || {};
      if (!currentRun || currentRun !== d.run_id) {
        if (d.stdout) write(d.stdout);
        if (d.stderr) write(d.stderr, "err");
      }
      if (d.new_cwd) cwd.value = d.new_cwd;
      write(`[exit ${d.exit_code ?? "—"}${d.duration !== undefined ? ` · ${d.duration}s` : ""}${r.ok ? "" : ` · ${r.error}`}]\n`, r.ok ? "sys" : "err");
    } catch (e) {
      write(`${e.message}\n`, "err");
    } finally {
      currentRun = null;
      input.disabled = false;
      input.focus();
      loadRunning();
    }
  }
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && input.value.trim()) { const c = input.value.trim(); input.value = ""; clear(risk); exec(c); }
    else if (e.key === "ArrowUp" && history.length) { histIdx = Math.min(history.length - 1, histIdx + 1); input.value = history[histIdx]; e.preventDefault(); }
    else if (e.key === "ArrowDown") { histIdx = Math.max(-1, histIdx - 1); input.value = histIdx >= 0 ? history[histIdx] : ""; }
  });
  input.addEventListener("input", debounce(async () => {
    if (!input.value.trim()) { clear(risk); return; }
    try { const a = await post("/api/security/analyze-command", { command: input.value }); clear(risk, tag(a.risk, `risk-${a.risk}`), a.interactive ? tag("interactive", "warn") : null); } catch { clear(risk); }
  }, 300));

  const streamed = new Set();
  const offs = [
    on("terminal.start", (d) => { if (d.agent === "user") { currentRun = d.run_id; streamed.add(d.run_id); } loadRunning(); }),
    on("terminal.output", (d) => { if (streamed.has(d.run_id)) write(d.lines.join("\n") + "\n", d.stream === "stderr" ? "err" : ""); }),
    on("terminal.end", () => loadRunning()),
  ];

  async function loadRunning() {
    try {
      const d = await get("/api/terminal/running");
      clear(running, d.running.length ? d.running.map((r) => h("div", { class: "task-card" }, h("div", { class: "head" }, h("span", { class: "title mono", style: { fontSize: "12px" } }, r.command),
        h("button", { class: "btn sm danger", onclick: async () => { await post(`/api/terminal/${r.run_id}/cancel`); loadRunning(); } }, "Kill")),
        h("div", { class: "stage" }, h("span", {}, `${r.agent || "user"} · pid ${r.pid}`), h("span", { class: "mono" }, `${r.running_for}s`)),
        r.tail?.length ? h("pre", { class: "code", style: { maxHeight: "120px" } }, r.tail.join("\n")) : null)) : h("div", { class: "empty" }, "Nothing running."));
    } catch { /* ignore */ }
  }

  async function loadApps() {
    try {
      const rows = await get(`/api/desktop/apps?q=${encodeURIComponent(appSearch.value)}`);
      clear(apps, rows.slice(0, 120).map((a) => h("div", { class: "app-tile", title: a.comment || a.exec, onclick: async () => {
        const r = await tool("launch_application", { name: a.name }).catch((e) => ({ ok: false, error: e.message }));
        toast(r.ok ? (r.summary || `${a.name} launched`) : `Couldn't open ${a.name}`, r.ok ? "" : r.error, r.ok ? (r.verified ? "success" : "info") : "error");
      } }, h("div", { class: "ini" }, a.name.slice(0, 2).toUpperCase()), a.name)));
      if (!rows.length) clear(apps, h("div", { class: "empty" }, "No desktop applications found (is this a graphical session?)."));
    } catch (e) { clear(apps, h("div", { class: "empty" }, e.message)); }
  }
  appSearch.addEventListener("input", debounce(loadApps, 250));
  loadRunning(); loadApps();
  setTimeout(() => input.focus(), 50);
  return () => offs.forEach((o) => o());
}
