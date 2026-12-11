// Trading Centre – PAPER (virtual money, real quotes) and REAL (broker accounts) are separate tabs with separate
// data sources; balances are never combined. Prices come from the backend's real market-data sources; when a quote
// cannot be fetched the UI says so instead of showing a number.
import { api, get, isDesktop, post } from "./api.js";
import { card, empty, form, h, modal, pill, toast } from "./ui.js";
import { lifecycle } from "./lifecycle.js";
import { paperGame } from "./tradinggame.js";
import { tradingCity } from "./tradingcity.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const stat = (label, value, cls = "") => h("div", { class: `stat ${cls}` }, h("small", {}, label), h("b", {}, value ?? "–"));
const money = (n, c = "USD") => (n == null ? "–" : new Intl.NumberFormat(undefined, { style: "currency", currency: c }).format(n));
const pct = (n) => (n == null ? "–" : `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`);
const cls = (n) => (n > 0 ? "ok" : n < 0 ? "err" : "");

async function call(fn, ok) {
  try {
    const r = await fn();
    if (r && r.pending_approval) toast({ title: "Approval requested", body: `Request #${r.approval_id}`, level: "warning" }, 9000);
    else if (r && r.ok === false) toast({ title: "Trade not executed", body: r.error, level: "error" }, 12000);
    else if (ok) toast({ title: ok });
    return r;
  } catch (e) { toast({ title: "Trading", body: e.message, level: "error" }, 12000); return null; }
}

export async function trading(root) {
  let tab = sessionStorage.getItem("jarvis_trade_tab") || "city";
  const tabs = h("div", { class: "tabs" }), body = h("div", { class: "col" });
  const mk = (id, label) => h("button", { class: `tab ${tab === id ? "active" : ""}`, onclick: () => { tab = id; sessionStorage.setItem("jarvis_trade_tab", id); render(); } }, label);

  async function render() {
    set(tabs, mk("city", "Trading City"), mk("paper", "Paper trading (virtual money)"), mk("real", "Real trading (broker accounts)"));
    if (tab !== "paper") { game?.destroy(); game = null; }
    if (tab !== "city") { cityView?.destroy(); cityView = null; }
    set(body, empty("Loading…"));
    try { await (tab === "city" ? city() : tab === "paper" ? paper() : real()); } catch (e) { set(body, card(null, h("div", { class: "banner err" }, e.message))); }
  }

  // ------------------------------------------------------------------ PAPER (the game floor lives in tradinggame.js)
  let game = null, cityView = null;
  async function city() {
    cityView?.destroy(); const box = h("div", { class: "col" }); set(body, box);
    cityView = await tradingCity(box, { openTab: (t) => { tab = t; sessionStorage.setItem("jarvis_trade_tab", t); render(); }, reload: () => render() });
  }
  async function paper() {
    game?.destroy(); const box = h("div", { class: "col" }); set(body, box);
    game = await paperGame(box);
  }

  // ------------------------------------------------------------------ REAL
  async function real() {
    const brokers = await get("/api/trading/brokers");
    const b = brokers[0];
    const parts = [h("div", { class: "banner warn" }, h("b", {}, "REAL TRADING"), " – connects to a regulated broker account. Disabled until a broker is connected and verified. Orders are only ever placed from this page, after an explicit confirmation; JARVIS's AI can preview but never place a real order.")];
    if (!b.real_trading_enabled) {
      parts.push(card(`Connect ${b.name}`, h("div", { class: "col" },
        h("div", { class: "banner" }, `Real trading is DISABLED. ${b.credentials_stored ? "Stored credentials were not verified by the broker." : "No broker credentials are stored."}`),
        isDesktop ? btn(`Connect ${b.name}…`, async () => {
          const f = await form(`Connect ${b.name}`, [{ name: "key_id", label: "API key ID" }, { name: "secret_key", label: "API secret key", type: "password" },
            { name: "environment", label: "Environment", type: "select", options: [{ value: "paper", label: "paper (broker's own practice account)" }, { value: "live", label: "LIVE (real money)" }], value: "paper" }], "Verify & connect");
          if (!f) return;
          try { await post("/api/trading/brokers/connect", { broker: b.id, key_id: f.key_id.trim(), secret_key: f.secret_key.trim(), environment: f.environment }); toast({ title: `${b.name} connected and verified` }); }
          catch (e) { toast({ title: "Connection failed", body: e.message, level: "error" }, 12000); }
          render();
        }, "primary") : h("div", { class: "muted" }, "Broker credentials can only be entered from the desktop app."),
        h("div", { class: "muted" }, "Credentials are stored encrypted on this computer and are verified with the broker before trading is enabled. Alpaca's 'paper' environment is a broker-side practice account, separate from JARVIS's virtual account."))));
      return set(body, ...parts);
    }
    const ov = await get(`/api/trading/real/${b.id}`);
    const a = ov.account;
    const sym = h("input", { class: "input", placeholder: "Symbol", style: { maxWidth: "130px" } });
    const qty = h("input", { class: "input", type: "number", min: "0", step: "any", placeholder: "Quantity", style: { maxWidth: "120px" } });
    const type = h("select", { class: "input", style: { maxWidth: "110px" } }, ["market", "limit"].map((x) => h("option", { value: x }, x)));
    const lim = h("input", { class: "input", type: "number", step: "any", placeholder: "Limit price", style: { maxWidth: "120px" } });
    const place = async (side) => {
      const order = { symbol: sym.value.trim().toUpperCase(), side, qty: +qty.value, type: type.value, limit_price: type.value === "limit" ? +lim.value : null };
      if (!order.symbol || !(order.qty > 0)) return toast({ title: "Enter a symbol and quantity", level: "warning" });
      let pv;
      try { pv = await post(`/api/trading/real/${b.id}/preview`, order); } catch (e) { return toast({ title: "Preview failed", body: e.message, level: "error" }, 10000); }
      const ok = await modal(pv.real_money ? "CONFIRM REAL-MONEY ORDER" : "Confirm broker practice order", h("div", { class: "col" },
        h("div", { class: `banner ${pv.real_money ? "err" : "warn"}` }, pv.real_money ? "This will place a REAL order with REAL money." : "Broker practice environment – no real money."),
        h("table", { class: "table" }, [["Asset", pv.order.symbol], ["Side", pv.order.side.toUpperCase()], ["Order type", pv.order.type + (pv.order.limit_price ? ` @ ${pv.order.limit_price}` : "")], ["Quantity", pv.order.qty],
          ["Estimated price", `${money(pv.estimated_price)} (${pv.price_source})`], ["Estimated cost", money(pv.estimated_cost)], ["Fees", `${money(pv.fees)} – ${pv.fee_note || ""}`], ["Account", `${pv.broker} ${pv.account} (${pv.environment})`]]
          .map(([k, v]) => h("tr", {}, h("td", { class: "muted" }, k), h("td", { class: "mono" }, String(v)))))),
        [{ label: pv.real_money ? "Place REAL order" : "Place order", class: "danger" }]);
      if (!ok) return;
      try { const r = await post(`/api/trading/real/${b.id}/order`, { ...order, confirm_token: pv.confirm_token, confirmed: true }); toast({ title: "Order submitted", body: `${r.order_id} – ${r.status}` }); }
      catch (e) { toast({ title: "Order rejected", body: e.message, level: "error" }, 14000); }
      render();
    };
    set(body, ...parts,
      card(`${b.name} account ${a.account_number || ""}`, h("div", { class: "statbox" },
        stat("Environment", a.environment === "live" ? "LIVE – real money" : "broker practice", a.environment === "live" ? "err" : "warn"), stat("Status", a.status), stat("Cash", money(a.cash, a.currency || "USD")), stat("Equity", money(a.equity, a.currency || "USD")),
        stat("Buying power", money(a.buying_power, a.currency || "USD")), stat("Trading blocked", a.trading_blocked ? "YES" : "no", a.trading_blocked ? "err" : ""))),
      isDesktop ? card("Order ticket (preview first, then confirm)", h("div", { class: "row wrap" }, sym, qty, type, lim, btn("Preview BUY", () => place("buy"), "ok"), btn("Preview SELL", () => place("sell"), "danger"))) : h("div", { class: "banner" }, "Orders can only be placed from the desktop app."),
      card("Positions", ov.positions.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["Symbol", "Qty", "Avg cost", "Price", "Value", "P&L"].map((x) => h("th", {}, x))),
        ov.positions.map((p) => h("tr", {}, h("td", {}, p.symbol), h("td", {}, p.qty), h("td", {}, money(p.avg_cost)), h("td", {}, money(p.price)), h("td", {}, money(p.market_value)), h("td", {}, pill(money(p.unrealised_pnl), cls(p.unrealised_pnl))))))) : empty("No open positions.")),
      card("Order history", ov.orders.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["Symbol", "Side", "Qty", "Type", "Status", "Filled @", "Submitted"].map((x) => h("th", {}, x))),
        ov.orders.slice(0, 50).map((o) => h("tr", {}, h("td", {}, o.symbol), h("td", {}, o.side), h("td", {}, o.qty), h("td", {}, o.type), h("td", {}, pill(o.status)), h("td", {}, o.filled_avg_price || "–"), h("td", { class: "muted" }, o.submitted_at || ""))))) : empty("No orders.")),
      isDesktop ? btn("Disconnect broker (deletes stored credentials)", async () => { if (await modal("Disconnect broker?", h("div", {}, "Stored credentials will be deleted and real trading disabled."), [{ label: "Disconnect", class: "danger" }])) { await post(`/api/trading/brokers/${b.id}/disconnect`); render(); } }, "sm") : null);
  }

  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Trading Centre"), h("div", { class: "sub" }, "Paper trading and real broker trading are completely separate – balances are never mixed."))), tabs, body);
  await render();
  return lifecycle(() => { game?.destroy(); cityView?.destroy(); }, { onShow: () => { game?.show(); cityView?.show(); }, onHide: () => { game?.hide(); cityView?.hide(); } });
}
