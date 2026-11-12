// Startup and shutdown sequences. The boot log reflects the REAL subsystem status from /api/status.
import { h } from "../util.js";
import { Reactor } from "./reactor.js";

const NAMES = {
  database: "Core database", security: "Security & permissions", memory: "Memory banks", ai: "AI cortex",
  desktop: "Desktop interface", monitor: "System telemetry", plugins: "Integrations", bots: "Bot supervisor",
  voice: "Voice subsystem", backups: "Backup scheduler", agents: "Agent network", tools: "Tool registry",
};

function resText(st) {
  const s = st.status;
  const cls = s === "ok" ? "ok" : (s === "disabled" ? "faint" : (s === "degraded" ? "warn" : "danger"));
  const label = s === "ok" ? "ONLINE" : s.toUpperCase();
  return h("span", { class: `res ${cls}` }, label);
}

export async function runBoot(statusPromise, { animate = true } = {}) {
  const overlay = h("div", { class: "boot" });
  const canvas = h("canvas");
  const log = h("div", { class: "boot-log" });
  const skip = h("div", { class: "boot-skip" }, animate ? "click or press esc to skip" : "");
  overlay.append(h("div", { class: "boot-inner" }, canvas, h("div", { class: "boot-title" }, "JARVIS"),
    h("div", { class: "boot-sub" }, "Personal AI Operating System"), log, skip));
  document.body.append(overlay);
  const reactor = new Reactor(canvas);
  reactor.setState("booting");
  let skipped = !animate;
  const doSkip = () => { skipped = true; };
  overlay.addEventListener("click", doSkip);
  const keyh = (e) => { if (e.key === "Escape") doSkip(); };
  window.addEventListener("keydown", keyh);
  const wait = (ms) => new Promise((r) => setTimeout(r, skipped ? 0 : ms));

  const line = (label, res) => {
    const el = h("div", { class: "ln" }, h("span", { class: "lbl" }, label), res || h("span", { class: "res faint" }, "…"));
    log.append(el);
    while (log.children.length > 12) log.firstChild.remove();
    return el;
  };
  line("Establishing secure link", h("span", { class: "res ok" }, "OK"));
  await wait(250);
  let status;
  try {
    status = await statusPromise;
  } catch (e) {
    line("Authentication", h("span", { class: "res danger" }, "FAILED"));
    await wait(600);
    finish();
    throw e;
  }
  for (const [key, st] of Object.entries(status.subsystems || {})) {
    const el = line(`${NAMES[key] || key}${st.detail ? " — " + st.detail : ""}`);
    await wait(130);
    el.lastChild.replaceWith(resText(st));
  }
  const bad = Object.values(status.subsystems || {}).filter((s) => !["ok", "disabled"].includes(s.status)).length;
  line(bad ? `${bad} subsystem(s) degraded — core functions available` : "All systems operational",
    h("span", { class: `res ${bad ? "warn" : "ok"}` }, bad ? "READY" : "ONLINE"));
  await wait(650);
  finish();
  function finish() {
    window.removeEventListener("keydown", keyh);
    overlay.classList.add("done");
    setTimeout(() => { reactor.running = false; overlay.remove(); }, 800);
  }
  return status;
}

export async function runShutdown(message = "JARVIS OFFLINE") {
  const overlay = h("div", { class: "boot" });
  const canvas = h("canvas");
  const text = h("div", { class: "shutdown-text" }, "Powering down");
  overlay.append(h("div", { class: "boot-inner" }, canvas, text));
  document.body.append(overlay);
  const reactor = new Reactor(canvas);
  reactor.build = 1;
  reactor.setState("processing");
  await new Promise((r) => setTimeout(r, 500));
  await reactor.shutdown();
  text.textContent = message;
  return overlay;
}
