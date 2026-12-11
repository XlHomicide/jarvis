// Performance Monitor – real measurements, not guesses: startup time, tab-switch time, chat time-to-first-token,
// voice time-to-first-audio, and the existing system CPU/RAM/disk snapshot (reused from core/monitoring/monitor.py,
// not duplicated). Server-side numbers come from core/perf.py (/api/perf/*); client-side ones from perf.js and the
// voice timing voice.js already records (window.__lastSpeech).
import { get } from "./api.js";
import { bar, bytes, card, empty, h } from "./ui.js";
import * as perf from "./perf.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const fmtMs = (ms) => ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;

function statRow(label, value, note) {
  return h("div", { class: "row", style: "justify-content:space-between" },
    h("span", { class: "muted" }, label), h("span", {}, value, note ? h("small", { class: "muted" }, ` ${note}`) : null));
}

function serverSummaryCard(title, s, note) {
  if (!s) return card(title, empty("No data yet."));
  return card(title, h("div", { class: "col" },
    statRow("Average", fmtMs(s.avg_ms)), statRow("p95", fmtMs(s.p95_ms)), statRow("Worst", fmtMs(s.max_ms)),
    statRow("Samples", s.count), note ? h("div", { class: "muted", style: "font-size:12px" }, note) : null));
}

function clientListCard(title, items, note) {
  if (!items.length) return card(title, empty("No data yet – use the app a little, then come back."));
  const ms = items.map((i) => i.ms);
  const avg = Math.round(ms.reduce((a, b) => a + b, 0) / ms.length);
  const worst = Math.max(...ms);
  const cachedCount = items.filter((i) => i.cached).length;
  return card(title, h("div", { class: "col" },
    statRow("Average", fmtMs(avg)), statRow("Worst", fmtMs(worst)), statRow("Samples", items.length),
    cachedCount ? statRow("Instant (already mounted)", cachedCount) : null,
    note ? h("div", { class: "muted", style: "font-size:12px" }, note) : null));
}

export async function perfmon(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function paint() {
    let summary = {}, snap = null;
    try { summary = await get("/api/perf/summary"); } catch {}
    try { snap = await get("/api/system/snapshot"); } catch {}
    const tabs = perf.recent("tab");
    const speech = window.__lastSpeech;

    const startupCard = card("Startup", h("div", { class: "col" },
      statRow("This session's load time", fmtMs(perf.appReady()), "boot screen to interactive"),
      h("div", { class: "muted", style: "font-size:12px" },
        "Module/AI warm-up happens in the background after this – chats never wait for it.")));

    const tabCard = clientListCard("Tab switching", tabs,
      "First visit to a tab waits on its own data; every revisit this session is instant (kept mounted).");

    const chatCard = serverSummaryCard("Chat – time to first token (server)", summary.chat_ttft,
      "From the request reaching JARVIS to the first streamed word.");
    const chatTotalCard = serverSummaryCard("Chat – full reply (server)", summary.chat_total);
    const mem0Card = summary.mem0_context_timeout
      ? card("Memory recall timeouts", h("div", { class: "col" },
          statRow("Skipped (over 200ms)", summary.mem0_context_timeout.count),
          h("div", { class: "muted", style: "font-size:12px" },
            "Long-term memory lookup didn't block the reply – it was simply left out of that one message.")))
      : null;

    const voiceCard = card("Voice – time to first audio", speech
      ? h("div", { class: "col" },
          statRow("Last reply", fmtMs(speech.marks?.[0]?.started), "from your message to the first spoken word"),
          statRow("Segments spoken", speech.marks?.length || 0),
          statRow("Buffer underruns", speech.underruns || 0, speech.underruns ? "(waited for more audio)" : ""))
      : empty("Speak with JARVIS once to see this."));

    const sys = snap ? h("div", { class: "col" },
      statRow("CPU", `${snap.cpu.toFixed(0)}%`), bar(snap.cpu),
      statRow("RAM", `${snap.mem.percent.toFixed(0)}% · ${bytes(snap.mem.available)} free`), bar(snap.mem.percent),
      statRow("Disk", `${snap.disk.percent.toFixed(0)}% · ${bytes(snap.disk.free)} free`), bar(snap.disk.percent),
    ) : empty("Unavailable.");
    const sysCard = card("System (this machine)", sys);

    set(box,
      h("div", { class: "grid g2" }, startupCard, tabCard, chatCard, chatTotalCard, voiceCard, sysCard, mem0Card),
      h("div", { class: "muted", style: "font-size:12px" },
        "Measurements only – nothing here is simulated. External network/model latency can't be removed, only this app's own overhead."));
  }

  await paint();
  let timer = setInterval(paint, 4000);
  const cleanup = () => clearInterval(timer);
  cleanup.onHide = () => clearInterval(timer);
  cleanup.onShow = () => { clearInterval(timer); paint(); timer = setInterval(paint, 4000); };
  return cleanup;
}
