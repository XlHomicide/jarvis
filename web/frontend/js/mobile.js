// Mobile Command Centre – pair the iPhone, push notifications, approvals (Face ID for privileged ones), remote commands,
// running tasks, signed-in devices and approval history. The same screen works on the desktop and on the phone.
// Nothing here can approve by itself: every decision goes through /api/approvals or /api/faceid (see core/mobile.py).
import { authToken, bus, del, get, isDesktop, post, put } from "./api.js";
import { approveWithFaceId, faceIdCard, faceIdSupported } from "./faceid.js";
import { ago, card, empty, h, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const gap = () => h("div", { style: { height: "12px" } });
const tile = (label, value, sub, color) => h("div", { class: "card sys-tile" }, h("div", { class: "muted" }, label),
  h("div", { style: { fontSize: "20px", fontWeight: 600, color: color || "" } }, value), sub ? h("div", { class: "muted", style: { fontSize: "12px" } }, sub) : null);
const isIOS = /iPhone|iPad/.test(navigator.userAgent);
const standalone = window.matchMedia?.("(display-mode: standalone)").matches || navigator.standalone === true;
const errText = (e) => e?.message || String(e);

function u8(b64) {
  const s = atob(b64.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((b64.length + 3) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}

async function currentSub() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return reg ? reg.pushManager.getSubscription() : null;
}

async function enablePush() {
  if (!window.isSecureContext) throw new Error("Notifications need the secure tailnet address (https://…ts.net).");
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window))
    throw new Error(isIOS && !standalone ? "On iPhone: tap Share → Add to Home Screen, then open JARVIS from the new home-screen icon and try again."
      : "This browser can't receive push notifications.");
  const perm = await Notification.requestPermission();
  if (perm !== "granted") throw new Error("Notifications were not allowed. Turn them on in Settings → Notifications → JARVIS.");
  const reg = await navigator.serviceWorker.ready;
  const { key } = await get("/api/mobile/push/key");
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: u8(key) });
  return post("/api/mobile/push/subscribe", { subscription: sub.toJSON() });
}

async function disablePush() {
  const sub = await currentSub();
  if (sub) { await post("/api/mobile/push/unsubscribe", { endpoint: sub.endpoint }).catch(() => {}); await sub.unsubscribe(); }
}

export async function mobile(root) {
  const body = h("div");
  const execBox = h("div");
  let gen = 0, timer = null;
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Mobile Command Centre"),
    h("div", { class: "sub" }, isDesktop ? "Pair your iPhone, see what's connected, and approve from anywhere on your tailnet"
      : "Approve, command and monitor JARVIS from this phone – privileged requests need Face ID"))), body);

  async function render() {
    const my = ++gen;
    let o;
    try { o = await get("/api/mobile"); } catch (e) { if (my === gen) set(body, empty(`Couldn't load: ${errText(e)}`)); return; }
    if (my !== gen) return;
    const view = h("div");
    const parts = [status(o), gap()];
    if (o.pending.length || !isDesktop) parts.push(pendingCard(o, render), gap());
    parts.push(h("div", { class: "grid g2" }, isDesktop ? pairCard(o) : await thisDevice(o, render), commandCard()), gap());
    parts.push(execBox, gap());
    parts.push(devicesCard(o, render), gap(), tasksCard(o), gap(), historyCard(o));
    set(view, ...parts);
    set(body, view);
  }
  await render();
  const execOff = await deviceExecCard(execBox);
  const offs = [bus.on("approval.requested", render), bus.on("approval.decided", render), execOff];
  timer = setInterval(() => { if (!document.hidden) render(); }, 20000);
  return () => { offs.forEach((f) => f()); clearInterval(timer); };
}

function status(o) {
  const t = o.connection.tailscale;
  return h("div", { class: "grid g4" },
    tile("TAILSCALE", !t.installed ? "Not installed" : t.running ? "Connected" : (t.state || "Off"), t.name || "", t.running ? "var(--ok, #2fe39b)" : "var(--err, #ff5a6e)"),
    tile("SECURE ADDRESS", o.connection.url ? "Published on tailnet" : "Not published", o.connection.url || "tailscale serve is off – the iPhone can't reach JARVIS"),
    tile("PUBLIC INTERNET", t.funnel ? "EXPOSED (Funnel on)" : "Not exposed", t.funnel ? "Turn Funnel off: tailscale funnel off" : "Tailscale-only, Funnel off",
      t.funnel ? "var(--err, #ff5a6e)" : "var(--ok, #2fe39b)"),
    tile("PHONES ON TAILNET", `${(t.phones || []).filter((p) => p.online).length} online`, (t.phones || []).map((p) => `${p.name}${p.online ? "" : " (offline)"}`).join(", ") || "none seen"));
}

function pendingCard(o, rerender) {
  return card(`Waiting for approval (${o.pending.length})`, o.pending.length ? h("div", { class: "list" }, o.pending.map((a) => h("div", { class: "item" },
    h("div", { class: "grow" }, h("div", { class: "title" }, `#${a.id} ${a.action}`),
      h("div", { class: "muted" }, a.reason || ""), h("div", { class: "muted mono", style: { fontSize: "11px", wordBreak: "break-all" } }, JSON.stringify(a.params).slice(0, 300)),
      h("div", { class: "row wrap", style: { gap: "6px", marginTop: "4px" } }, pill(a.risk, a.risk === "dangerous" ? "err" : "warn"), pill(`from ${a.source}`),
        a.privileged ? pill(isDesktop ? "privileged" : "needs Face ID", "warn") : null, h("span", { class: "muted", style: { fontSize: "12px" } }, ago(a.created_at)))),
    h("div", { class: "col", style: { gap: "6px" } },
      btn(a.privileged && !isDesktop ? "Approve with Face ID" : "Approve", async (e) => {
        e.target.disabled = true;
        try {
          if (a.privileged && !isDesktop && !faceIdSupported()) throw new Error("Face ID needs the JARVIS app opened from its https address.");
          const r = a.privileged && !isDesktop ? await approveWithFaceId(a.id) : await post(`/api/approvals/${a.id}`, { approve: true });
          toast({ title: r.result.ok ? "Done" : "Ran, but failed", body: r.result.ok ? a.action : (r.result.error || ""), level: r.result.ok ? "info" : "error" });
        } catch (err) { toast({ title: "Not approved", body: errText(err), level: "error" }); }
        rerender();
      }, "ok sm"),
      btn("Reject", async () => { try { await post(`/api/approvals/${a.id}`, { approve: false }); toast({ title: "Rejected", body: a.action }); } catch (err) { toast({ title: "Error", body: errText(err), level: "error" }); } rerender(); }, "danger sm")))))
    : empty("Nothing is waiting for you."));
}

function pairCard(o) {
  const qr = h("div", { class: "mb-qr" });
  if (o.connection.url) fetchQR(qr);
  const fid = h("div");
  faceIdCard().then((c) => fid.replaceChildren(c));
  return card("Pair an iPhone", h("div", { class: "col" },
    h("ol", { class: "mb-steps" },
      h("li", {}, "Open the ", h("b", {}, "Tailscale"), " app on the iPhone and sign in to the same tailnet (it shows up under ", h("i", {}, "Phones on tailnet"), ")."),
      h("li", {}, o.connection.url ? ["Scan this code with the iPhone camera (or open ", h("span", { class: "mono" }, o.connection.url), ") and sign in with your JARVIS password."]
        : "JARVIS isn't published on the tailnet yet (tailscale serve) – the phone has nothing to open."),
      h("li", {}, "In Safari tap ", h("b", {}, "Share → Add to Home Screen"), ", then open JARVIS from that icon (iPhone notifications only work there)."),
      h("li", {}, "Add Face ID below with a one-time code, then open ", h("b", {}, "Mobile Command Centre"), " on the phone and tap ", h("b", {}, "Turn on notifications"), ".")),
    qr, fid));
}

async function fetchQR(box) {
  try {
    const r = await fetch("/api/mobile/qr", { headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {}, credentials: "same-origin" });
    if (!r.ok) return;
    const img = h("img", { alt: "QR code with JARVIS's tailnet address", src: URL.createObjectURL(await r.blob()) });
    box.replaceChildren(img);
  } catch { /* the address is shown in text as well */ }
}

async function thisDevice(o, rerender) {
  const sub = await currentSub().catch(() => null);
  const on = !!sub && o.push.subscriptions.length > 0;
  const prefs = o.push.prefs;
  const sw = (label, key) => h("label", { class: "switch" }, h("input", { type: "checkbox", checked: prefs[key], onchange: async (e) => {
    try { await put("/api/mobile/push/prefs", { [key]: e.target.checked }); } catch (err) { toast({ title: "Not saved", body: errText(err), level: "error" }); }
  } }), label);
  const fid = h("div");
  faceIdCard().then((c) => fid.replaceChildren(c));
  return h("div", { class: "col" }, card("This phone", h("div", { class: "col" },
    h("div", { class: "row wrap", style: { gap: "6px" } }, pill(on ? "notifications on" : "notifications off", on ? "ok" : ""),
      pill(o.faceid_devices.length ? "Face ID set up" : "no Face ID", o.faceid_devices.length ? "ok" : "warn"),
      isIOS && !standalone ? pill("open from the home-screen icon for notifications", "warn") : null),
    on ? h("div", { class: "row wrap" },
      btn("Send a test", async (e) => { e.target.disabled = true; try { const r = await post("/api/mobile/push/test", {}); toast({ title: "Test sent", body: `${r.sent} of ${r.results.length} device(s)` }); } catch (err) { toast({ title: "Test failed", body: errText(err), level: "error" }); } e.target.disabled = false; }, "sm"),
      btn("Turn off notifications", async () => { await disablePush(); rerender(); }, "sm"))
      : btn("Turn on notifications", async (e) => { e.target.disabled = true; try { await enablePush(); toast({ title: "Notifications on", body: "Approval requests will now reach this phone." }); } catch (err) { toast({ title: "Notifications", body: errText(err), level: "error" }); } rerender(); }, "primary"),
    h("div", { class: "col", style: { gap: "4px" } }, sw("Approval requests", "approvals"), sw("Other warnings and errors", "alerts")),
    h("div", { class: "muted", style: { fontSize: "12px" } }, "Notifications are end-to-end encrypted (Web Push); Apple only relays ciphertext."))), fid);
}

function commandCard() {
  const out = h("div", { class: "mb-reply" });
  const input = h("input", { class: "input", placeholder: "Tell JARVIS what to do…", enterkeyhint: "send" });
  const send = async () => {
    const text = input.value.trim(); if (!text) return;
    input.value = ""; input.disabled = true;
    set(out, h("div", { class: "muted" }, `You: ${text}`), h("div", { class: "muted" }, "JARVIS is working…"));
    try {
      const r = await post("/api/chat", { message: text, conversation_id: sessionStorage.getItem("mobile_conv") || undefined });
      if (r.conversation_id) sessionStorage.setItem("mobile_conv", r.conversation_id);
      set(out, h("div", { class: "muted" }, `You: ${text}`), h("div", { class: "mb-answer" }, r.reply || "(no reply)"),
        r.pending_approval || /approval/i.test(r.reply || "") ? h("div", { class: "muted", style: { fontSize: "12px" } }, "If it needs approval, it appears above.") : null);
    } catch (e) { set(out, h("div", { class: "muted" }, `You: ${text}`), h("div", { style: { color: "var(--err, #ff5a6e)" } }, errText(e))); }
    input.disabled = false; input.focus();
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  const quick = ["Serious Mode", "Normal Mode", "Serious Mode status", "How is the computer doing?", "What's running right now?", "Anything waiting for my approval?", "Summarise today's notifications"];
  return card("Remote command", h("div", { class: "col" }, h("div", { class: "row" }, input, btn("Send", send, "primary")),
    h("div", { class: "row wrap", style: { gap: "6px" } }, quick.map((q) => btn(q, () => { input.value = q; send(); }, "sm"))), out,
    h("div", { class: "muted", style: { fontSize: "12px" } }, "Same JARVIS, same rules: from the phone, anything beyond a safe action asks for approval.")));
}

// Minimal monitor for device command execution: automation on/off, the device a command is running on,
// the command itself, live output as it streams in, status/errors, the final result, and a stop control.
// This is a status view, not a second way to send commands – use "Remote command" above for that; JARVIS
// (not a hardcoded list) decides whether a request becomes a device_run, and this shows it happening.
async function deviceExecCard(box) {
  let job = null;
  const [auto, recent] = await Promise.all([
    get("/api/devices/mobile-automation").catch(() => ({ enabled: false })),
    get("/api/devices/jobs/history?limit=1").catch(() => []),
  ]);
  if (recent.length) job = recent[0];
  const stPill = (s) => pill(s, s === "done" ? "ok" : s === "failed" || s === "error" ? "err" : s === "cancelled" ? "" : "warn");

  function draw() {
    const autoRow = h("div", { class: "row", style: { gap: "10px" } },
      h("label", { class: "switch", title: auto.enabled ? "On" : "Off" }, h("input", { type: "checkbox", checked: auto.enabled, onchange: async (e) => {
        try { const r = await put("/api/devices/mobile-automation", { enabled: e.target.checked }); auto.enabled = r.enabled; } catch (err) { toast({ title: "Not saved", body: errText(err), level: "error" }); }
        e.target.checked = auto.enabled; draw();
      } }), h("span")),
      h("span", {}, auto.enabled ? "Automation on" : "Automation off"));
    if (!job) { set(box, card("Device execution", h("div", { class: "col" }, autoRow, empty("No device commands yet.")))); return; }
    const result = job.result || {};
    const running = job.status === "queued" || job.status === "claimed";
    set(box, card("Device execution", h("div", { class: "col" }, autoRow,
      h("div", { class: "row wrap", style: { gap: "8px" } }, stPill(job.status), h("span", { class: "muted" }, job.device_id),
        job.created_at ? h("span", { class: "muted", style: { fontSize: "12px" } }, ago(job.created_at)) : null),
      h("div", { class: "mono", style: { fontSize: "12px", wordBreak: "break-all" } }, (job.script || "").slice(0, 200)),
      (result.stdout || result.stderr) ? h("pre", { class: "mb-reply", style: { maxHeight: "220px", overflow: "auto" } }, (result.stdout || "") + (result.stderr ? "\n" + result.stderr : "")) : null,
      job.error ? h("div", { style: { color: "var(--err, #ff5a6e)" } }, job.error) : null,
      running ? h("div", {}, btn("Stop", async () => { try { await post(`/api/devices/jobs/${job.id}/cancel`); toast({ title: "Stop requested" }); } catch (err) { toast({ title: "Error", body: errText(err), level: "error" }); } }, "danger sm")) : null)));
  }
  draw();

  const off = bus.on("device.job", async (j) => {
    if (job && j.id === job.id) {
      job = { ...job, status: j.status, result: j.status === "running" ? { stdout: j.stdout, stderr: j.stderr, partial: true } : job.result };
      if (j.status !== "running") { // finished one way or another – refetch for the authoritative final result
        try { const [latest] = await get("/api/devices/jobs/history?limit=1"); if (latest && latest.id === j.id) job = latest; } catch { /* keep what we had */ }
      }
    } else if (!job || j.id > job.id) {
      try { const [latest] = await get("/api/devices/jobs/history?limit=1"); if (latest) job = latest; } catch { /* ignore */ }
    }
    draw();
  });
  return off;
}

function devicesCard(o, rerender) {
  const rows = o.sessions.map((s) => h("tr", {},
    h("td", {}, h("b", {}, s.device || "Device"), s.id === o.this_session ? pill("this device", "ok") : null),
    h("td", {}, s.online ? pill("online", "ok") : h("span", { class: "muted" }, ago(s.last_seen))),
    h("td", { class: "muted mono", style: { fontSize: "12px" } }, s.ip || "–"),
    h("td", {}, s.push ? pill("on", "ok") : h("span", { class: "muted" }, "off")),
    h("td", { class: "muted" }, ago(s.first_seen)),
    h("td", {}, isDesktop ? btn("Sign out", async () => {
      if (!confirm(`Sign ${s.device} out of JARVIS? It will need the password again.`)) return;
      try { await post(`/api/mobile/sessions/${s.id}/sign-out`, {}); toast({ title: "Signed out", body: s.device }); } catch (e) { toast({ title: "Error", body: errText(e), level: "error" }); }
      rerender();
    }, "danger sm") : null)));
  return card("Signed-in devices", h("div", { class: "col" },
    rows.length ? h("table", { class: "table" }, h("tr", {}, ["Device", "Seen", "Address", "Notifications", "First seen", ""].map((x) => h("th", {}, x))), rows)
      : empty("No phone or other remote device has used JARVIS in the last week."),
    o.push.subscriptions.length ? h("div", { class: "col", style: { gap: "4px" } }, h("b", {}, "Devices that get notifications"),
      o.push.subscriptions.map((p) => h("div", { class: "row wrap", style: { gap: "8px" } }, h("span", {}, p.device || "Device"),
        h("span", { class: "muted", style: { fontSize: "12px" } }, `added ${ago(p.created_at)}${p.last_ok ? ` · last delivered ${ago(p.last_ok)}` : ""}${p.failures ? ` · ${p.failures} failed` : ""}`),
        isDesktop ? btn("Stop", async () => { await del(`/api/mobile/push/${p.id}`); rerender(); }, "sm") : null))) : null,
    h("div", { class: "row wrap" }, isDesktop && rows.length ? btn("Sign out every remote device", async () => {
      if (!confirm("Sign every phone and remote browser out of JARVIS?")) return;
      const r = await post("/api/mobile/sessions/sign-out-all", {}); toast({ title: "Signed out", body: `${r.signed_out} device(s)` }); rerender();
    }, "danger sm") : null,
      h("span", { class: "muted", style: { fontSize: "12px" } }, isDesktop ? "Signing out revokes the device's login at once." : "Signing other devices out is done on the desktop."))));
}

function tasksCard(o) {
  const t = o.tasks;
  const st = (s) => pill(s, s === "ok" || s === "done" || s === "finished" ? "ok" : s === "running" ? "warn" : s === "error" || s === "failed" ? "err" : "");
  return h("div", { class: "grid g2" },
    card("Background jobs", t.jobs.length ? h("div", { class: "list" }, t.jobs.map((j) => h("div", { class: "item" }, st(j.status),
      h("div", { class: "grow" }, h("div", { class: "mono", style: { fontSize: "12px", wordBreak: "break-all" } }, (j.command || "").slice(0, 160)),
        h("div", { class: "muted", style: { fontSize: "12px" } }, `#${j.id} · started ${ago(j.started_at)}${j.exit_code != null ? ` · exit ${j.exit_code}` : ""}`)))))
      : empty("No background jobs.")),
    card("Automations and agent actions", h("div", { class: "col" },
      t.automations.length ? h("div", { class: "list" }, t.automations.map((r) => h("div", { class: "item" }, st(r.status.startsWith("waiting") ? "waiting" : r.status),
        h("div", { class: "grow" }, h("div", {}, r.name || `Automation #${r.automation_id}`), h("div", { class: "muted", style: { fontSize: "12px" } }, `${ago(r.ts)} · ${r.reason || ""}`))))) : h("div", { class: "muted" }, "No automation runs yet."),
      t.agent_runs.length ? h("table", { class: "table" }, t.agent_runs.map((r) => h("tr", {}, h("td", { class: "mono", style: { fontSize: "12px" } }, r.tool), h("td", { class: "muted" }, r.agent),
        h("td", {}, st(r.status)), h("td", { class: "muted" }, ago(r.created_at))))) : null)));
}

function historyCard(o) {
  return card("Approval history", o.history.length ? h("table", { class: "table" }, h("tr", {}, ["#", "Action", "Risk", "Result", "Asked from", "Decided", "When"].map((x) => h("th", {}, x))),
    o.history.map((a) => h("tr", {}, h("td", { class: "mono" }, a.id), h("td", { class: "mono" }, a.action), h("td", {}, pill(a.risk, a.risk === "dangerous" ? "err" : "warn")),
      h("td", {}, pill(a.status, a.status === "completed" ? "ok" : a.status === "failed" ? "err" : "")), h("td", { class: "muted" }, a.source || "–"),
      h("td", { class: "muted" }, a.decided_via ? `${a.decided_via}${a.decided_by ? ` · ${a.decided_by}` : ""}` : "–"),
      h("td", { class: "muted" }, ago(a.decided_at || a.created_at))))) : empty("No decisions yet."));
}
