// Module discovery panel (inside Modules): manifests found in the tree, real dependency status, install with live
// progress, verification, history and rollback. A dependency counts as ready only when it was verified by importing it.
import { bus, get, isDesktop, post } from "./api.js";
import { card, empty, h, modal, pill, toast } from "./ui.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const ST = { verified: "ok", missing: "err", incompatible: "err", unverified: "warn", invalid: "err" };

export function discoveryPanel() {
  const box = h("div", { class: "col" }), logPre = h("pre", { class: "out", style: { maxHeight: "240px", overflow: "auto", display: "none" } });
  let data = null, open = new Set();

  async function scan() {
    set(box, empty("Scanning manifests and checking each dependency in the real environment…"));
    try { data = await get("/api/discovery/scan"); } catch (e) { return set(box, h("div", { class: "banner err" }, `Scan failed: ${e.message}`)); }
    const hist = await get("/api/discovery/history").catch(() => []);
    draw(hist);
  }

  function draw(hist) {
    const bad = data.manifests.reduce((n, m) => n + (m.deps || []).filter((d) => d.status !== "verified").length, 0);
    set(box,
      h("div", { class: `banner ${bad ? "warn" : "ok"}` }, bad ? `${bad} dependency problem(s) found across ${data.manifests.length} manifest(s).` : `All dependencies in ${data.manifests.length} manifest(s) are installed and verified by import.`,
        h("span", { class: "muted" }, ` Python ${data.python}. Scanned ${new Date(data.scanned_at * 1000).toLocaleTimeString()}.`)),
      ...data.manifests.map((m) => {
        const need = (m.deps || []).filter((d) => d.status === "missing" || d.status === "incompatible");
        const shown = open.has(m.path);
        return h("div", { class: "col", style: { borderTop: "1px solid var(--line)", paddingTop: "8px" } },
          h("div", { class: "row wrap" }, h("b", { class: "mono" }, m.path), pill(m.ecosystem), m.error ? pill("unreadable", "err") : m.ready ? pill("ready", "ok") : pill("needs attention", "warn"),
            ...Object.entries(m.summary || {}).map(([k, v]) => pill(`${v} ${k}`, ST[k] || "")), m.python && !m.python.compatible ? pill(`needs Python ${m.python.required}`, "err") : null,
            h("span", { style: { marginLeft: "auto" } }), btn(shown ? "Hide" : "Details", () => { shown ? open.delete(m.path) : open.add(m.path); draw(hist); }, "sm"),
            isDesktop && need.length ? btn(`Install ${need.length} missing…`, () => install(m, need), "primary sm") : null),
          m.error ? h("div", { class: "banner err" }, m.error) : null,
          m.packages_with_install_scripts?.length ? h("div", { class: "muted" }, `Packages declaring install scripts (not run by JARVIS): ${m.packages_with_install_scripts.join(", ")}`) : null,
          shown ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["Package", "Required", "Installed", "Status", "Detail"].map((x) => h("th", {}, x))),
            m.deps.map((d) => h("tr", {}, h("td", {}, d.name), h("td", { class: "mono" }, d.spec || "any"), h("td", { class: "mono" }, d.installed || "–"), h("td", {}, pill(d.status, ST[d.status] || "")), h("td", { class: "muted" }, d.detail))))) : null);
      }),
      data.install_scripts_found.length ? card("Module install scripts (never run automatically)", h("div", { class: "col" }, data.install_scripts_found.map((s) => h("div", { class: "row" }, h("span", { class: "mono" }, s), btn("View", async () => { const r = await get(`/api/discovery/script?path=${encodeURIComponent(s)}`); modal(s, h("pre", { class: "out", style: { maxHeight: "60vh", overflow: "auto" } }, r.content), []); }, "sm"))), h("div", { class: "muted" }, data.install_scripts_note))) : null,
      data.extensions.length ? h("div", { class: "muted" }, `Extensions found: ${data.extensions.map((e) => e.id || e.path).join(", ")}`) : null,
      logPre,
      card("Installation history", hist.length ? h("div", { class: "tbl-scroll" }, h("table", { class: "table" }, h("tr", {}, ["#", "When", "Manifest", "Packages", "Result", "Verified", ""].map((x) => h("th", {}, x))),
        hist.slice(0, 20).map((r) => h("tr", {}, h("td", {}, r.id), h("td", { class: "muted" }, new Date(r.at * 1000).toLocaleString()), h("td", { class: "mono" }, r.manifest), h("td", {}, r.packages.join(", ")),
          h("td", {}, pill(r.rolled_back ? "rolled back" : r.ok ? "ok" : "failed", r.rolled_back ? "" : r.ok ? "ok" : "err")), h("td", {}, r.verified ? "yes" : "no"),
          h("td", {}, isDesktop && r.ok && !r.rolled_back && r.action === "install" ? btn("Roll back", () => rollback(r), "sm") : null))))) : empty("No installs yet.")));
  }

  async function install(m, need) {
    const ok = await modal(`Install into this environment?`, h("div", { class: "col" }, h("div", {}, `${m.path}`), h("ul", {}, need.map((d) => h("li", {}, `${d.name}${d.spec ? " " + d.spec : ""} – ${d.status}`))),
      h("div", { class: "muted" }, m.ecosystem === "npm" ? "npm runs with --ignore-scripts, so no package install script executes." : "Installed with pip into the JARVIS Python environment, then each package is verified by importing it. You can roll back afterwards.")),
      [{ label: "Install" }]);
    if (!ok) return;
    try { const r = await post("/api/discovery/install", { manifest: m.path }); watch(r.job_id); } catch (e) { toast({ title: "Install refused", body: e.message, level: "error" }, 10000); }
  }
  async function rollback(r) {
    if (!(await modal("Roll back this install?", h("div", {}, `Restore the state before install #${r.id} (${r.packages.join(", ")}).`), [{ label: "Roll back", class: "danger" }]))) return;
    try { const x = await post(`/api/discovery/rollback/${r.id}`); watch(x.job_id); } catch (e) { toast({ title: "Rollback refused", body: e.message, level: "error" }, 10000); }
  }
  async function watch(jid) {
    logPre.style.display = ""; logPre.textContent = "Starting…";
    for (;;) {
      const j = await get(`/api/discovery/jobs/${jid}`).catch(() => null); if (!j) break;
      logPre.textContent = j.log.join("\n") || "…"; logPre.scrollTop = logPre.scrollHeight;
      if (j.status !== "running") {
        toast({ title: j.status === "done" ? "Done – verified" : "Failed", body: j.error ? j.error.slice(0, 200) : (j.result?.verified || []).map((v) => v.name).join(", "), level: j.status === "done" ? "info" : "error" }, 12000);
        break;
      }
      await new Promise((r) => setTimeout(r, 1000));
    }
    scan();
  }

  const el = card("Discovery & dependencies", h("div", { class: "col" }, h("div", { class: "row wrap" }, btn("Scan now", scan, "primary sm"),
    h("span", { class: "muted" }, "Finds requirements.txt, pyproject.toml, setup.py and package.json across the project and checks each dependency for real.")), box));
  set(box, empty("Press “Scan now” to check every manifest against the real environment."));
  return el;
}
