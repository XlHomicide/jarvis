// The main HUD: system dashboard | core visualiser + conversation | agents + tasks.
import { on } from "../api.js";
import { store } from "../store.js";
import { h } from "../util.js";
import { Reactor, stateLabel } from "../hud/reactor.js";
import { createChat } from "../ui/chat.js";
import { agentsPanel, systemPanel, tasksPanel } from "../ui/panels.js";

let chat = null;
let reactor = null;

export function render(container) {
  const canvas = h("canvas", { "aria-hidden": "true" });
  const stateEl = h("div", { class: "core-state" }, "Standing by");
  const detailEl = h("div", { class: "core-detail" }, "");
  chat = chat || createChat();
  const view = h("div", { class: "command" },
    h("div", { class: "col left" }, systemPanel()),
    h("div", { class: "center" }, h("div", { class: "core" }, canvas, h("div", { class: "core-status" }, stateEl, detailEl)), chat.el),
    h("div", { class: "col right" }, agentsPanel(), tasksPanel()));
  container.append(view);
  reactor = new Reactor(canvas);

  let thinking = false;
  const update = () => {
    let s = store.voice?.state || "idle";
    if (["off", "ptt_only"].includes(s)) s = "idle";
    if (thinking && !["listening", "speaking"].includes(s)) s = "processing";
    if (!store.connected) s = "offline";
    if (store.emergency) s = "error";
    reactor.setState(s);
    stateEl.textContent = store.emergency ? "Emergency stop" : stateLabel(s);
    const activeTask = [...store.tasks.values()].find((t) => ["planning", "running", "validating"].includes(t.status));
    detailEl.textContent = store.emergency ? "All automation halted" : (activeTask ? `${activeTask.title} — ${activeTask.stage}` : (store.voice?.detail && s !== "idle" ? store.voice.detail : (store.ai?.configured ? `AI cortex: ${store.ai.model}` : "Offline command mode — add an OpenAI key in Settings")));
  };
  const offs = [
    on("store.voice", update), on("store.reset", update), on("store.connection", update), on("store.tasks", update), on("store.emergency", update),
    on("chat.start", () => { thinking = true; update(); }),
    on("chat.done", () => { thinking = false; update(); }),
    on("voice.level", (d) => reactor.setLevel(d.level)),
  ];
  update();
  return () => { offs.forEach((f) => f()); reactor.running = false; };
}

export function focusChat() { chat?.focus(); }
