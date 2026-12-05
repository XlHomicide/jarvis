// Side Applications: the owner's own desktop programs (BO2 PS4 Injector, Arise Outfit RTM), each with its own
// workspace in JARVIS – real state, open / bring to front / close, live logs, the app's own settings and
// diagnostics. The apps run unchanged as their own processes with their own windows (native Qt / .NET windows
// cannot be drawn inside this page); everything shown here is read from the apps themselves.
import { get, isDesktop, post } from "./api.js";
import { ago, card, h, pill, toast } from "./ui.js";

const STATE = { running: ["running", "ok"], starting: ["starting…", "warn"], stopped: ["stopped", ""],
  crashed: ["crashed", "err"], not_installed: ["not installed", "err"] };

export async function sideapps(root) {
  const timers = [];
  let current = sessionStorage.getItem("jarvis_sideapp") || "bo2-injector";
  const tabs = h("div", { class: "tabs" });
  const body = h("div", {});
  const head = h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Side Applications"),
    h("div", { class: "muted" }, "Your own tools, run unchanged with their own windows, settings and logs. JARVIS opens, watches and closes them – it never acts on the console itself.")));
  root.append(head, tabs, body);

  const kvTable = (obj) => h("table", { class: "table" }, Object.entries(obj).map(([k, v]) =>
    h("tr", {}, h("td", { class: "muted" }, k), h("td", { class: "mono" }, Array.isArray(v) ? v.join(", ") || "–" : typeof v === "object" && v ? JSON.stringify(v) : String(v ?? "–")))));

  let shown = null;                                  // state shown in the open workspace
  async function renderTabs() {
    const apps = await get("/api/sideapps");
    const mine = apps.find((a) => a.id === current);
    if (shown !== null && mine && (mine.state !== shown.state || (mine.window || null) !== shown.window)) renderApp();   // keep Status live
    tabs.replaceChildren(...apps.map((a) => h("button", { class: `tab ${a.id === current ? "active" : ""}`, onclick: () => { current = a.id; sessionStorage.setItem("jarvis_sideapp", a.id); renderTabs(); renderApp(); } },
      a.name, " ", pill((STATE[a.state] || [a.state])[0], (STATE[a.state] || [, ""])[1]))));
  }

  const logBox = h("pre", { class: "out", style: { maxHeight: "360px", overflow: "auto", whiteSpace: "pre-wrap" } });
  const logSel = h("select", { class: "input", style: { maxWidth: "260px" } });
  let logsCache = {};
  const paintLog = () => {
    const l = logsCache[logSel.value];
    const atBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 30;
    logBox.textContent = l ? (l.lines.length ? l.lines.join("\n") : "(empty)") : "";
    if (atBottom) logBox.scrollTop = logBox.scrollHeight;
  };
  logSel.addEventListener("change", paintLog);
  async function loadLogs() {
    try {
      logsCache = await get(`/api/sideapps/${current}/logs?lines=400`);
      const keep = logSel.value;
      logSel.replaceChildren(...Object.entries(logsCache).map(([k, v]) => h("option", { value: k, selected: k === keep, title: v.path },
        k === "jarvis_capture" ? "App output (captured by JARVIS)" : `${k} (the app's own log)`)));
      if (!logsCache[logSel.value]) logSel.value = Object.keys(logsCache)[0];
      paintLog();
    } catch (e) { logBox.textContent = `Logs unavailable: ${e.message}`; }
  }

  async function renderApp() {
    body.replaceChildren(h("div", { class: "muted" }, "Loading…"));
    const a = await get(`/api/sideapps/${current}`);
    shown = { state: a.state, window: a.window || null };
    const [label, cls] = STATE[a.state] || [a.state, ""];
    const act = (path, msg) => async (e) => {
      e.target.disabled = true;
      try {
        const r = await post(`/api/sideapps/${current}/${path}`);
        const res = r.result || r;
        if (r.ok === false || r.pending_approval) toast({ title: a.name, body: r.error || (r.pending_approval ? "Waiting for your approval (Approvals)." : "failed"), level: r.pending_approval ? "info" : "error" });
        else toast({ title: a.name, body: msg(res) });
      } catch (ex) { toast({ title: a.name, body: ex.message, level: "error" }); }
      finally { e.target.disabled = false; renderTabs(); renderApp(); }
    };
    const desk = !isDesktop ? h("div", { class: "muted" }, "Opening, closing and probing the console work from the desktop app on the JARVIS computer.") : null;
    const controls = h("div", { class: "row wrap" },
      h("button", { class: "btn primary", disabled: !isDesktop || !a.enabled || a.state === "running" || a.state === "starting" || a.state === "not_installed",
        onclick: act("open", (r) => r.already_open ? "Already open." : r.window_shown ? `Opened: “${r.window}”` : (r.note || "Started.")) }, "▶ Open"),
      h("button", { class: "btn", disabled: !isDesktop || a.state !== "running", onclick: act("focus", (r) => r.focused ? "Brought to front." : r.detail) }, "Bring to front"),
      h("button", { class: "btn danger", disabled: !isDesktop || !(a.state === "running" || a.state === "starting"), onclick: act("stop", (r) => r.stopped ? "Closed." : r.detail) }, "■ Close"),
      a.enabled ? null : h("a", { class: "btn", href: "#/modules" }, "Enable in Modules"));
    const stateCard = card("Status", h("div", { class: "col" },
      h("div", { class: "row wrap" }, pill(label, cls), a.window ? pill(`window: ${a.window}`, "ok") : null,
        a.since ? h("span", { class: "muted" }, `open since ${ago(a.since)}`) : null,
        a.state === "crashed" ? h("span", { class: "muted" }, a.detail) : null,
        a.state === "not_installed" ? h("span", { class: "muted" }, a.detail) : null),
      controls, desk,
      h("div", { class: "muted", style: { fontSize: "12px" } }, `Version ${a.version || "?"} · ${a.path}`),
      h("div", { class: "muted", style: { fontSize: "12px" } }, "The app's own window opens on this desktop beside JARVIS: native Qt/.NET windows cannot be drawn inside the JARVIS window, so it is run exactly as built.")));

    const st = a.settings || {};
    const settingsCard = card("Settings (read from the app)", current === "bo2-injector" ? h("div", { class: "col" },
      st.error ? pill(st.error, "err") : null,
      h("div", { class: "muted" }, `Config file: ${st.config_file || "none"}`),
      h("b", {}, "Console"), kvTable(st.console || {}),
      h("b", {}, "ps4debug"), kvTable(st.ps4debug || {}),
      h("b", {}, "Supported games (Title IDs and versions)"),
      kvTable(Object.fromEntries(Object.values(st.games || {}).map((g) => [g.name, `Title IDs ${g.title_ids.join(", ") || "–"} · versions ${g.supported_versions.join(", ") || "–"}`]))),
      h("div", { class: "muted" }, `Menu library: ${st.menu_library} · ${st.history_entries} injection history entries`),
      h("div", { class: "muted", style: { fontSize: "12px" } }, st.note))
      : h("div", { class: "col" },
        h("div", { class: "muted" }, `Game profile: ${st.profile_dir}`), kvTable(st.game || {}),
        h("div", {}, `Offsets file: ${st.offsets_file ? "present" : "MISSING"} · ps4debug payload: ${st.payload ? "present" : "missing"}`),
        h("b", {}, `Outfit presets (${(st.presets || []).length})`), h("div", { class: "mono" }, (st.presets || []).join(", ") || "none saved yet"),
        h("div", { class: "muted", style: { fontSize: "12px" } }, `${st.presets_dir} · ${st.note}`)));

    const diagOut = h("div", { class: "col" }, h("div", { class: "muted" }, "Runs the checks now (the BO2 probe asks the console for its status – read-only)."));
    const diagBtn = h("button", { class: "btn", disabled: !isDesktop }, "Run diagnostics");
    diagBtn.addEventListener("click", async () => {
      diagBtn.disabled = true; diagOut.replaceChildren(h("div", { class: "muted" }, "Checking…"));
      try {
        const d = await post(`/api/sideapps/${current}/diagnose`);
        diagOut.replaceChildren(...d.checks.map((c) => h("div", { class: "col", style: { gap: "2px" } },
          h("div", { class: "row" }, pill(c.ok === true ? "ok" : c.ok === false ? "problem" : "info", c.ok === true ? "ok" : c.ok === false ? "err" : ""), h("b", {}, c.name)),
          h("pre", { class: "out", style: { whiteSpace: "pre-wrap", margin: 0 } }, c.detail))));
      } catch (e) { diagOut.replaceChildren(pill(e.message, "err")); }
      finally { diagBtn.disabled = false; }
    });
    const diagCard = card("Diagnostics", h("div", { class: "col" }, diagBtn, diagOut));
    const logCard = card("Logs", h("div", { class: "col" }, h("div", { class: "row" }, logSel, h("button", { class: "btn sm", onclick: loadLogs }, "Refresh"),
      h("span", { class: "muted", style: { fontSize: "12px" } }, "updates every 3 s")), logBox));
    body.replaceChildren(h("div", { class: "grid g2" }, stateCard, settingsCard), h("div", { style: { height: "16px" } }), logCard,
      h("div", { style: { height: "16px" } }), diagCard);
    loadLogs();
  }

  await renderTabs();
  await renderApp();
  timers.push(setInterval(loadLogs, 3000));
  timers.push(setInterval(renderTabs, 5000));
  return () => timers.forEach(clearInterval);
}
