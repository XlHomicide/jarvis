// Conversation panel: streaming replies, live tool activity, push-to-talk, history.
import { api, get, on, post } from "../api.js";
import { store } from "../store.js";
import { h, icon, md, humanTool, clear, ago } from "../util.js";
import { pushToTalk } from "../voice-client.js";

const SUGGESTIONS = [
  "Good evening, JARVIS.",
  "How much space do I have left?",
  "Check all my bots",
  "What's using the most RAM?",
  "Open terminal",
  "Find duplicate JARVIS folders",
];

export function createChat() {
  const messages = h("div", { class: "messages", "aria-live": "polite" });
  const input = h("textarea", { rows: "1", placeholder: "Speak or type a command…", "aria-label": "Message JARVIS" });
  const micBtn = h("button", { class: "icon-btn mic-btn", title: "Hold to talk (Space when input empty)" }, icon("mic"));
  const sendBtn = h("button", { class: "icon-btn send-btn", title: "Send (Enter)" }, icon("send"));
  const convSelect = h("select", { title: "Conversation" });
  const newBtn = h("button", { class: "btn sm ghost", title: "New conversation" }, icon("plus"), "New");
  const panel = h("section", { class: "panel chat" },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "Conversation"), h("span", { class: "grow" }),
      h("div", { class: "chat-toolbar" }, convSelect, newBtn)),
    h("div", { class: "panel-body" }, messages, h("div", { class: "composer" }, micBtn, input, sendBtn)));

  const pending = new Map(); // request_id -> {el, body, chips, text}
  const optimistic = new Set();
  let activeRequest = null;
  const newId = () => [...crypto.getRandomValues(new Uint8Array(8))].map((b) => b.toString(16).padStart(2, "0")).join("");

  function scroll() { requestAnimationFrame(() => { messages.scrollTop = messages.scrollHeight; }); }

  function renderUser(text, origin) {
    const el = h("div", { class: "msg user" }, h("div", { class: "who" }, origin === "voice" ? "You · voice" : (origin === "remote" ? "You · remote" : "You")),
      h("div", { class: "bubble" }, text));
    messages.append(el);
    scroll();
  }

  function renderAssistant(content, meta = {}) {
    const body = h("div", { class: "md" });
    body.innerHTML = md(content || "");
    const chips = h("div", { class: "actions-strip" });
    for (const a of meta.actions || []) {
      const ok = /→ ok/.test(a);
      chips.append(h("span", { class: `chip ${ok ? "ok" : "fail"}`, title: a }, h("i", { class: "ic" }), h("span", {}, humanTool(a.split(" → ")[0]))));
    }
    const modeTag = meta.mode && meta.mode !== "ai" ? h("span", { class: "tag" }, meta.mode.replace("_", " ")) : null;
    const el = h("div", { class: "msg assistant" }, h("div", { class: "who" }, "JARVIS", modeTag), h("div", { class: "bubble" }, body, chips.childElementCount ? chips : null));
    messages.append(el);
    return { el, body, chips, text: content || "" };
  }

  function showWelcome() {
    clear(messages, h("div", { class: "empty" }, h("div", { class: "md" }, "Ready when you are. Try one of these:"),
      h("div", { class: "suggestions" }, SUGGESTIONS.map((s) => h("button", { class: "btn", onclick: () => send(s) }, s)))));
  }

  async function loadConversations(selectId) {
    try {
      const rows = await get("/api/conversations?limit=40");
      clear(convSelect, h("option", { value: "" }, "New conversation"),
        rows.map((r) => h("option", { value: r.id }, `${(r.title || "Conversation").slice(0, 40)} · ${ago(r.updated_at)}`)));
      convSelect.value = selectId || store.conversationId || "";
    } catch { /* not permitted for this device */ }
  }

  async function openConversation(id) {
    store.conversationId = id || null;
    try { localStorage.setItem("jarvis.conversation", id || ""); } catch { /* ignore */ }
    if (!id) { showWelcome(); return; }
    clear(messages, h("div", { class: "loading" }, "Loading conversation…"));
    try {
      const rows = await get(`/api/conversations/${id}/messages?limit=200`);
      clear(messages);
      for (const r of rows) {
        if (r.role === "user") renderUser(r.content, r.origin);
        else renderAssistant(r.content, r.meta || {});
      }
      if (!rows.length) showWelcome();
      scroll();
    } catch (e) { clear(messages, h("div", { class: "empty" }, `Couldn't load conversation: ${e.message}`)); }
  }

  async function send(text) {
    text = (text ?? input.value).trim();
    if (!text) return;
    input.value = "";
    autosize();
    if (messages.querySelector(".suggestions")) clear(messages);
    const isNew = !store.conversationId;
    if (isNew) {
      // id is chosen client-side so streamed events (which can beat the HTTP reply) are matched
      store.conversationId = newId();
      try { localStorage.setItem("jarvis.conversation", store.conversationId); } catch { /* ignore */ }
    }
    optimistic.add(text);
    renderUser(text, "ui");
    try {
      const r = await post("/api/chat", { message: text, conversation_id: store.conversationId });
      if (isNew) loadConversations(r.conversation_id);
      if (!pending.has(r.request_id) && !messages.querySelector(`[data-done="${r.request_id}"]`)) activeRequest = r.request_id;
      setBusy(!!activeRequest);
    } catch (e) {
      renderAssistant(`**I couldn't send that:** ${e.message}`, { mode: "error" });
    }
  }

  function setBusy(busy) {
    clear(sendBtn, icon(busy ? "stop" : "send"));
    sendBtn.title = busy ? "Cancel request" : "Send (Enter)";
  }

  function autosize() { input.style.height = "auto"; input.style.height = Math.min(160, input.scrollHeight) + "px"; }
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });
  sendBtn.addEventListener("click", () => {
    if (activeRequest) { post(`/api/chat/${activeRequest}/cancel`).catch(() => {}); return; }
    send();
  });
  newBtn.addEventListener("click", () => { convSelect.value = ""; openConversation(null); });
  convSelect.addEventListener("change", () => openConversation(convSelect.value || null));
  pushToTalk(micBtn, { onText: (t) => send(t), onState: (s) => micBtn.classList.toggle("listening", s === "listening") });

  // ---- live events
  on("chat.user", (d) => {
    if (d.conversation_id !== store.conversationId) return;
    if (optimistic.delete(d.content)) return;
    if (messages.querySelector(".suggestions")) clear(messages);
    renderUser(d.content, d.origin);
  });
  on("chat.start", (d) => {
    if (d.conversation_id !== store.conversationId) return;
    const p = renderAssistant("", {});
    p.body.classList.add("cursor");
    pending.set(d.request_id, p);
    activeRequest = d.request_id;
    setBusy(true);
    scroll();
  });
  on("chat.delta", (d) => {
    const p = pending.get(d.request_id);
    if (!p) return;
    p.text += d.delta;
    p.body.innerHTML = md(p.text);
    scroll();
  });
  on("chat.done", (d) => {
    const p = pending.get(d.request_id);
    if (d.request_id === activeRequest) { activeRequest = null; setBusy(false); }
    if (!p) {
      if (d.conversation_id === store.conversationId && !messages.querySelector(`[data-done="${d.request_id}"]`)) {
        const r = renderAssistant(d.content, d); r.el.dataset.done = d.request_id; scroll();
      }
      return;
    }
    pending.delete(d.request_id);
    p.body.classList.remove("cursor");
    p.body.innerHTML = md(d.content);
    p.el.dataset.done = d.request_id;
    if (d.mode && d.mode !== "ai") p.el.querySelector(".who").append(h("span", { class: "tag" }, d.mode.replace("_", " ")));
    scroll();
  });
  const chipsFor = new Map();
  on("tool.start", (d) => {
    const p = pending.get(d.request_id);
    if (!p) return;
    if (!p.chips.isConnected) p.el.querySelector(".bubble").append(p.chips);
    const chip = h("span", { class: `chip ${d.risk !== "low" ? "wait" : "run"}`, title: d.summary }, h("i", { class: "ic" }),
      h("span", {}, `${d.agent !== "jarvis" ? d.agent + " · " : ""}${humanTool(d.tool)}`));
    p.chips.append(chip);
    chipsFor.set(d.call_id, chip);
    scroll();
  });
  on("tool.end", (d) => {
    const chip = chipsFor.get(d.call_id);
    if (!chip) return;
    chip.className = `chip ${d.ok ? "ok" : "fail"}`;
    chip.title = d.ok ? (d.summary || "done") : (d.error || "failed");
    chipsFor.delete(d.call_id);
  });

  const saved = (() => { try { return localStorage.getItem("jarvis.conversation"); } catch { return null; } })();
  loadConversations(saved);
  openConversation(saved || null);
  return { el: panel, send, focus: () => input.focus(), input };
}

export async function cancelRequest(id) { return api("POST", `/api/chat/${id}/cancel`); }
