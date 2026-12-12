// Mini JARVIS assistant – a permanent corner overlay on the City view, wired to the REAL backend (voice.js,
// mic.js, /api/chat). Every state shown (idle/listening/thinking/executing/speaking/error) comes from a real
// signal already used elsewhere (voice.state, chat.thinking, chat.tool, a real send failure) – nothing here is a
// hardcoded fake state. Expand opens the real Command Hub chat (reuse, not rebuilt); minimise just hides the
// panel without losing the conversation.
import { bus, post } from "./api.js";
import { h, toast } from "./ui.js";
import { voice } from "./voice.js";
import { enter } from "./jarvis3d.js";

const LABEL = { idle: "JARVIS", listening: "Listening…", wake: "Listening for “JARVIS”", thinking: "Thinking…", speaking: "Speaking…", error: "Error" };

export function createCityAssistant(root) {
  let cid = Number(sessionStorage.getItem("jarvis_cid")) || null;
  let minimized = localStorage.getItem("jarvis_assistant_min") === "1";
  let state = voice.state || "idle", busyTool = null, errTimer = null;

  const core = h("div", { class: "ja-core" });
  const label = h("div", { class: "ja-label" }, "");
  const reply = h("div", { class: "ja-reply", hidden: true });
  const input = h("input", { class: "ja-input", placeholder: "Type a command…" });
  const micBtn = h("button", { class: "ja-btn", title: "Voice" }, "\u{1F3A4}");
  const sendBtn = h("button", { class: "ja-btn", title: "Send" }, "➤");
  const expandBtn = h("button", { class: "ja-btn", title: "Open full assistant" }, "⤢");
  const minBtn = h("button", { class: "ja-btn", title: "Minimise" }, "—");
  const panel = h("div", { class: "ja-panel" }, h("div", { class: "ja-row" }, input, micBtn, sendBtn), reply);
  const widget = h("div", { class: "ja-widget" }, h("div", { class: "ja-head", onclick: () => { if (minimized) { minimized = false; localStorage.setItem("jarvis_assistant_min", "0"); paint(); } } },
    core, label, h("div", { class: "ja-head-btns" }, expandBtn, minBtn)), panel);
  root.append(widget);

  function paint() {
    widget.classList.toggle("minimized", minimized);
    widget.dataset.state = state;
    label.textContent = state === "executing" && busyTool ? `Running ${busyTool}…` : LABEL[state] || state;
    minBtn.textContent = minimized ? "▢" : "—"; minBtn.title = minimized ? "Expand" : "Minimise";
  }
  function setState(s) { state = s; paint(); }

  async function ensureCid() { if (cid) return cid; cid = (await post("/api/conversations")).id; sessionStorage.setItem("jarvis_cid", cid); return cid; }
  async function send(text, viaVoice = false) {
    text = (text || "").trim(); if (!text) return;
    input.value = ""; await ensureCid();
    const idleState = voice.state === "wake" ? "wake" : "idle";
    if (voice.state !== "listening" && voice.state !== "wake") setState("thinking");
    reply.hidden = false; reply.textContent = "";
    try {
      const r = await post("/api/chat", { message: text, conversation_id: cid, voice: viaVoice, speak: false });
      reply.textContent = r.reply || ""; clearTimeout(reply._t); reply._t = setTimeout(() => { reply.hidden = true; }, 15000);
    } catch (e) {
      setState("error"); clearTimeout(errTimer); errTimer = setTimeout(() => setState(voice.state || idleState), 4000);
      toast({ title: "Assistant", body: e.message, level: "error" });
    } finally { busyTool = null; if (state === "thinking" || state === "executing") setState(voice.state || idleState); }
  }
  const toggleMic = async () => {
    try { if (voice.mode === "push") { voice.close(); return; } await voice.start("push"); }
    catch (e) { toast({ title: "Microphone", body: e.message, level: "error" }); }
  };
  voice.onTranscript = (text) => send(text, true);
  micBtn.addEventListener("click", toggleMic);
  sendBtn.addEventListener("click", () => send(input.value));
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); send(input.value); } });
  expandBtn.addEventListener("click", () => enter("command"));
  minBtn.addEventListener("click", () => { minimized = !minimized; localStorage.setItem("jarvis_assistant_min", minimized ? "1" : "0"); paint(); });

  const offs = [
    bus.on("voice.state", (s) => { if (state !== "error" && state !== "executing") setState(s); }),
    bus.on("chat.thinking", (d) => { if (d.conversation_id !== cid) return; if (d.state === "start") setState("thinking"); else if (state === "thinking") setState(voice.state || "idle"); }),
    bus.on("chat.tool", (d) => { if (d.conversation_id !== cid) return; busyTool = (d.tool || "").replaceAll("_", " "); setState("executing"); }),
    bus.on("chat.delta", (d) => { if (d.conversation_id === cid && !d.reset) { reply.hidden = false; reply.textContent += d.text; } }),
  ];
  paint();
  return { dispose() { offs.forEach((f) => f()); voice.onTranscript = null; widget.remove(); } };
}
