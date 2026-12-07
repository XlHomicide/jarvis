// Threat Intelligence Centre – IOC analysis, CVE lookup, reputation and YARA/Sigma rule management.
// Read-only analysis; a match is a signal to investigate, not proof of malice. Reputation needs an API key configured
// in Settings. Actions go through /api/tools/execute. See core/threatintel.py and agents/threat_agent.py.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);

async function tool(name, args = {}) {
  const r = await post("/api/tools/execute", { tool: name, args });
  if (!r.ok || r.result?.error) toast({ title: "Not done", body: r.error || r.result?.error || "", level: "error" });
  return r;
}

export async function threat(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let o;
    try { o = await get("/api/threat/overview"); }
    catch (e) { set(box, card("Threat Intelligence", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    const st = o.status || {};
    const rs = st.reputation_sources || {};
    const statusCard = card("Sources", h("div", { class: "col" },
      h("div", { class: "row wrap" }, pill(`VirusTotal ${rs.virustotal ? "key set" : "no key"}`, rs.virustotal ? "ok" : ""),
        pill(`AbuseIPDB ${rs.abuseipdb ? "key set" : "no key"}`, rs.abuseipdb ? "ok" : ""),
        pill("CVE: CIRCL (no key)", "ok")),
      h("div", { class: "muted", style: "font-size:12px" }, "A match or feed hit is a signal to investigate — never proof of malicious activity.")));

    // ---- IOC extraction
    const iocText = h("textarea", { class: "input", rows: "4", style: "width:100%", placeholder: "paste logs, an email, a report… IOCs (incl. defanged like 1[.]2[.]3[.]4 / hxxp://) will be extracted" });
    const iocBtn = btn("Extract IOCs", async () => {
      if (!iocText.value.trim()) return;
      const r = await tool("ti_extract_iocs", { text: iocText.value });
      if (r.ok && r.result && !r.result.error) showIocs(r.result);
    }, "primary");
    const iocCard = card("Extract indicators", h("div", { class: "col" }, iocText, h("div", { class: "row" }, iocBtn)));

    // ---- CVE + reputation
    const cveIn = h("input", { class: "input", placeholder: "CVE-2024-3094" });
    const cveBtn = btn("Look up CVE", async () => { if (cveIn.value.trim()) { const r = await tool("ti_cve", { cve: cveIn.value.trim() }); if (r.ok && r.result) showCve(r.result); } }, "sm");
    const repIn = h("input", { class: "input", placeholder: "IP, domain, URL or file hash" });
    const repBtn = btn("Reputation", async () => { if (repIn.value.trim()) { const r = await tool("ti_reputation", { indicator: repIn.value.trim() }); if (r.ok && r.result && !r.result.error) showRep(r.result); } }, "sm");
    const lookCard = card("Look up", h("div", { class: "col" },
      h("div", { class: "row" }, cveIn, cveBtn), h("div", { class: "row" }, repIn, repBtn)));

    // ---- rules
    const rkind = h("select", { class: "input" }, h("option", { value: "yara" }, "YARA"), h("option", { value: "sigma" }, "Sigma"));
    const rname = h("input", { class: "input", placeholder: "rule name" });
    const rtext = h("textarea", { class: "input", rows: "4", style: "width:100%", placeholder: "paste the YARA/Sigma rule text" });
    const addRule = btn("Add rule", async () => {
      if (!rname.value.trim() || !rtext.value.trim()) return;
      const r = await tool("ti_add_rule", { kind: rkind.value, name: rname.value.trim(), text: rtext.value });
      if (r.ok && r.result && !r.result.error) { rname.value = rtext.value = ""; toast({ title: "Rule stored", body: r.result.valid_note || "", level: "info" }); render(); }
    }, "sm primary");
    const ruleRows = (o.rules || []).length
      ? o.rules.map((r) => h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
          h("div", {}, pill(r.kind, ""), ` `, h("b", {}, r.name), h("span", { class: "muted", style: "font-size:12px" }, ` · ${ago(r.created_at)}`)),
          h("div", { class: "row" },
            btn("View", async () => { const d = await get(`/api/threat/rules/${r.id}`); modal(`${d.kind} · ${d.name}`, h("pre", { style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, d.text)); }, "sm"),
            btn("Delete", async () => { await tool("ti_delete_rule", { rule_id: r.id }); render(); }, "sm danger"))))
      : [empty("No detection rules stored.")];
    const ruleCard = card(`Detection rules (${(o.rules || []).length})`, h("div", { class: "col" },
      h("div", { class: "row" }, rkind, rname), rtext, h("div", { class: "row" }, addRule), ...ruleRows));

    set(box, statusCard, iocCard, lookCard, ruleCard);
  }

  function showIocs(r) {
    const ind = r.indicators || {};
    const blocks = Object.keys(ind).length
      ? Object.entries(ind).map(([k, arr]) => h("div", {}, h("b", {}, `${k} (${arr.length})`),
          h("pre", { style: "max-height:25vh;overflow:auto;white-space:pre-wrap" }, arr.join("\n"))))
      : [empty("No indicators found.")];
    modal(`Indicators (${r.count})`, h("div", { class: "col" }, ...blocks,
      h("div", { class: "muted", style: "font-size:12px" }, r.note || "")));
  }
  function showCve(r) {
    const line = (l, v) => v != null ? h("div", { class: "row", style: "justify-content:space-between" }, h("span", { class: "muted" }, l), h("span", {}, String(v))) : null;
    modal(r.cve, h("div", { class: "col" }, line("Source", r.source), line("CVSS", r.cvss), line("Published", r.published),
      r.summary ? h("div", {}, r.summary) : null,
      (r.references || []).length ? h("div", {}, h("b", {}, "References"), ...r.references.slice(0, 10).map((u) => h("div", {}, h("a", { href: u, target: "_blank", rel: "noopener" }, u)))) : null,
      h("div", { class: "muted", style: "font-size:12px" }, r.note || "")));
  }
  function showRep(r) {
    modal(`Reputation · ${r.indicator}`, h("div", { class: "col" },
      h("div", { class: "row wrap" }, pill(r.type, ""), r.available ? pill("live", "ok") : pill("no source", "warn")),
      h("pre", { style: "max-height:40vh;overflow:auto;white-space:pre-wrap" }, typeof r.result === "string" ? r.result : JSON.stringify(r.result, null, 2)),
      h("div", { class: "muted", style: "font-size:12px" }, r.note || "")));
  }

  await render();
}
