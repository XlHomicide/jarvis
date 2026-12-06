// Security Centre – score and findings (with approved fixes), security timeline, JARVIS audit log, approvals, Face ID.
import { get, post } from "./api.js";
import { ago, card, empty, h, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const gap = () => h("div", { style: { height: "12px" } });
const CLS = { risk: "err", warn: "warn", info: "", ok: "ok", accepted: "" };
const LABEL = { risk: "risk", warn: "warning", info: "info", ok: "ok", accepted: "intended" };

export async function security(root) {
  let tab = (location.hash.split("?tab=")[1]) || "overview", gen = 0;
  const body = h("div");
  const tabs = h("div", { class: "tabs" }, [["overview", "Overview"], ["events", "Security events"], ["audit", "Audit log"], ["access", "Access & approvals"]]
    .map(([t, l]) => h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, l)));
  async function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    const my = ++gen, view = h("div");
    set(body, h("div", { class: "muted" }, "Checking…"));
    try { await ({ overview, events, audit, access })[tab](view, render); } catch (e) { set(view, empty(`Couldn't load: ${e.message}`)); }
    if (my === gen) set(body, view);
  }
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Security Centre"),
    h("div", { class: "sub" }, "Measured exposure, logins, root use, updates and JARVIS's audit trail – fixes only run with your approval"))), tabs, body);
  render();
}

async function overview(view, rerender, fresh = false) {
  const o = await get(`/api/security/overview${fresh ? "?fresh=true" : ""}`);
  const color = o.score >= 85 ? "var(--ok, #2fe39b)" : o.score >= 65 ? "var(--warn, #ffb547)" : "var(--err, #ff5a6e)";
  set(view,
    h("div", { class: "grid g4" },
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "SECURITY SCORE"), h("div", { style: { fontSize: "34px", fontWeight: 700, color } }, `${o.score}`),
        h("div", { class: "muted" }, `${o.grade} · checked ${ago(o.checked_at)}`)),
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "RISKS"), h("div", { style: { fontSize: "28px", fontWeight: 600 } }, o.counts.risk), h("div", { class: "muted" }, `${o.counts.warn} warnings`)),
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "SSH"), h("div", { style: { fontSize: "20px", fontWeight: 600 } }, o.ssh.running ? "Running" : "Off"),
        h("div", { class: "muted" }, o.ssh.running ? `password login: ${o.ssh.password_login} · root: ${o.ssh.root_login}` : "not listening")),
      h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, "FIREWALL"), h("div", { style: { fontSize: "20px", fontWeight: 600 } }, o.firewall.active.length ? o.firewall.active.join(", ") : "None active"),
        h("div", { class: "muted" }, "ufw / nftables / firewalld"))),
    gap(),
    card("Findings", h("div", { class: "list" }, o.findings.map((f) => h("div", { class: "item" },
      pill(LABEL[f.status], CLS[f.status]),
      h("div", { class: "grow" }, h("div", { class: "title" }, f.title), f.detail ? h("div", { class: "muted" }, f.detail) : null,
        f.accepted_reason ? h("div", { class: "muted" }, `Marked as intended: ${f.accepted_reason}`) : null, h("div", { class: "muted", style: { fontSize: "11px" } }, f.area)),
      f.status === "accepted" ? btn("Count it again", async () => { await post("/api/tools/execute", { tool: "security_unaccept_finding", args: { key: f.key } }); overview(view, rerender, true); }, "sm")
        : ["risk", "warn"].includes(f.status) ? btn("Intended", async () => {
          const reason = prompt(`Why is "${f.title}" intended?`); if (!reason) return;
          const r = await post("/api/tools/execute", { tool: "security_accept_finding", args: { key: f.key, reason } });
          if (r.ok) overview(view, rerender, true); else toast({ title: r.pending_approval ? `Approval needed (#${r.approval_id})` : "Not saved", body: r.error || r.message || "", level: "warning" });
        }, "sm") : null,
      f.fix ? btn(f.fix.label, async (e) => {
        e.target.disabled = true;
        const r = await post("/api/tools/execute", { tool: f.fix.tool, args: f.fix.args });
        if (r.ok) { toast({ title: "Done", body: f.fix.label }); overview(view, rerender, true); }
        else if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: "Approve it on the desktop (or with Face ID) – then press Re-check.", level: "warning" });
        else toast({ title: "Fix failed", body: r.error || r.message || "", level: "error" });
        e.target.disabled = false;
      }, "sm") : null))), btn("Re-check", () => overview(view, rerender, true), "sm")),
    gap(),
    h("div", { class: "grid g2" },
      card("Accounts", h("div", { class: "col" },
        h("div", {}, h("b", {}, "Users who can log in: "), o.accounts.login_users.map((u) => u.user).join(", ") || "–"),
        h("div", {}, h("b", {}, "Administrators (sudo): "), o.accounts.admins.join(", ") || "–"),
        h("div", { class: "muted" }, o.accounts.passwordless_sudo ? "JARVIS's account has passwordless sudo – each root action still needs your approval." : "sudo asks for a password."))),
      card("Updates", o.updates.available == null ? empty(o.updates.note || "Unknown") : h("div", { class: "col" },
        h("div", {}, h("b", {}, `${o.updates.available} packages`), " can be upgraded", o.updates.security ? ` (${o.updates.security} security)` : ""),
        o.updates.lists_age_days != null ? h("div", { class: "muted" }, `Package lists are ${o.updates.lists_age_days} days old.`) : null,
        o.updates.sample?.length ? h("div", { class: "muted mono", style: { fontSize: "12px" } }, o.updates.sample.join(", ") + (o.updates.available > o.updates.sample.length ? ", …" : "")) : null,
        h("div", { class: "muted", style: { fontSize: "12px" } }, "Upgrading is a big, slow job on this USB system – ask JARVIS (\"upgrade my system packages\") when you're ready; it needs your approval.")))));
}

async function events(view) {
  const ev = await get("/api/security/events?days=7");
  set(view, card("Last 7 days", ev.length ? h("table", { class: "table" }, h("tr", {}, ["When", "Type", "", "Event"].map((x) => h("th", {}, x))),
    ev.map((e) => h("tr", {}, h("td", { class: "muted", style: { whiteSpace: "nowrap" } }, e.ts ? ago(e.ts) : "–"), h("td", {}, e.kind), h("td", {}, e.level === "warn" ? pill("!", "warn") : null),
      h("td", { class: "mono", style: { fontSize: "12px" } }, e.text)))) : empty("No security events."),
    h("span", { class: "muted", style: { fontSize: "12px" } }, "sudo · SSH · JARVIS sign-ins · approvals")));
}

async function audit(view) {
  const q = h("input", { class: "input", placeholder: "Search action or parameters…" });
  const risk = h("select", { class: "input", style: { width: "auto" } }, ["", "safe", "moderate", "dangerous"].map((r) => h("option", { value: r }, r || "any risk")));
  const src = h("select", { class: "input", style: { width: "auto" } }, ["", "desktop", "remote", "voice", "api"].map((r) => h("option", { value: r }, r || "any device")));
  const box = h("div");
  async function load() {
    const p = new URLSearchParams({ limit: "300" }); if (q.value) p.set("q", q.value); if (risk.value) p.set("risk", risk.value); if (src.value) p.set("source", src.value);
    const rows = await get(`/api/security/audit?${p}`);
    set(box, rows.length ? h("table", { class: "table" }, h("tr", {}, ["When", "Action", "Risk", "Device", "Result", "Details"].map((x) => h("th", {}, x))),
      rows.map((r) => h("tr", {}, h("td", { class: "muted", style: { whiteSpace: "nowrap" } }, ago(r.created_at)), h("td", { class: "mono" }, r.action),
        h("td", {}, r.risk ? pill(r.risk, r.risk === "dangerous" ? "err" : r.risk === "moderate" ? "warn" : "") : ""), h("td", { class: "muted" }, r.source),
        h("td", {}, pill(r.status, r.status === "ok" ? "ok" : r.status === "error" ? "err" : "")), h("td", { class: "mono muted", style: { fontSize: "11px", maxWidth: "380px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }, title: r.params }, r.params)))) : empty("No matching actions."));
  }
  [risk, src].forEach((el) => el.addEventListener("change", load));
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") load(); });
  set(view, card("Everything JARVIS did", h("div", { class: "col" }, h("div", { class: "row wrap" }, q, risk, src, btn("Search", load, "sm")),
    h("div", { class: "muted", style: { fontSize: "12px" } }, "Every tool call – by voice, chat, button or agent – is recorded here with its risk level and the device it came from. Secrets are never logged."), box)));
  await load();
}

async function access(view) {
  const [ap, fid] = await Promise.all([get("/api/approvals?status=all").catch(() => get("/api/approvals")), get("/api/faceid").catch(() => null)]);
  const list = Array.isArray(ap) ? ap : ap.items || [];
  const devices = fid?.devices || fid?.credentials || [];
  set(view,
    h("div", { class: "grid g2" },
      card("Face ID devices", devices.length ? h("div", { class: "list" }, devices.map((d) => h("div", { class: "item" }, h("div", { class: "grow" }, h("div", { class: "title" }, d.name || "Device"),
        h("div", { class: "muted" }, `added ${ago(d.created_at)}${d.last_used ? ` · last used ${ago(d.last_used)}` : ""}`))))) : empty("No Face ID device enrolled."),
        btn("Manage in Settings", () => { location.hash = "#/settings"; }, "sm")),
      card("How approvals work", h("ul", {},
        h("li", {}, "Safe actions run immediately; moderate ones run on the desktop and need approval from the iPhone."),
        h("li", {}, "Dangerous actions (root, services, system files, installs, git push) always need your approval."),
        h("li", {}, "Root actions are approved only at the computer or with Face ID – never by a plain tap from a remote device."),
        h("li", {}, "No AI agent can approve its own request.")))),
    gap(),
    card("Recent approval decisions", list.length ? h("table", { class: "table" }, h("tr", {}, ["#", "Action", "Risk", "Status", "How", "When"].map((x) => h("th", {}, x))),
      list.slice(0, 60).map((a) => h("tr", {}, h("td", { class: "mono" }, a.id), h("td", { class: "mono" }, a.action), h("td", {}, pill(a.risk, a.risk === "dangerous" ? "err" : "warn")),
        h("td", {}, pill(a.status, a.status === "completed" ? "ok" : a.status === "pending" ? "warn" : a.status === "failed" ? "err" : "")), h("td", { class: "muted" }, a.decided_via || "–"),
        h("td", { class: "muted" }, ago(a.decided_at || a.created_at))))) : empty("No approvals yet."), btn("Open Approvals", () => { location.hash = "#/approvals"; }, "sm")));
}
