// Paper-trading game floor. Virtual money only; prices are real quotes (or an honest "n/a"); XP, levels, achievements and
// challenges come from the backend, computed from the real paper-order history. Nothing on this screen is made up.
import { get, isDesktop, post, put, del } from "./api.js";
import { card, empty, form, h, modal, pill, toast } from "./ui.js";
import { lifecycle, poller } from "./lifecycle.js";

const REDUCED = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const money = (n) => (n == null ? "–" : new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(n));
const pct = (n) => (n == null ? "–" : `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`);
const cls = (n) => (n > 0 ? "up" : n < 0 ? "down" : "");
const AI = { first_trade: "①", ten_trades: "⑩", fifty_trades: "50", first_profit: "＄", streak3: "🔥", diversified: "◈", crypto: "₿", big_win: "★", up_10: "+10", risk_manager: "⛨", hodler: "◆" };

function lineChart(canvas, pts, color = "#38d6ff") {
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth || 400, hh = canvas.clientHeight || 160;
  canvas.width = w * dpr; canvas.height = hh * dpr; const c = canvas.getContext("2d"); c.scale(dpr, dpr); c.clearRect(0, 0, w, hh);
  if (pts.length < 2) { c.fillStyle = "#7f93b0"; c.font = "12px sans-serif"; c.fillText("No real price data to chart yet", 10, 20); return; }
  const lo = Math.min(...pts), hi = Math.max(...pts), span = hi - lo || 1, x = (i) => (i / (pts.length - 1)) * (w - 8) + 4, y = (v) => hh - 16 - ((v - lo) / span) * (hh - 32);
  const g = c.createLinearGradient(0, 0, 0, hh); g.addColorStop(0, color + "55"); g.addColorStop(1, color + "00");
  c.beginPath(); pts.forEach((v, i) => (i ? c.lineTo(x(i), y(v)) : c.moveTo(x(i), y(v)))); c.strokeStyle = color; c.lineWidth = 2; c.stroke();
  c.lineTo(x(pts.length - 1), hh); c.lineTo(x(0), hh); c.closePath(); c.fillStyle = g; c.fill();
  c.fillStyle = "#7f93b0"; c.font = "10px monospace"; c.fillText(hi.toFixed(2), 4, 11); c.fillText(lo.toFixed(2), 4, hh - 4);
}
function donut(canvas, slices) {
  const dpr = window.devicePixelRatio || 1, s = Math.min(canvas.clientWidth || 160, 200); canvas.width = canvas.height = s * dpr; const c = canvas.getContext("2d"); c.scale(dpr, dpr); c.clearRect(0, 0, s, s);
  const colors = ["#38d6ff", "#2fe39b", "#ffaa28", "#a98bff", "#ff5064", "#4fa3ff", "#ffd166", "#8be9fd"]; let a = -Math.PI / 2;
  slices.forEach((sl, i) => { const ang = (Math.max(0, sl.pct) / 100) * Math.PI * 2; c.beginPath(); c.arc(s / 2, s / 2, s / 2 - 6, a, a + ang); c.strokeStyle = sl.name === "Cash" ? "#59657a" : colors[i % colors.length]; c.lineWidth = 16; c.stroke(); a += ang; });
}

export async function paperGame(root, notify) {
  let game = null, pf = null, tickers = [], sym = sessionStorage.getItem("jarvis_game_sym") || "AAPL", kind = "", last = {};
  const floor = h("canvas", { class: "tf-floor", "aria-hidden": "true" });
  const modeStrip = h("div", { class: "tf-modes" }), playerBox = h("div"), tickerBox = h("div", { class: "tf-ticker" }), screens = h("div", { class: "tf-screens" });
  const stations = h("div", { class: "tf-stations" }), lower = h("div", { class: "grid g2" });
  const chartCanvas = h("canvas", { class: "chart" }), donutCanvas = h("canvas", { class: "tf-donut" }), eqCanvas = h("canvas", { class: "chart" }), chartTitle = h("div", { class: "muted" });
  const symIn = h("input", { class: "input", value: sym, style: { maxWidth: "120px" }, "aria-label": "Symbol" });
  const qtyIn = h("input", { class: "input", type: "number", min: "0", step: "any", placeholder: "Qty", style: { maxWidth: "110px" }, "aria-label": "Quantity" });
  const kindSel = h("select", { class: "input", style: { maxWidth: "100px" } }, [["", "auto"], ["stock", "stock"], ["crypto", "crypto"]].map(([v, l]) => h("option", { value: v }, l)));
  const quoteLine = h("div", { class: "muted tf-quote" }, "Pick a symbol, then Quote.");
  const fx = h("div", { class: "tf-fx", "aria-live": "polite" });

  // ---------------------------------------------------------------- animated floor (perspective grid + light sweeps)
  let raf = 0, running = false;
  function paintFloor(ts) {
    raf = 0; if (!running || document.hidden) return;
    const c = floor.getContext("2d"), w = floor.clientWidth, hh = floor.clientHeight, dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    if (floor.width !== Math.round(w * dpr)) { floor.width = Math.round(w * dpr); floor.height = Math.round(hh * dpr); }
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, w, hh);
    const horizon = hh * 0.28; c.strokeStyle = "rgba(56,214,255,.16)"; c.lineWidth = 1;
    for (let i = -14; i <= 14; i++) { c.beginPath(); c.moveTo(w / 2 + i * 14, horizon); c.lineTo(w / 2 + i * w * 0.12, hh); c.stroke(); }
    const off = REDUCED ? 0 : (ts / 4000) % 1;
    for (let i = 0; i < 12; i++) { const f = ((i + off) / 12) ** 2.2; const y = horizon + f * (hh - horizon); c.globalAlpha = 0.25 + 0.5 * f; c.beginPath(); c.moveTo(0, y); c.lineTo(w, y); c.stroke(); }
    c.globalAlpha = 1;
    if (!REDUCED) { const sweep = (ts / 5200) % 1, gx = -w * 0.2 + sweep * w * 1.4; const g = c.createLinearGradient(gx - 160, 0, gx + 160, 0); g.addColorStop(0, "transparent"); g.addColorStop(0.5, "rgba(56,214,255,.10)"); g.addColorStop(1, "transparent"); c.fillStyle = g; c.fillRect(0, 0, w, hh); }
    if (!REDUCED) raf = setTimeout(() => (raf = requestAnimationFrame(paintFloor)), 50);      // ~20 fps is plenty for a backdrop
  }
  const startFloor = () => { if (!running) { running = true; raf = requestAnimationFrame(paintFloor); } };
  const stopFloor = () => { running = false; cancelAnimationFrame(raf); clearTimeout(raf); raf = 0; };

  // ---------------------------------------------------------------- data
  async function refreshAll() {
    [game, pf] = await Promise.all([get("/api/trading/game"), get("/api/trading/paper")]);
    drawModes(); drawPlayer(); drawScreens(); drawStations(); drawLower();
  }
  async function refreshTickers() {
    try { tickers = await get("/api/trading/tickers"); } catch (e) { tickers = []; }
    drawModes(); drawTickers();
  }
  function drawModes() {
    const live = tickers.filter((t) => t.price != null), stale = live.some((t) => t.stale_seconds);
    set(modeStrip,
      h("div", { class: "tf-mode sim" }, h("b", {}, "SIMULATION"), h("span", {}, "virtual money · nothing here is real")),
      h("div", { class: `tf-mode data ${live.length ? "" : "off"}` }, h("b", {}, "LIVE MARKET DATA"), h("span", {}, live.length ? `${live.length} real quotes · ${[...new Set(live.map((t) => t.source))].join(", ")}${stale ? " · some stale" : ""}` : "no quotes available right now")),
      h("div", { class: "tf-mode real" }, h("b", {}, "REAL-MONEY ACCOUNT"), h("span", {}, "separate tab · never mixed with this balance")));
  }
  function drawPlayer() {
    const g = game, xpPct = Math.round((g.xp_in_level / g.xp_to_next) * 100);
    set(playerBox, h("div", { class: "tf-player" },
      h("div", { class: "tf-avatar" }, h("span", {}, g.level), h("small", {}, "LVL")),
      h("div", { class: "col", style: { flex: 1, minWidth: 0 } },
        h("div", { class: "row wrap" }, h("b", { class: "tf-name" }, g.player), pill(g.title, "info"), isDesktop ? btn("rename", async () => { const f = await form("Player name", [{ name: "n", label: "Name", value: g.player }], "Save"); if (f) { try { await put("/api/trading/game/player", { name: f.n }); refreshAll(); } catch (e) { toast({ title: "Not saved", body: e.message, level: "error" }); } } }, "sm") : null),
        h("div", { class: "tf-xp" }, h("i", { style: { width: `${xpPct}%` } }), h("span", {}, `${g.xp_in_level} / ${g.xp_to_next} XP to level ${g.level + 1}`)),
        h("div", { class: "statbox" }, h("div", { class: "stat" }, h("small", {}, "Virtual balance"), h("b", {}, money(g.balance))), h("div", { class: "stat" }, h("small", {}, "Net worth"), h("b", {}, money(g.net_worth))),
          h("div", { class: `stat ${g.total_pnl > 0 ? "ok" : g.total_pnl < 0 ? "err" : ""}` }, h("small", {}, "Profit / loss"), h("b", {}, `${money(g.total_pnl)} (${pct(g.return_pct)})`)),
          h("div", { class: "stat" }, h("small", {}, "Win rate"), h("b", {}, g.win_rate == null ? "–" : `${g.win_rate.toFixed(0)}%`)), h("div", { class: "stat" }, h("small", {}, "Trades"), h("b", {}, g.stats.trades)), h("div", { class: "stat" }, h("small", {}, "Achievements"), h("b", {}, `${g.achievements_unlocked}/${g.achievements.length}`))))));
  }
  function drawTickers() {
    const items = tickers.map((t) => {
      const prev = last[t.symbol]; const dir = prev != null && t.price != null ? (t.price > prev ? "up" : t.price < prev ? "down" : "") : "";
      if (t.price != null) last[t.symbol] = t.price;
      return h("button", { class: `tf-tick ${dir}`, title: t.error || t.source, onclick: () => { symIn.value = t.symbol; kindSel.value = t.kind; pickSymbol(); } }, h("b", {}, t.symbol), h("span", {}, t.price == null ? "n/a" : money(t.price)));
    });
    set(tickerBox, h("div", { class: `tf-ticker-track ${REDUCED ? "static" : ""}` }, items, REDUCED ? null : items.map((n) => n.cloneNode(true))));
  }
  function drawScreens() {
    set(screens,
      h("div", { class: "tf-screen wide" }, h("div", { class: "tf-screen-h" }, h("span", {}, "MARKET"), h("div", { class: "row wrap" }, symIn, kindSel, btn("Show", pickSymbol, "sm"), btn("☆ Watch", addWatch, "sm"))), chartTitle, chartCanvas),
      h("div", { class: "tf-screen" }, h("div", { class: "tf-screen-h" }, h("span", {}, "PORTFOLIO")), h("div", { class: "row", style: { gap: "10px", flexWrap: "wrap" } }, donutCanvas,
        h("div", { class: "col", style: { fontSize: "12px", minWidth: 0 } }, pf.allocation.map((a) => h("div", { class: "row", style: { gap: "6px", justifyContent: "space-between" } }, h("span", {}, a.name), h("b", { class: "mono" }, `${a.pct.toFixed(1)}%`))),
          h("div", { class: "muted" }, `Invested ${pf.risk.invested_pct.toFixed(0)}% · largest ${pf.risk.largest_position || "–"} ${pf.risk.largest_position ? pf.risk.largest_position_pct.toFixed(0) + "%" : ""}`)))),
      h("div", { class: "tf-screen" }, h("div", { class: "tf-screen-h" }, h("span", {}, "PERFORMANCE")), eqCanvas));
    requestAnimationFrame(() => { donut(donutCanvas, pf.allocation); drawEquity(); loadChart(); });
  }
  async function drawEquity() { const eq = await get("/api/trading/paper/equity").catch(() => []); lineChart(eqCanvas, eq.map((e) => e.equity), "#2fe39b"); }
  async function loadChart() {
    try { const d = await get(`/api/trading/history?symbol=${encodeURIComponent(symIn.value.trim())}${kindSel.value ? `&kind=${kindSel.value}` : ""}&days=90`); lineChart(chartCanvas, d.points.map((p) => p.close)); chartTitle.textContent = `${d.symbol} · ${d.points.length} daily closes · ${d.source}`; }
    catch (e) { lineChart(chartCanvas, []); chartTitle.textContent = `Chart unavailable: ${e.message.slice(0, 140)}`; }
  }
  const pickSymbol = () => { sym = symIn.value.trim().toUpperCase(); sessionStorage.setItem("jarvis_game_sym", sym); symIn.value = sym; getQuote(); loadChart(); };
  async function getQuote() {
    try { const q = await get(`/api/trading/quote?symbol=${encodeURIComponent(symIn.value.trim())}${kindSel.value ? `&kind=${kindSel.value}` : ""}`); quoteLine.textContent = `${q.symbol} ${money(q.price)} · ${q.source}${q.stale_seconds ? ` · STALE ${q.stale_seconds}s (source unavailable)` : ""}`; quoteLine.dataset.price = q.price; return q; }
    catch (e) { quoteLine.textContent = `No real quote: ${e.message.slice(0, 140)}`; delete quoteLine.dataset.price; return null; }
  }
  async function addWatch() { try { await post("/api/trading/watchlist", { symbol: symIn.value.trim(), kind: kindSel.value || "stock" }); toast({ title: "Added to watchlist" }); refreshTickers(); drawLower(); } catch (e) { toast({ title: "Watchlist", body: e.message, level: "error" }); } }

  function drawStations() {
    const tradeBtn = (side) => btn(side === "buy" ? "BUY" : "SELL", () => trade(side), side === "buy" ? "ok" : "danger");
    const share = (f) => btn(`${f * 100}%`, async () => { const q = await getQuote(); if (q) qtyIn.value = +((pf.cash * f) / q.price).toFixed(q.kind === "crypto" ? 6 : 0); }, "sm");
    const ticket = h("div", { class: "tf-station me" }, h("div", { class: "tf-station-h" }, "YOUR STATION"), h("div", { class: "col" }, h("div", { class: "row wrap" }, qtyIn, btn("Quote", getQuote, "sm")), quoteLine,
      h("div", { class: "row wrap" }, h("small", { class: "muted" }, "use"), share(0.25), share(0.5), share(1), h("small", { class: "muted" }, "of cash")), h("div", { class: "row wrap" }, tradeBtn("buy"), tradeBtn("sell"))));
    const posSt = pf.positions.map((p) => h("button", { class: `tf-station pos ${p.unrealised_pnl > 0 ? "up" : p.unrealised_pnl < 0 ? "down" : ""}`, onclick: () => { symIn.value = p.symbol; kindSel.value = p.kind; qtyIn.value = p.qty; pickSymbol(); window.scrollTo?.(0, 0); }, title: "Click to load this position into your ticket" },
      h("div", { class: "tf-station-h" }, p.symbol), h("b", { class: "mono" }, money(p.market_value)), h("span", { class: "mono" }, `${pct(p.unrealised_pct)} · ${money(p.unrealised_pnl)}`), h("small", { class: "muted" }, `${+p.qty.toFixed(6)} @ ${money(p.avg_cost)}${p.stale_price ? " · price n/a" : ""}`)));
    const empties = Array.from({ length: Math.max(0, 4 - posSt.length) }, () => h("div", { class: "tf-station idle" }, h("div", { class: "tf-station-h" }, "EMPTY STATION"), h("small", { class: "muted" }, "Open a position to staff it")));
    set(stations, ticket, posSt, empties);
  }
  async function trade(side) {
    const q = await getQuote(); const n = +qtyIn.value; if (!q) return; if (!(n > 0)) return toast({ title: "Enter a quantity", level: "warning" });
    const ok = await modal(`Paper ${side}: ${n} × ${q.symbol}`, h("div", { class: "col" }, h("div", { class: "banner ok" }, "SIMULATION – virtual money, nothing real is bought or sold."), h("div", {}, `At about ${money(q.price)} each · est. ${money(q.price * n)}`)), [{ label: `Confirm paper ${side}` }]);
    if (!ok) return;
    try {
      const r = await post("/api/trading/paper/order", { symbol: q.symbol, side, qty: n, kind: kindSel.value || null });
      if (r.pending_approval) return toast({ title: "Approval requested", body: `Request #${r.approval_id}`, level: "warning" });
      if (r.ok === false) return toast({ title: "Order refused", body: r.error, level: "error" }, 12000);
      const x = r.result; toast({ title: `Filled (virtual): ${side} ${x.qty} ${x.symbol} @ ${money(x.price)}`, body: x.realised_pnl != null ? `Realised ${money(x.realised_pnl)}` : "" });
      reward(x.game); await refreshAll();
    } catch (e) { toast({ title: "Order failed", body: e.message, level: "error" }, 12000); }
  }
  function reward(g) {
    if (!g) return;
    const lines = []; if (g.xp_gained) lines.push(`+${g.xp_gained} XP`); g.new_achievements.forEach((a) => lines.push(`🏆 ${a}`)); g.challenges_completed.forEach((c) => lines.push(`✔ Challenge: ${c}`));
    if (g.level_up) lines.unshift(`LEVEL UP! You are now level ${g.level} – ${g.title}`);
    lines.forEach((t, i) => setTimeout(() => { const el = h("div", { class: `tf-pop ${g.level_up && i === 0 ? "big" : ""}` }, t); fx.append(el); setTimeout(() => el.remove(), 3200); }, i * 350));
  }

  function drawLower() {
    const g = game; const done = g.challenges.filter((c) => c.done).length;
    set(lower,
      card(`Daily challenges · ${done}/${g.challenges.length}`, h("div", { class: "col" }, g.challenges.map((c) => h("div", { class: `tf-chal ${c.done ? "done" : ""}` }, h("div", { class: "row", style: { justifyContent: "space-between" } }, h("b", {}, `${c.done ? "✔ " : ""}${c.name}`), h("span", { class: "mono muted" }, `${c.progress}/${c.target}`)), h("small", { class: "muted" }, c.description), h("div", { class: "bar" }, h("i", { style: { width: `${(c.progress / c.target) * 100}%` } })))), h("div", { class: "muted" }, `Each completed challenge is worth ${40} XP. New challenges every day.`))),
      card(`Achievements · ${g.achievements_unlocked}/${g.achievements.length}`, h("div", { class: "tf-ach" }, g.achievements.map((a) => h("div", { class: `tf-badge ${a.unlocked ? "on" : ""}`, title: `${a.name} – ${a.description}${a.unlocked ? "" : " (locked)"}` }, h("span", {}, AI[a.id] || "★"), h("small", {}, a.name))))),
      card("Leaderboard (this computer's runs)", h("div", { id: "tf-board" }, empty("Loading…")), h("div", { class: "muted", style: { fontSize: "12px" } }, "A run is saved when you reset the paper account. Rename the player before resetting to keep separate local profiles.")),
      card("Watchlist", h("div", { id: "tf-watch" }, empty("Loading…"))));
    loadBoard(); loadWatch(); drawHistory();
  }
  async function loadBoard() {
    const b = await get("/api/trading/game/leaderboard").catch(() => []); const box = document.getElementById("tf-board"); if (!box) return;
    set(box, h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["#", "Player", "Return", "Equity", "Trades", "Lvl"].map((x) => h("th", {}, x))),
      b.map((r) => h("tr", { class: r.current ? "me" : "" }, h("td", {}, r.rank), h("td", {}, `${r.player}${r.current ? " (current run)" : ""}`), h("td", { class: cls(r.return_pct) }, pct(r.return_pct)), h("td", {}, money(r.final_equity)), h("td", {}, r.trades), h("td", {}, r.level))))));
  }
  async function loadWatch() {
    const w = await get("/api/trading/watchlist").catch(() => []); const box = document.getElementById("tf-watch"); if (!box) return;
    set(box, w.length ? h("div", { class: "col" }, w.map((x) => h("div", { class: "row", style: { gap: "8px" } }, h("b", {}, x.symbol), h("span", { class: "muted" }, x.kind), x.last_price ? h("span", { class: "mono" }, money(x.last_price)) : null, h("span", { style: { marginLeft: "auto" } }),
      btn("Chart", () => { symIn.value = x.symbol; kindSel.value = x.kind; pickSymbol(); }, "sm"), btn("✕", async () => { await del(`/api/trading/watchlist/${x.symbol}`); loadWatch(); refreshTickers(); }, "sm icon")))) : empty("Nothing watched. Use ☆ Watch on the market screen."));
  }
  async function drawHistory() {
    const o = await get("/api/trading/paper/orders").catch(() => []); const host = document.getElementById("tf-history"); if (!host) return;
    set(host, o.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["#", "When", "Side", "Asset", "Qty", "Price", "Fee", "Realised P&L"].map((x) => h("th", {}, x))),
      o.slice(0, 40).map((r) => h("tr", {}, h("td", {}, r.id), h("td", { class: "muted" }, new Date(r.at * 1000).toLocaleString()), h("td", {}, pill(r.side, r.side === "buy" ? "ok" : "err")), h("td", {}, r.symbol), h("td", {}, +r.qty.toFixed(6)), h("td", {}, money(r.price)), h("td", {}, money(r.fee)), h("td", { class: cls(r.realised) }, r.realised == null ? "–" : money(r.realised)))))) : empty("No trades yet – your first trade earns XP and an achievement."));
  }

  const resetBtn = isDesktop ? btn("Reset paper account…", async () => {
    const f = await form("Reset paper account", [{ name: "bal", label: "New virtual starting balance (USD)", type: "number", value: pf.starting_balance }, { name: "player", label: "Player name for the next run (optional)", value: game.player }], "Reset");
    if (!f) return;
    try { const r = await post("/api/trading/paper/reset", { starting_balance: +f.bal, player: f.player || null }); toast({ title: "Paper account reset", body: r.archived ? "Your finished run was added to the leaderboard." : "" }); refreshAll(); } catch (e) { toast({ title: "Reset failed", body: e.message, level: "error" }); }
  }, "danger sm") : null;

  const floorWrap = h("div", { class: "tf" }, floor, h("div", { class: "tf-inner" }, playerBox, tickerBox, screens, h("div", { class: "tf-section-h" }, "TRADING STATIONS"), stations, fx));
  root.append(modeStrip, floorWrap, lower, card("Trade history", h("div", { id: "tf-history" }, empty("Loading…")), resetBtn));
  await Promise.all([refreshAll(), refreshTickers()]); getQuote();
  startFloor();
  const p1 = poller(() => refreshTickers(), 30000), p2 = poller(() => { if (!root.contains(document.activeElement) || !["INPUT", "SELECT"].includes(document.activeElement?.tagName)) refreshAll().catch(() => {}); }, 60000);
  const onVis = () => (document.hidden ? stopFloor() : startFloor()); document.addEventListener("visibilitychange", onVis);
  const startPolls = setTimeout(() => { p1.start(); p2.start(); }, 30000);
  return { destroy() { clearTimeout(startPolls); stopFloor(); p1.stop(); p2.stop(); document.removeEventListener("visibilitychange", onVis); }, show() { startFloor(); refreshAll().catch(() => {}); }, hide() { stopFloor(); p1.stop(); p2.stop(); } };
}
