// Trading City – the nine building dashboards (DOM). Every figure comes from /api/trading/* (real providers); a value the backend could
// not get is shown as "n/a" with the reason, a delayed or stale one carries its age/label. Orders from here are PAPER (virtual money) only.
import { get, isDesktop, post, put } from "./api.js";
import { lineChart, donut } from "./charts.js";
import { placePaperOrder } from "./tradinggame.js";
import { ago, card, empty, h, pill, toast } from "./ui.js";
import { voice } from "./voice.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const money = (n, cur = "USD") => (n == null ? "n/a" : new Intl.NumberFormat(undefined, { style: "currency", currency: cur === "USD" || !/^[A-Z]{3}$/.test(cur || "") ? "USD" : cur, maximumFractionDigits: Math.abs(n) < 10 ? 4 : 2 }).format(n));
const price = (q) => (q.price == null ? "n/a" : q.price >= 1000 ? q.price.toLocaleString(undefined, { maximumFractionDigits: 2 }) : q.price >= 10 ? q.price.toFixed(2) : q.price.toFixed(4));
const pct = (n) => (n == null ? "n/a" : `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`);
const cls = (n) => (n > 0 ? "up" : n < 0 ? "down" : "");
const vol = (n) => (n == null ? "n/a" : n >= 1e9 ? `${(n / 1e9).toFixed(2)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}K` : String(Math.round(n)));
const stat = (label, value, c = "") => h("div", { class: `stat ${c}` }, h("small", {}, label), h("b", {}, value ?? "n/a"));
const flags = (q) => [q.delayed ? pill("delayed", "warn") : null, q.stale_seconds ? pill(`stale ${q.stale_seconds}s`, "warn") : null];
const dataNote = (snap, match) => { const u = snap.unavailable.filter((x) => match.test(x.section)); return u.length ? h("div", { class: "banner warn" }, u.map((x) => h("div", {}, h("b", {}, `${x.section}: `), x.reason))) : null; };

export const BUILDINGS = {
  stocks: { name: "Stock Market Tower", kind: "class", icon: "▲", blurb: "US equities and ETFs." },
  crypto: { name: "Cryptocurrency Exchange", kind: "class", icon: "₿", blurb: "Major coins, 24 h change and volume." },
  forex: { name: "Forex Exchange", kind: "class", icon: "€", blurb: "Major currency pairs." },
  commodities: { name: "Commodities Centre", kind: "class", icon: "◆", blurb: "Metals, energy and agriculture." },
  portfolio: { name: "Portfolio Headquarters", kind: "portfolio", icon: "▣", blurb: "Your paper account and any connected broker." },
  analysis: { name: "Trading Analysis Centre", kind: "analysis", icon: "∿", blurb: "Charts and indicators from real price history." },
  ai: { name: "AI Intelligence Tower", kind: "ai", icon: "◎", blurb: "Ask JARVIS about the market." },
  news: { name: "News & Signals Centre", kind: "news", icon: "✉", blurb: "Headlines, sentiment and technical signals." },
  risk: { name: "Risk Management Centre", kind: "risk", icon: "⛨", blurb: "Concentration, drawdown and exposure." },
};

export function openDashboard(id, host, ctx) {
  const b = BUILDINGS[id];
  set(host, h("div", { class: "col" }, h("div", { class: "row wrap" }, h("h3", { style: { margin: 0 } }, `${b.icon} ${b.name}`), h("span", { style: { marginLeft: "auto" } }), btn("Exit building ✕", ctx.exit, "sm")), h("div", { class: "muted" }, b.blurb)));
  const body = h("div", { class: "col" }); host.firstChild.append(body);
  const fn = { class: classDash, portfolio: portfolioDash, analysis: analysisDash, ai: aiDash, news: newsDash, risk: riskDash }[b.kind];
  const stop = fn(body, id, ctx) || (() => {});
  return stop;
}

// ------------------------------------------------------------------ the four markets
function classDash(body, cid, ctx) {
  let sel = null, alive = true;
  const list = h("div"), detail = h("div"), note = h("div");
  const qtyIn = h("input", { class: "input", type: "number", min: "0", step: "any", placeholder: "Quantity", style: { maxWidth: "120px" }, "aria-label": "Quantity" });
  const chart = h("canvas", { class: "chart" }), meta = h("div", { class: "muted" }), qline = h("div", { class: "mono muted" });
  function draw() {
    const snap = ctx.snap(); if (!snap) return;
    const qs = snap.classes[cid];
    set(note, dataNote(snap, new RegExp(cid, "i")), snap.unavailable.some((u) => /Yahoo/.test(u.section)) && /stocks|commodities|forex/.test(cid) ? h("div", { class: "muted", style: { fontSize: "12px" } }, "Yahoo Finance is the live source for this market; while it is rate-limited, JARVIS uses the secondary source shown per row, or shows n/a.") : null);
    set(list, h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["Asset", "Price", "Change", "Volume", "Source"].map((x) => h("th", {}, x))),
      qs.map((q) => h("tr", { style: { cursor: q.price == null ? "default" : "pointer", background: sel === q.symbol ? "rgba(56,214,255,.12)" : "" }, onclick: () => q.price != null && pick(q) },
        h("td", {}, h("b", {}, q.name), h("div", { class: "muted mono", style: { fontSize: "11px" } }, q.symbol)), h("td", { class: "mono" }, price(q)), h("td", { class: cls(q.change_pct) }, pct(q.change_pct)),
        h("td", { class: "mono" }, vol(q.volume)), h("td", { class: "muted", style: { fontSize: "11px" } }, q.price == null ? h("span", { title: q.error }, `n/a – ${(q.error || "").slice(0, 60)}`) : [q.source, ...flags(q)]))))));
  }
  async function pick(q) {
    sel = q.symbol; draw();
    set(detail, card(`${q.name} (${q.symbol})`, h("div", { class: "col" }, meta, chart, qline,
      h("div", { class: "banner ok" }, "Orders here are PAPER (virtual money) only. Real orders are placed from the Real trading tab."),
      h("div", { class: "row wrap" }, qtyIn, btn("Buy", () => order(q, "buy"), "ok"), btn("Sell", () => order(q, "sell"), "danger"), btn("Analyse →", () => ctx.openBuilding("analysis", q.symbol), "sm"))))); 
    meta.textContent = "Loading real price history…"; qline.textContent = `${money(q.price, q.currency)} · ${q.source}${q.delayed ? " · DELAYED (" + q.note + ")" : ""}`;
    try { const a = await get(`/api/trading/analysis?symbol=${encodeURIComponent(q.symbol)}${cid === "crypto" ? "&kind=crypto" : ""}`); if (!alive || sel !== q.symbol) return; lineChart(chart, a.close.slice(-90)); meta.textContent = `${a.points} daily closes · ${a.source} · trend ${a.trend} · RSI ${a.rsi14 ?? "n/a"} · volatility ${a.volatility_pct ?? "n/a"}%`; }
    catch (e) { lineChart(chart, []); meta.textContent = `No price history right now: ${e.message.slice(0, 140)}`; }
  }
  async function order(q, side) {
    const n = +qtyIn.value; if (!(n > 0)) return toast({ title: "Enter a quantity", level: "warning" });
    let live; try { live = await get(`/api/trading/quote?symbol=${encodeURIComponent(q.symbol)}${cid === "crypto" ? "&kind=crypto" : ""}`); } catch (e) { return toast({ title: "No real quote – order not possible", body: e.message.slice(0, 160), level: "error" }, 9000); }
    const x = await placePaperOrder(live, side, n, cid === "crypto" ? "crypto" : null); if (x) ctx.refresh();
  }
  set(body, note, h("div", { class: "grid g2" }, list, detail)); draw();
  const off = ctx.onData(draw); return () => { alive = false; off(); };
}

// ------------------------------------------------------------------ portfolio
function portfolioDash(body, id, ctx) {
  const box = h("div", { class: "col" }); set(body, box); let alive = true;
  (async () => {
    const [pf, eq, br] = await Promise.all([get("/api/trading/paper"), get("/api/trading/paper/equity").catch(() => []), get("/api/trading/brokers").catch(() => [])]);
    if (!alive) return;
    const dn = h("canvas", { class: "tf-donut" }), ec = h("canvas", { class: "chart" });
    set(box, h("div", { class: "banner ok" }, h("b", {}, "PAPER ACCOUNT"), " – virtual money, real quotes."), pf.any_stale_prices ? h("div", { class: "banner warn" }, "Some positions could not be priced right now and are valued at cost.") : null,
      h("div", { class: "statbox" }, stat("Net worth", money(pf.equity)), stat("Virtual cash", money(pf.cash)), stat("Profit / loss", `${money(pf.total_pnl)} (${pct(pf.total_return_pct)})`, pf.total_pnl > 0 ? "ok" : pf.total_pnl < 0 ? "err" : ""), stat("Realised", money(pf.realised_pnl)), stat("Unrealised", money(pf.unrealised_pnl)), stat("Positions", pf.positions.length)),
      h("div", { class: "grid g2" }, card("Allocation", h("div", { class: "row", style: { gap: "10px", flexWrap: "wrap" } }, dn, h("div", { class: "col", style: { fontSize: "12px" } }, pf.allocation.map((a) => h("div", { class: "row", style: { justifyContent: "space-between", gap: "10px" } }, h("span", {}, a.name), h("b", { class: "mono" }, `${a.pct.toFixed(1)}%`)))))), card("Performance (equity after each trade)", ec)),
      card("Open positions", pf.positions.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["Asset", "Qty", "Avg cost", "Price", "Value", "P&L"].map((x) => h("th", {}, x))), pf.positions.map((p) => h("tr", {}, h("td", {}, p.symbol), h("td", {}, +p.qty.toFixed(6)), h("td", {}, money(p.avg_cost)), h("td", {}, p.stale_price ? "n/a" : money(p.price)), h("td", {}, money(p.market_value)), h("td", { class: cls(p.unrealised_pnl) }, `${money(p.unrealised_pnl)} (${pct(p.unrealised_pct)})`))))) : empty("No open positions. Open a market building and place a paper order.")),
      card("Broker accounts (real money – separate)", h("div", { class: "col" }, br.map((x) => h("div", { class: "row wrap" }, h("b", {}, x.name), x.real_trading_enabled ? pill(`connected (${x.environment})`, "ok") : pill("not connected", "warn"), h("span", { class: "muted" }, x.real_trading_enabled ? "Balances and orders are in the Real trading tab – never mixed with the virtual balance." : "Real trading is disabled until a broker is connected and verified."))), btn("Open the trading floor / real tab", () => ctx.openTab("paper"), "sm"))));
    requestAnimationFrame(() => { donut(dn, pf.allocation); lineChart(ec, eq.map((e) => e.equity), "#2fe39b"); });
  })().catch((e) => set(box, h("div", { class: "banner err" }, `Portfolio unavailable: ${e.message}`)));
  return () => { alive = false; };
}

// ------------------------------------------------------------------ analysis
function analysisDash(body, id, ctx) {
  const symIn = h("input", { class: "input", value: ctx.focusSymbol || "BTC", style: { maxWidth: "140px" }, "aria-label": "Symbol" });
  const cv = h("canvas", { class: "chart", style: { height: "220px" } }), rv = h("canvas", { class: "chart", style: { height: "70px" } }), out = h("div", { class: "col" }), sig = h("div");
  let alive = true;
  async function run() {
    set(out, empty("Loading real price history…"));
    const s = symIn.value.trim().toUpperCase();
    try {
      const a = await get(`/api/trading/analysis?symbol=${encodeURIComponent(s)}${/^(BTC|ETH|SOL|XRP|DOGE|ADA|BNB|LTC|DOT|AVAX)$/.test(s) ? "&kind=crypto" : ""}`); if (!alive) return;
      set(out, h("div", { class: "statbox" }, stat("Last", money(a.last)), stat("Trend", a.trend, a.trend === "uptrend" ? "ok" : a.trend === "downtrend" ? "err" : ""), stat("RSI (14)", a.rsi14 == null ? "n/a" : a.rsi14, a.rsi14 > 70 ? "warn" : a.rsi14 < 30 ? "warn" : ""), stat("Volatility (ann.)", a.volatility_pct == null ? "n/a" : `${a.volatility_pct}%`),
        stat("30-day range", `${money(a.low_30d)} – ${money(a.high_30d)}`), stat("1 month", pct(a.return_1m_pct), a.return_1m_pct > 0 ? "ok" : "err"), stat("3 months", pct(a.return_3m_pct))), h("div", { class: "muted", style: { fontSize: "12px" } }, `${a.points} daily closes from ${a.source}${a.stale ? ` · STALE ${a.stale}s` : ""}. Lines: price (cyan), 20-day average (violet), 50-day average (amber). Strip: RSI.`));
      const c = cv.getContext("2d"), dpr = window.devicePixelRatio || 1, w = cv.clientWidth || 500, hh = cv.clientHeight || 220; cv.width = w * dpr; cv.height = hh * dpr; c.scale(dpr, dpr); c.clearRect(0, 0, w, hh);
      const all = [...a.close, ...a.sma20.filter((v) => v != null), ...a.sma50.filter((v) => v != null)], lo = Math.min(...all), hi = Math.max(...all), sp = hi - lo || 1, n = a.close.length;
      const line = (arr, color) => { c.beginPath(); let st = false; arr.forEach((v, i) => { if (v == null) return; const x = (i / (n - 1)) * (w - 8) + 4, y = hh - 12 - ((v - lo) / sp) * (hh - 24); st ? c.lineTo(x, y) : c.moveTo(x, y); st = true; }); c.strokeStyle = color; c.lineWidth = 1.6; c.stroke(); };
      line(a.close, "#38d6ff"); line(a.sma20, "#a98bff"); line(a.sma50, "#ffaa28"); c.fillStyle = "#7f93b0"; c.font = "10px monospace"; c.fillText(hi.toFixed(2), 4, 10); c.fillText(lo.toFixed(2), 4, hh - 2);
      const r = rv.getContext("2d"); rv.width = w * dpr; rv.height = 70 * dpr; r.scale(dpr, dpr); r.clearRect(0, 0, w, 70);
      [[30, "rgba(47,227,155,.4)"], [70, "rgba(255,80,100,.4)"]].forEach(([lvl, col]) => { r.strokeStyle = col; r.beginPath(); r.moveTo(0, 66 - lvl * 0.62); r.lineTo(w, 66 - lvl * 0.62); r.stroke(); });
      r.beginPath(); let st = false; a.rsi.forEach((v, i) => { if (v == null) return; const x = (i / (n - 1)) * (w - 8) + 4, y = 66 - v * 0.62; st ? r.lineTo(x, y) : r.moveTo(x, y); st = true; }); r.strokeStyle = "#ff63c8"; r.lineWidth = 1.4; r.stroke();
      const sg = await get("/api/trading/signals").catch(() => null); if (!alive || !sg) return;
      const mine = sg.signals.filter((x) => x.symbol === a.symbol);
      set(sig, card("Signals for this asset", mine.length ? h("div", { class: "col" }, mine.map((x) => h("div", { class: "row wrap" }, pill(x.direction, x.direction === "bullish" ? "ok" : "err"), h("b", {}, x.type), h("span", { class: "muted" }, x.detail))), h("div", { class: "muted", style: { fontSize: "11px" } }, sg.disclaimer)) : h("div", { class: "muted" }, `No signal on ${a.symbol} right now. Signals are computed for a fixed watch set; ${sg.disclaimer}`)));
    } catch (e) { set(out, h("div", { class: "banner err" }, `No real analysis available for ${s}: ${e.message.slice(0, 200)}`)); lineChart(cv, []); }
  }
  set(body, h("div", { class: "row wrap" }, symIn, btn("Analyse", run, "primary sm"), h("span", { class: "muted" }, "stocks (AAPL), crypto (BTC), forex (EURUSD=X), commodities (GC=F)")), out, cv, rv, sig);
  symIn.addEventListener("keydown", (e) => e.key === "Enter" && run()); run();
  return () => { alive = false; };
}

// ------------------------------------------------------------------ AI tower (avatar conversation)
function aiDash(body, id, ctx) {
  const log = h("div", { class: "col", style: { maxHeight: "46vh", overflowY: "auto" } }), inp = h("input", { class: "input", placeholder: "Ask JARVIS about the market…", "aria-label": "Ask JARVIS" });
  let busy = false;
  const say = (who, text, extra) => { log.append(h("div", { class: `tc-msg ${who}` }, h("small", { class: "muted" }, who === "me" ? "You" : "JARVIS"), h("div", {}, text), extra || null)); log.scrollTop = log.scrollHeight; };
  async function ask(q) {
    if (busy || !q.trim()) return; busy = true; say("me", q); inp.value = ""; const wait = h("div", { class: "muted" }, "Reading the live market data…"); log.append(wait);
    try {
      const r = await post("/api/trading/avatar/ask", { question: q }); wait.remove();
      say("jv", r.answer, h("div", { class: "row wrap", style: { marginTop: "4px" } }, r.source === "ai" ? pill(`AI model ${r.model}`, "info") : pill("direct data summary – no AI model used", "warn"), h("small", { class: "muted" }, `data from ${ago(r.data_ts)}`), btn("🔊", () => voice.say(r.answer), "sm icon")));
      if (r.note) log.append(h("div", { class: "muted", style: { fontSize: "11px" } }, r.note)); ctx.avatarSay(r.answer.split(/(?<=[.!?])\s/)[0]);
    } catch (e) { wait.remove(); say("jv", `I couldn't answer: ${e.message}`); }
    busy = false;
  }
  set(body, h("div", { class: "banner" }, "Answers use only the live data shown in the city. If the data does not contain it, JARVIS says so. Signals are observations, not financial advice."),
    h("div", { class: "row wrap" }, ["What's moving?", "How is my portfolio?", "Any trading opportunities?", "Explain the market mood"].map((s) => btn(s, () => ask(s), "sm"))), log, h("div", { class: "row" }, h("div", { style: { flex: 1 } }, inp), btn("Ask", () => ask(inp.value), "primary sm")));
  inp.addEventListener("keydown", (e) => e.key === "Enter" && ask(inp.value));
  const s = ctx.snap(); if (s) say("jv", s.brief, h("div", { class: "row wrap" }, pill("generated from live data", "ok")));
  return () => {};
}

// ------------------------------------------------------------------ news + signals + sentiment
function newsDash(body, id, ctx) {
  const box = h("div", { class: "col" }); set(body, box); let alive = true;
  const draw = async () => {
    const s = ctx.snap(); if (!s) return; const se = s.sentiment, fg = se.fear_greed || {};
    const sg = await get("/api/trading/signals").catch(() => null); if (!alive) return;
    set(box, dataNote(s, /news|fear/i),
      h("div", { class: "statbox" }, stat("Market breadth", se.score == null ? "n/a" : `${se.label} (${se.score})`, se.label === "bullish" ? "ok" : se.label === "bearish" ? "err" : ""), stat("Assets up today", se.breadth_up == null ? "n/a" : `${se.breadth_up} of ${se.tracked}`), stat("Average move", se.avg_change_pct == null ? "n/a" : pct(se.avg_change_pct)),
        stat("Crypto Fear & Greed", fg.value == null ? "n/a" : `${fg.value} – ${fg.label}`)), h("div", { class: "muted", style: { fontSize: "11px" } }, `Breadth = ${se.method || "share of tracked assets up"}. Fear & Greed: ${fg.source || fg.reason || ""}.`),
      card("Technical signals", sg ? (sg.signals.length ? h("div", { class: "col" }, sg.signals.map((x) => h("div", { class: "row wrap" }, pill(x.direction, x.direction === "bullish" ? "ok" : "err"), h("b", {}, x.symbol), h("span", {}, x.type), h("span", { class: "muted" }, x.detail))), sg.problems.length ? h("div", { class: "muted", style: { fontSize: "11px" } }, `Could not analyse: ${sg.problems.map((p) => p.symbol).join(", ")}`) : null, h("div", { class: "muted", style: { fontSize: "11px" } }, sg.disclaimer)) : h("div", { class: "muted" }, `No signals right now across the watch set. ${sg.problems.length ? `${sg.problems.length} symbol(s) could not be analysed (${sg.problems[0].reason.slice(0, 60)}).` : ""}`)) : empty("Signals unavailable.")),
      card("Headlines (your configured news feeds)", s.news.length ? h("div", { class: "col" }, s.news.map((n) => h("div", {}, h("a", { href: n.link, target: "_blank", rel: "noopener noreferrer" }, n.title), h("div", { class: "muted", style: { fontSize: "11px" } }, n.source || "")))) : empty("No headlines available.")));
  };
  draw(); const off = ctx.onData(draw); return () => { alive = false; off(); };
}

// ------------------------------------------------------------------ risk
function riskDash(body, id, ctx) {
  const box = h("div", { class: "col" }); set(body, box);
  const draw = () => {
    const s = ctx.snap(); if (!s) return; const r = s.risk;
    set(box, h("div", { class: `banner ${r.level === "high" ? "err" : r.level === "elevated" ? "warn" : "ok"}` }, h("b", {}, `Risk level: ${r.level.toUpperCase()}`), " – paper account only."),
      r.warnings.length ? h("div", { class: "col" }, r.warnings.map((w) => h("div", { class: "banner warn" }, w))) : h("div", { class: "muted" }, "No risk warnings."),
      h("div", { class: "statbox" }, stat("Invested", `${r.invested_pct}%`), stat("Cash", `${r.cash_pct}%`), stat("Largest position", r.largest_position ? `${r.largest_position} ${r.largest_position_pct}%` : "none"), stat("Position limit", `${r.limit_position_pct}%`),
        stat("Concentration (HHI)", r.concentration_hhi, r.concentration_hhi > 5000 ? "warn" : ""), stat("Max drawdown", r.max_drawdown_pct == null ? "n/a" : `${r.max_drawdown_pct}%`, r.max_drawdown_pct < -10 ? "err" : ""), stat("Equity volatility", r.equity_volatility_pct == null ? "n/a (needs more trades)" : `${r.equity_volatility_pct}%`)),
      card("Exposure by asset class", Object.keys(r.exposure_by_class).length ? h("div", { class: "col" }, Object.entries(r.exposure_by_class).map(([k, v]) => h("div", { class: "row", style: { gap: "8px" } }, h("span", { style: { width: "110px" } }, k), h("div", { class: "bar", style: { flex: 1 } }, h("i", { style: { width: `${Math.min(100, v)}%` } })), h("b", { class: "mono" }, `${v}%`)))) : empty("No open positions, so no exposure.")),
      h("div", { class: "muted", style: { fontSize: "11px" } }, "HHI: 10,000 = everything in one asset; under ~2,500 is well spread. Drawdown is measured on the paper account's equity curve."));
  };
  draw(); const off = ctx.onData(draw); return () => off();
}

// ------------------------------------------------------------------ data sources (opened from the status pill)
export function dataSourcesPanel(host, ctx) {
  const s = ctx.snap();
  const key = h("input", { class: "input", type: "password", placeholder: "Finnhub API key (free at finnhub.io)", autocomplete: "off" });
  set(host, h("div", { class: "col" }, h("div", { class: "row wrap" }, h("h3", { style: { margin: 0 } }, "Data sources"), h("span", { style: { marginLeft: "auto" } }), btn("Close ✕", ctx.exit, "sm")),
    h("div", { class: "muted" }, "Everything in the city comes from these providers. Nothing is estimated or filled in."),
    h("table", { class: "table" }, [["Stocks & ETFs", "Yahoo Finance (live); Finnhub if you add a key"], ["Crypto", "CoinGecko; Binance as backup"], ["Forex", "Yahoo Finance (live); ECB reference rates via Frankfurter as backup (daily, delayed)"], ["Commodities", "Yahoo Finance; gold-api.com spot for gold, silver, copper (no daily change)"],
      ["Sentiment", "Breadth of the tracked assets + alternative.me crypto Fear & Greed"], ["News", "Your configured RSS feeds (Settings)"], ["Portfolio & risk", "Your paper-trading database"]].map(([a, b]) => h("tr", {}, h("td", {}, h("b", {}, a)), h("td", { class: "muted" }, b)))),
    s?.unavailable.length ? card("Right now", h("div", { class: "col" }, s.unavailable.map((u) => h("div", {}, pill(u.section, "warn"), " ", u.reason)))) : h("div", { class: "banner ok" }, "All sections are returning live data."),
    isDesktop ? card("Optional: real-time US stocks", h("div", { class: "col" }, h("div", { class: "muted" }, "A free Finnhub key gives live stock quotes when Yahoo is rate-limiting this connection. Stored encrypted; never shown again."), h("div", { class: "row wrap" }, h("div", { style: { flex: 1, minWidth: "200px" } }, key),
      btn("Save key", async () => { try { await put("/api/settings/secrets", { secrets: { finnhub_api_key: key.value } }); key.value = ""; toast({ title: "Finnhub key saved", body: "Refreshing market data…" }); ctx.refresh(true); } catch (e) { toast({ title: "Not saved", body: e.message, level: "error" }); } }, "primary sm")))) : null));
}
