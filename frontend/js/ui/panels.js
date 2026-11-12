// Command-centre side panels: system dashboard, agent network, task monitor.
import { get, on, post } from "../api.js";
import { store } from "../store.js";
import { h, clear, bytes, rate, dur, md, stateClass, tag } from "../util.js";
import { toast } from "./overlays.js";

function gauge(name) {
  const C = 2 * Math.PI * 42;
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  const mk = (cls, extra = {}) => {
    const c = document.createElementNS(svgNS, "circle");
    c.setAttribute("cx", "50"); c.setAttribute("cy", "50"); c.setAttribute("r", "42"); c.setAttribute("fill", "none");
    c.setAttribute("class", cls);
    for (const [k, v] of Object.entries(extra)) c.setAttribute(k, v);
    return c;
  };
  svg.append(mk("tick", { r: "48", "stroke-width": "1", "stroke-dasharray": "1 5.3" }), mk("bg", { "stroke-width": "6" }),
    mk("fg", { "stroke-width": "6", "stroke-linecap": "round", "stroke-dasharray": `${C}`, "stroke-dashoffset": `${C}` }));
  const val = h("div", { class: "val mono" }, "—");
  const el = h("div", { class: "gauge" }, svg, h("div", { class: "label" }, h("div", {}, val, h("div", { class: "name" }, name))));
  return {
    el,
    set(pct, text, warnAt = 80, errAt = 92) {
      const p = Math.max(0, Math.min(100, pct || 0));
      svg.querySelector(".fg").setAttribute("stroke-dashoffset", `${C * (1 - p / 100)}`);
      el.classList.toggle("warn", p >= warnAt && p < errAt);
      el.classList.toggle("err", p >= errAt);
      val.innerHTML = text;
    },
  };
}

function sparkline(canvas, series, color) {
  const dpr = Math.min(devicePixelRatio || 1, 2);
  const w = canvas.clientWidth, hgt = canvas.clientHeight;
  if (!w) return;
  canvas.width = w * dpr; canvas.height = hgt * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const all = series.flat();
  const max = Math.max(1, ...all);
  const rgb = getComputedStyle(document.documentElement).getPropertyValue("--accent-rgb").trim();
  series.forEach((s, idx) => {
    if (s.length < 2) return;
    ctx.beginPath();
    s.forEach((v, i) => {
      const x = (i / (s.length - 1)) * w, y = hgt - (v / max) * (hgt - 4) - 2;
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.strokeStyle = idx === 0 ? `rgba(${rgb},0.9)` : (color || "rgba(47,125,255,0.9)");
    ctx.lineWidth = 1.5;
    ctx.stroke();
    if (idx === 0) { ctx.lineTo(w, hgt); ctx.lineTo(0, hgt); ctx.fillStyle = `rgba(${rgb},0.08)`; ctx.fill(); }
  });
}

export function systemPanel() {
  const cpu = gauge("CPU"), mem = gauge("MEMORY");
  const temp = h("span", { class: "mono" }, "—"), load = h("span", { class: "mono" }, "—"), up = h("span", { class: "mono" }, "—");
  const swap = h("span", { class: "mono" }, "—"), bat = h("span", { class: "mono" }, "—");
  const disks = h("div");
  const spark = h("canvas", { class: "spark" });
  const netTxt = h("div", { class: "stat-row" }, h("span", { class: "k" }, "Net ↓ / ↑"), h("span", { class: "mono" }, "—"));
  const svc = h("div", { class: "mini-list" });
  const panel = h("section", { class: "panel", style: { flex: "1" } },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "System"), h("span", { class: "grow" }), h("span", { class: "dot ok", title: "live" })),
    h("div", { class: "panel-body" },
      h("div", { class: "gauges" }, cpu.el, mem.el),
      h("div", { style: { marginTop: "8px" } },
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Temperature"), temp),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Load avg"), load),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Swap"), swap),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Battery"), bat),
        h("div", { class: "stat-row" }, h("span", { class: "k" }, "Uptime"), up)),
      h("div", { class: "panel-title", style: { margin: "14px 0 8px", fontSize: "11px" } }, "Storage"), disks,
      h("div", { class: "panel-title", style: { margin: "12px 0 6px", fontSize: "11px" } }, "Network"), spark, netTxt,
      h("div", { class: "panel-title", style: { margin: "12px 0 6px", fontSize: "11px" } }, "Bots & services"), svc));

  function render(m) {
    if (!m) return;
    cpu.set(m.cpu.percent, `${Math.round(m.cpu.percent)}<small>%</small>`, 75, 92);
    mem.set(m.memory.percent, `${Math.round(m.memory.percent)}<small>%</small>`, 80, 92);
    temp.textContent = m.cpu.temperature_c != null ? `${m.cpu.temperature_c}°C` : "n/a";
    temp.className = "mono " + (m.cpu.temperature_c > 85 ? "danger" : m.cpu.temperature_c > 75 ? "warn" : "");
    load.textContent = (m.cpu.load || []).join(" · ") || "—";
    swap.textContent = m.swap.total ? `${bytes(m.swap.used)} / ${bytes(m.swap.total)}` : "none";
    bat.textContent = m.battery ? `${Math.round(m.battery.percent)}% ${m.battery.plugged ? "⚡" : ""}` : "n/a";
    up.textContent = dur(m.uptime_s);
    clear(disks, m.disks.slice(0, 5).map((d) => {
      const cls = d.percent >= 92 ? "err" : d.percent >= 85 ? "warn" : "";
      return h("div", { class: "disk" }, h("div", { class: "top" }, h("span", { class: "path", title: d.device }, d.mount + (d.removable ? " ⏏" : "")),
        h("span", { class: "mono dim" }, `${bytes(d.free)} free`)), h("div", { class: `bar ${cls}` }, h("i", { style: { width: `${d.percent}%` } })));
    }));
    netTxt.lastChild.textContent = `${rate(m.network.rx_bps)} / ${rate(m.network.tx_bps)}`;
    sparkline(spark, [store.history.rx, store.history.tx]);
  }
  async function loadServices() {
    try {
      const bots = await get("/api/bots");
      const rows = bots.map((b) => h("div", { class: "row" }, h("span", { class: `dot ${b.state === "online" ? "ok" : b.state === "degraded" ? "warn" : "err"}` }),
        h("span", { class: "name" }, b.name), h("span", { class: "dim mono" }, b.state)));
      const dk = await get("/api/system/docker").catch(() => null);
      if (dk?.available) rows.push(h("div", { class: "row" }, h("span", { class: "dot ok" }), h("span", { class: "name" }, "Docker"), h("span", { class: "dim mono" }, `${dk.running}/${dk.total} up`)));
      clear(svc, rows.length ? rows : h("div", { class: "faint", style: { fontSize: "12px" } }, "No bots registered yet."));
    } catch { clear(svc, h("div", { class: "faint" }, "—")); }
  }
  on("store.metrics", render);
  on("store.reset", () => { render(store.metrics); loadServices(); });
  on("bot.status", loadServices);
  setInterval(loadServices, 30000);
  render(store.metrics);
  return panel;
}

export function agentsPanel() {
  const list = h("div");
  const count = h("small", {}, "");
  const panel = h("section", { class: "panel", style: { flex: "1.1" } },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "Agent network", count)), h("div", { class: "panel-body" }, list));
  function render() {
    const agents = [...store.agents.values()];
    const active = agents.filter((a) => ["thinking", "acting", "waiting_approval"].includes(a.state)).length;
    count.textContent = `${active} active · ${agents.length}`;
    clear(list, agents.map((a) => h("div", { class: `agent ${a.state || "idle"}`, title: a.description || "" },
      h("span", { class: "light" }), h("span", { class: "t" }, a.title || a.name),
      h("span", { class: "cnt", title: "runs / tool calls" }, `${a.runs || 0}/${a.tool_calls || 0}`),
      h("span", { class: "act" }, a.state && a.state !== "idle" ? `${a.state.replace("_", " ")} — ${a.activity || ""}` : (a.enabled === false ? "disabled" : "standing by")))));
  }
  on("store.agents", render);
  on("store.reset", render);
  render();
  return panel;
}

export function taskCard(t, { expanded = false } = {}) {
  const pct = Math.round((t.progress || 0) * 100);
  const active = ["queued", "planning", "running", "validating"].includes(t.status);
  return h("div", { class: "task-card" },
    h("div", { class: "head" }, h("span", { class: "title", title: t.goal }, t.title), tag(t.status, stateClass(t.status)),
      active ? h("button", { class: "btn sm ghost", onclick: async () => { try { await post(`/api/tasks/${t.id}/cancel`); } catch (e) { toast("Cancel failed", e.message, "error"); } } }, "Cancel") : null),
    h("div", { class: "stage" }, h("span", {}, t.active_agent ? `${t.active_agent} · ${t.stage}` : t.stage), h("span", { class: "mono" }, `${t.completed_steps}/${t.total_steps} · ${dur(t.elapsed)}`)),
    h("div", { class: "bar" }, h("i", { style: { width: `${pct}%` } })),
    t.steps?.length ? h("details", { open: expanded || active }, h("summary", {}, "Steps"),
      h("div", { class: "steps" }, t.steps.map((s) => h("div", { class: `step ${s.status}`, title: s.error || s.instructions }, h("span", { class: "s" }), h("span", {}, `${s.title} `, h("span", { class: "faint" }, `(${s.agent})`)))))) : null,
    t.result ? h("details", { open: expanded }, h("summary", {}, "Report"), h("div", { class: "md", html: md(t.result) })) : null,
    t.error && !t.result ? h("div", { class: "danger", style: { fontSize: "12px", marginTop: "6px" } }, t.error) : null);
}

export function tasksPanel() {
  const list = h("div");
  const panel = h("section", { class: "panel", style: { flex: "1" } },
    h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, "Task monitor"), h("span", { class: "grow" }),
      h("a", { href: "#tasks", class: "btn sm ghost" }, "All")), h("div", { class: "panel-body" }, list));
  function render() {
    const tasks = [...store.tasks.values()].sort((a, b) => b.created - a.created).slice(0, 6);
    clear(list, tasks.length ? tasks.map((t) => taskCard(t)) : h("div", { class: "empty" }, "No tasks yet. Complex requests appear here with live progress."));
  }
  on("store.tasks", render);
  on("store.reset", render);
  setInterval(() => { if ([...store.tasks.values()].some((t) => ["running", "planning"].includes(t.status))) render(); }, 1000);
  render();
  return panel;
}
