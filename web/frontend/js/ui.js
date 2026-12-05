// Tiny DOM helpers (no framework, CSP-safe: no inline handlers).
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "html") el.innerHTML = v;
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
export const $ = (sel, root = document) => root.querySelector(sel);

export function card(title, body, right) {
  return h("div", { class: "card" }, title ? h("h3", {}, title, right ? h("span", { class: "right" }, right) : null) : null, body);
}

export function bytes(n) {
  if (n == null) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
  while (Math.abs(n) >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
}
export function ago(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return new Date(ts * 1000).toLocaleDateString();
}
export const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
export const fmtClock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
export function duration(s) {
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${hh}h` : hh ? `${hh}h ${m}m` : `${m}m`;
}
export function bar(pct) {
  const cls = pct >= 90 ? "bar err" : pct >= 75 ? "bar warn" : "bar";
  return h("div", { class: cls }, h("i", { style: { width: `${Math.min(100, pct || 0)}%` } }));
}
export function pill(text, cls = "") { return h("span", { class: `pill ${cls}` }, text); }
export function empty(text) { return h("div", { class: "empty" }, text); }

export function toast({ title, body = "", level = "info" }, ms = 5000) {
  const t = h("div", { class: `toast ${level}` }, h("b", {}, title), body ? h("span", {}, body) : null);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), ms);
}

export function modal(title, content, actions = []) {
  return new Promise((resolve) => {
    const close = (v) => { bg.remove(); resolve(v); };
    const bg = h("div", { class: "modal-bg", onclick: (e) => e.target === bg && close(null) },
      h("div", { class: "modal" }, h("h2", {}, title), content,
        h("div", { class: "row", style: { justifyContent: "flex-end", marginTop: "16px" } },
          h("button", { class: "btn", onclick: () => close(null) }, "Cancel"),
          ...actions.map((a) => h("button", { class: `btn ${a.class || "primary"}`, onclick: () => close(a.value ?? true) }, a.label)))));
    document.body.append(bg);
    bg.querySelector("input, textarea")?.focus();
  });
}

export async function form(title, fields, submit = "Save") {
  const inputs = {};
  const body = h("div", { class: "col" }, fields.map((f) => {
    let inp;
    if (f.type === "select") inp = h("select", { class: "input" }, f.options.map((o) => h("option", { value: o.value ?? o, selected: (o.value ?? o) === f.value }, o.label ?? o)));
    else if (f.type === "textarea") inp = h("textarea", { class: "input", placeholder: f.placeholder || "" }, f.value || "");
    else inp = h("input", { class: "input", type: f.type || "text", value: f.value ?? "", placeholder: f.placeholder || "" });
    inputs[f.name] = inp;
    return h("label", { class: "field" }, f.label, inp);
  }));
  const ok = await modal(title, body, [{ label: submit }]);
  if (!ok) return null;
  const out = {};
  for (const [k, el] of Object.entries(inputs)) out[k] = el.value;
  return out;
}

export function sparkline(canvas, values, max = 100, color = "#38d6ff") {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 300, hgt = canvas.clientHeight || 60;
  canvas.width = w * dpr; canvas.height = hgt * dpr;
  const c = canvas.getContext("2d"); c.scale(dpr, dpr); c.clearRect(0, 0, w, hgt);
  if (values.length < 2) return;
  const step = w / (values.length - 1);
  const grad = c.createLinearGradient(0, 0, 0, hgt);
  grad.addColorStop(0, color + "55"); grad.addColorStop(1, color + "00");
  c.beginPath();
  values.forEach((v, i) => { const x = i * step, y = hgt - (Math.min(v, max) / max) * (hgt - 4) - 2; i ? c.lineTo(x, y) : c.moveTo(x, y); });
  c.strokeStyle = color; c.lineWidth = 1.6; c.stroke();
  c.lineTo(w, hgt); c.lineTo(0, hgt); c.closePath(); c.fillStyle = grad; c.fill();
}
