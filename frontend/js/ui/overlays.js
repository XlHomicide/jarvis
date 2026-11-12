// Toasts, approval modal, confirmation dialog, notifications drawer.
import { post, on, del } from "../api.js";
import { store } from "../store.js";
import { h, clear, ago, icon, esc } from "../util.js";

let toastBox;
export function toast(title, body = "", level = "info", sticky = false) {
  if (!toastBox) { toastBox = h("div", { class: "toasts", role: "status" }); document.body.append(toastBox); }
  const el = h("div", { class: `toast ${level}` }, h("div", { class: "tt" }, title), body ? h("div", { class: "tb" }, body) : null);
  el.addEventListener("click", () => el.remove());
  toastBox.prepend(el);
  while (toastBox.children.length > 5) toastBox.lastChild.remove();
  if (!sticky) setTimeout(() => el.remove(), level === "error" || level === "critical" ? 12000 : 5500);
}

export function confirmDialog({ title, body, confirmText = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    const close = (v) => { ov.remove(); resolve(v); };
    const ov = h("div", { class: "overlay", onclick: (e) => { if (e.target === ov) close(false); } },
      h("section", { class: "panel modal" },
        h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, title)),
        h("div", { class: "panel-body" }, typeof body === "string" ? h("p", {}, body) : body),
        h("div", { class: "modal-foot" }, h("button", { class: "btn ghost", onclick: () => close(false) }, "Cancel"),
          h("button", { class: `btn ${danger ? "danger" : "primary"}`, onclick: () => close(true) }, confirmText))));
    document.body.append(ov);
    ov.querySelector(".btn:last-child").focus();
  });
}

export function promptDialog({ title, label, value = "", placeholder = "", type = "text" }) {
  return new Promise((resolve) => {
    const input = h("input", { type, value, placeholder });
    const close = (v) => { ov.remove(); resolve(v); };
    const ov = h("div", { class: "overlay" }, h("section", { class: "panel modal" },
      h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, title)),
      h("div", { class: "panel-body" }, h("label", { class: "field" }, h("span", {}, label), input)),
      h("div", { class: "modal-foot" }, h("button", { class: "btn ghost", onclick: () => close(null) }, "Cancel"),
        h("button", { class: "btn primary", onclick: () => close(input.value) }, "OK"))));
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") close(input.value); if (e.key === "Escape") close(null); });
    document.body.append(ov);
    input.focus();
  });
}

// --------------------------------------------------------------- approvals
let approvalOverlay = null;
let approvalTimer = null;

function renderApproval() {
  const pendingList = [...store.approvals.values()].sort((a, b) => a.created_at - b.created_at);
  if (!pendingList.length) { approvalOverlay?.remove(); approvalOverlay = null; clearInterval(approvalTimer); return; }
  const a = pendingList[0];
  const high = a.risk === "high";
  const canDecide = store.isOwner() || (store.principal?.scopes || []).includes("approve");
  const timerBar = h("i", { style: { width: "100%" } });
  const decide = async (approved, remember = null) => {
    try { await post(`/api/approvals/${a.id}`, { approved, remember }); }
    catch (e) { toast("Approval failed", e.message, "error"); }
  };
  const panel = h("section", { class: `panel modal approval ${high ? "high" : ""}`, role: "alertdialog", "aria-labelledby": "appr-title" },
    h("div", { class: "approval timer" }, timerBar),
    h("div", { class: "panel-head" },
      h("span", { class: "panel-title", id: "appr-title" }, "Authorisation required"),
      h("span", { class: "grow" }),
      h("span", { class: `tag risk-${a.risk}` }, `${a.risk} risk`),
      pendingList.length > 1 ? h("span", { class: "tag" }, `+${pendingList.length - 1} queued`) : null),
    h("div", { class: "panel-body" },
      h("div", { class: "dim" }, `${a.agent === "user" ? "You (HUD)" : (a.agent || "JARVIS") + " agent"} requests `, h("b", {}, a.tool.replace(/_/g, " ")),
        a.origin && a.origin !== "local" ? ` · origin: ${a.origin}` : ""),
      h("div", { class: "summary" }, a.summary),
      a.reasons?.length ? h("ul", { class: "dim", style: { margin: "0", paddingLeft: "18px", fontSize: "12.5px" } }, a.reasons.map((r) => h("li", {}, r))) : null,
      high ? h("div", { class: "callout err", style: { marginTop: "10px" } }, "High-risk action. Review carefully — this may be destructive or irreversible.") : null,
      !canDecide ? h("div", { class: "callout warn", style: { marginTop: "10px" } }, "This device can't approve actions. Approve on the laptop.") : null),
    h("div", { class: "modal-foot" },
      h("button", { class: "btn ghost", onclick: () => decide(false) }, "Deny"),
      a.can_remember && canDecide ? h("button", { class: "btn", onclick: () => decide(true, a.task_id ? "task" : "request") }, "Approve for this task") : null,
      canDecide ? h("button", { class: `btn ${high ? "danger" : "primary"}`, onclick: () => decide(true) }, high ? "Approve high-risk action" : "Approve") : null));
  if (!approvalOverlay) { approvalOverlay = h("div", { class: "overlay" }); document.body.append(approvalOverlay); }
  clear(approvalOverlay, panel);
  clearInterval(approvalTimer);
  const total = a.timeout_s || 180;
  approvalTimer = setInterval(() => {
    const left = Math.max(0, total - (Date.now() / 1000 - a.created_at));
    timerBar.style.width = `${(left / total) * 100}%`;
  }, 1000);
}
on("store.approvals", renderApproval);
on("store.reset", renderApproval);

// ----------------------------------------------------------- notifications
export function openNotifications() {
  const list = h("div");
  const render = () => {
    clear(list, store.notifications.length ? store.notifications.map((n) => h("div", { class: `notif ${n.read ? "" : "unread"}` },
      h("div", { class: "nt" }, `${n.title}${n.count > 1 ? ` (×${n.count})` : ""}`), n.body ? h("div", { class: "nb" }, n.body) : null,
      h("div", { class: "nd" }, `${n.level} · ${n.category} · ${ago(n.ts)}`))) : h("div", { class: "empty" }, "No notifications."));
  };
  render();
  const drawer = h("div", { class: "drawer" }, h("section", { class: "panel" },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "Notifications"), h("span", { class: "grow" }),
      h("button", { class: "btn sm ghost", onclick: async () => { await post("/api/notifications/read", {}); store.notifications.forEach((n) => (n.read = 1)); render(); document.dispatchEvent(new Event("jarvis:notif")); } }, "Mark all read"),
      store.isOwner() ? h("button", { class: "btn sm ghost", onclick: async () => { await del("/api/notifications"); store.notifications = []; render(); document.dispatchEvent(new Event("jarvis:notif")); } }, "Clear") : null,
      h("button", { class: "icon-btn", onclick: () => drawer.remove(), title: "Close" }, icon("close"))),
    h("div", { class: "panel-body" }, list)));
  document.body.append(drawer);
  const off = on("store.notifications", render);
  const obs = new MutationObserver(() => { if (!drawer.isConnected) { off(); obs.disconnect(); } });
  obs.observe(document.body, { childList: true });
}

on("notification", (n) => toast(n.title, n.body, n.level));
export { esc };
