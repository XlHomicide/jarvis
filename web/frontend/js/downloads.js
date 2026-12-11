// Downloads – fetch a URL with live progress (size, speed, ETA), pause/resume, cancel, retry, checksum verification.
// Every number comes from core/downloads.py's real HTTP stream (download.progress events) – nothing here is simulated.
import { bus, get, post } from "./api.js";
import { ago, bar, bytes, card, duration, empty, form, h, pill, toast } from "./ui.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const STATUS = { completed: "ok", downloading: "info", queued: "", paused: "warning", failed: "error", cancelled: "" };

async function call(fn, okMsg) {
  try {
    const r = await fn();
    if (r && r.pending_approval) { toast({ title: "Approval requested", body: `Request #${r.approval_id}: approve it in Approvals.`, level: "warning" }, 9000); return null; }
    if (r && r.ok === false) { toast({ title: "Failed", body: r.error || r.detail || "See details", level: "error" }, 9000); return null; }
    if (okMsg) toast({ title: okMsg });
    return r;
  } catch (e) { toast({ title: "Error", body: e.message, level: "error" }, 9000); return null; }
}

export async function downloads(root) {
  const list = h("div", { class: "col" });
  const rows = new Map();   // id -> row data, kept live by download.progress events

  async function load() {
    const items = await get("/api/downloads");
    rows.clear();
    items.forEach((r) => rows.set(r.id, r));
    draw();
  }

  function draw() {
    const items = [...rows.values()].sort((a, b) => b.id - a.id);
    set(list, items.length ? items.map(downloadCard) : card(null, empty("No downloads yet. Click “+ Download…” or ask JARVIS to download a file.")));
  }

  function downloadCard(d) {
    const pct = d.total_bytes ? Math.round((d.downloaded_bytes / d.total_bytes) * 100) : null;
    const active = d.status === "downloading" || d.status === "queued";
    return card(null, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("h3", { style: { margin: 0, wordBreak: "break-all" } }, d.filename),
        pill(d.status, STATUS[d.status] || ""), h("span", { class: "muted", style: { marginLeft: "auto" } }, ago(d.started_at))),
      h("div", { class: "muted mono", style: { fontSize: "11px", wordBreak: "break-all" } }, d.url),
      pct !== null ? bar(pct) : (active ? bar(0) : null),
      h("div", { class: "row wrap muted", style: { fontSize: "12px" } },
        h("span", {}, `${bytes(d.downloaded_bytes)}${d.total_bytes ? ` / ${bytes(d.total_bytes)}` : ""}`),
        pct !== null ? h("span", {}, `${pct}%`) : null,
        d.status === "downloading" && d.speed_bps ? h("span", {}, `${bytes(d.speed_bps)}/s`) : null,
        d.status === "downloading" && d.eta_s ? h("span", {}, `ETA ${duration(d.eta_s)}`) : null,
        d.verified === 1 ? pill("checksum verified", "ok") : d.verified === 0 ? pill("checksum failed", "error") : null),
      d.error ? h("div", { class: "error-text", style: { color: "var(--err, #e55)" } }, "Error: ", d.error) : null,
      h("div", { class: "row wrap" },
        d.status === "downloading" ? btn("Pause", async () => { await call(() => post(`/api/downloads/${d.id}/pause`)); }, "sm") : null,
        (d.status === "paused" || d.status === "failed") ? btn("Resume", async () => { await call(() => post(`/api/downloads/${d.id}/resume`)); }, "sm ok") : null,
        d.status === "failed" ? btn("Retry", async () => { await call(() => post(`/api/downloads/${d.id}/retry`)); }, "sm ok") : null,
        (d.status === "downloading" || d.status === "queued" || d.status === "paused") ? btn("Cancel", async () => { await call(() => post(`/api/downloads/${d.id}/cancel`)); }, "sm danger") : null,
        d.status === "completed" ? h("span", { class: "muted" }, `Saved to ${d.dest}`) : null)));
  }

  async function addDownload() {
    const f = await form("Download a file", [
      { name: "url", label: "URL (http:// or https://)" },
      { name: "filename", label: "Save as (optional)" },
      { name: "sha256", label: "Expected SHA-256 (optional – verified after download)" },
    ], "Download");
    if (!f || !f.url) return;
    await call(() => post("/api/downloads", { url: f.url.trim(), filename: f.filename.trim() || null, sha256: f.sha256.trim() || null }), "Download started");
    load();
  }

  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Downloads"),
    h("div", { class: "sub" }, "Live progress from the real download – speed, ETA and size are measured, never simulated")),
    h("div", { class: "actions" }, btn("+ Download…", addDownload, "primary"))), list);

  const off = bus.on("download.progress", (d) => { rows.set(d.id, d); draw(); });
  await load();
  return () => off();
}
