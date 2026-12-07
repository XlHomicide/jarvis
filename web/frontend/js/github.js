// GitHub Repository Manager – discover, inspect and assess open-source repositories before integration.
// Search, a per-repo assessment scorecard (activity, licence, dependencies, security advisories, Kali/JARVIS fit,
// recommendation), README view, and saved assessments. Everything here is read-only GitHub API; nothing clones or runs
// repository code. Integrating a repo is a separate, approval-gated module action. See core/github_repos.py.
import { get } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const recPill = (r) => pill(r, r === "recommended" ? "ok" : r === "consider" ? "warn" : "err");

export async function github(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let o;
    try { o = await get("/api/github/overview"); }
    catch (e) { set(box, card("GitHub Manager", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    // ---- search
    const q = h("input", { class: "input", style: "flex:1", placeholder: "search repositories, e.g. 'osint username recon'" });
    const results = h("div", { class: "col" });
    const doSearch = async () => {
      if (!q.value.trim()) return;
      results.replaceChildren(h("div", { class: "muted" }, "Searching…"));
      try {
        const r = await get(`/api/github/search?q=${encodeURIComponent(q.value.trim())}&limit=12`);
        set(results, ...(r.results.length ? r.results.map(resultRow) : [empty("No repositories found.")]));
      } catch (e) { set(results, empty(e.message)); }
    };
    q.addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
    const searchCard = card("Find a repository", h("div", { class: "col" },
      h("div", { class: "row" }, q, btn("Search", doSearch, "primary")), results));

    // ---- assess directly
    const repoIn = h("input", { class: "input", style: "flex:1", placeholder: "owner/name or github.com URL" });
    const assessBtn = btn("Assess", async () => {
      if (!repoIn.value.trim()) return;
      assessBtn.disabled = true; assessBtn.textContent = "Assessing…";
      try { showCard(await get(`/api/github/assess?repo=${encodeURIComponent(repoIn.value.trim())}`)); render(); }
      catch (e) { toast({ title: "Not assessed", body: e.message, level: "error" }); }
      assessBtn.disabled = false; assessBtn.textContent = "Assess";
    }, "primary");
    const rl = o.rate_limit || {};
    const assessCard = card("Assess a repository", h("div", { class: "col" },
      h("div", { class: "row" }, repoIn, assessBtn),
      h("div", { class: "muted", style: "font-size:12px" },
        "Read-only: reads metadata, licence, dependencies and security advisories. Nothing is cloned or executed. "
        + (rl.remaining != null ? `API ${rl.remaining}/${rl.limit} left${rl.authenticated ? " (token)" : ""}.` : ""))));

    // ---- saved assessments
    const savedRows = (o.saved || []).length
      ? o.saved.map((s) => h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
          h("div", {}, recPill(s.recommendation), ` `, h("b", {}, s.full_name),
            h("span", { class: "muted", style: "font-size:12px" },
              ` · ${s.stars ?? "?"}★ · ${s.license || "no licence"} · ${s.activity} · score ${s.score} · ${ago(s.created_at)}`)),
          btn("Open", async () => {
            const d = await get(`/api/github/assessments/${s.id}`); showCard(d.card || {}); }, "sm")))
      : [empty("No assessments yet. Search for a tool, then assess it.")];
    const savedCard = card("Saved assessments", h("div", { class: "col" }, ...savedRows));

    set(box, searchCard, assessCard, savedCard);

    function resultRow(r) {
      return h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
        h("div", { style: "min-width:0" },
          h("a", { href: r.url, target: "_blank", rel: "noopener" }, h("b", {}, r.full_name)),
          r.archived ? pill("archived", "err") : null,
          h("div", { class: "muted", style: "font-size:12px" },
            `${r.stars ?? 0}★ · ${r.language || "—"} · ${r.license || "no licence"} · pushed ${r.pushed_at ? ago(Date.parse(r.pushed_at) / 1000) : "?"}`),
          r.description ? h("div", { style: "font-size:13px" }, r.description) : null),
        btn("Assess", async () => {
          try { showCard(await get(`/api/github/assess?repo=${encodeURIComponent(r.full_name)}`)); render(); }
          catch (e) { toast({ title: "Not assessed", body: e.message, level: "error" }); }
        }, "sm"));
    }
  }

  function showCard(c) {
    if (!c || !c.full_name) { toast({ title: "No data", body: "Assessment unavailable.", level: "error" }); return; }
    const line = (label, val) => h("div", { class: "row", style: "justify-content:space-between" },
      h("span", { class: "muted" }, label), h("span", {}, String(val ?? "—")));
    const list = (title, items, cls) => items && items.length
      ? h("div", { class: "col" }, h("b", {}, title), ...items.map((x) => h("div", { class: cls || "" }, "• " + x))) : null;
    const deps = Object.entries(c.dependencies || {}).map(([m, arr]) => `${m}: ${arr.length}`);
    const advs = (c.advisories || []).map((a) => `${a.severity || "?"} — ${a.summary || a.ghsa_id}`);
    const rels = (c.releases || []).map((r) => `${r.tag || r.name}${r.prerelease ? " (pre)" : ""}`);
    modal(`${c.full_name}  ·  ${c.recommendation ? c.recommendation.toUpperCase() : ""}`,
      h("div", { class: "col" },
        h("div", { class: "row wrap" }, recPill(c.recommendation), pill(`score ${c.score}`, c.score >= 4 ? "ok" : c.score >= 1 ? "warn" : "err"),
          c.archived ? pill("archived", "err") : null, c.kali_compatible ? pill("Kali ok", "ok") : pill("Kali unclear", ""),
          pill(`JARVIS fit: ${c.jarvis_fit}`, c.jarvis_fit === "good" ? "ok" : "")),
        c.description ? h("div", { class: "muted" }, c.description) : null,
        line("Stars", c.stars), line("Forks", c.forks), line("Licence", c.license || "none"),
        line("Language", c.language), line("Last push", c.pushed_at ? `${c.pushed_at} (${c.days_since_push}d ago)` : "?"),
        line("Activity", c.activity), line("Size", `${c.size_mb} MB`),
        line("Dependencies", `${c.dependency_count}${deps.length ? " — " + deps.join(", ") : ""}`),
        line("Security advisories", c.advisory_count),
        list("Signals", c.signals, "ok-text"), list("Flags / risks", c.flags, "warn-text"),
        list("Advisories", advs), list("Recent releases", rels),
        h("a", { href: c.url, target: "_blank", rel: "noopener" }, "Open on GitHub"),
        h("div", { class: "row" },
          btn("View README", async () => {
            try { const d = await get(`/api/github/readme?repo=${encodeURIComponent(c.full_name)}`);
              modal(`README · ${c.full_name}`, h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, d.readme || "(no README)")); }
            catch (e) { toast({ title: "No README", body: e.message, level: "error" }); }
          }, "sm")),
        h("div", { class: "muted", style: "font-size:12px" }, c.note || "")));
  }

  await render();
}
