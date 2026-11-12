// Integrations / plugin registry.
import { get, post } from "../api.js";
import { h, clear, tag, loading, empty } from "../util.js";
import { toast } from "../ui/overlays.js";
import { viewHead, btn } from "./common.js";

export function render(container) {
  const grid = h("div", { class: "grid cols-3" }, loading());
  container.append(viewHead("Integrations", "Plugins declare their permissions, tools, configuration and health. Nothing is reported as working until it is."), grid);

  async function load() {
    try {
      const rows = await get("/api/plugins");
      clear(grid, rows.length ? rows.map(card) : empty("No plugins installed."));
    } catch (e) { clear(grid, empty(e.message)); }
  }

  function card(p) {
    const cfgInputs = {};
    const statusCls = p.status === "ok" ? "ok" : p.status === "disabled" ? "" : (p.status === "unconfigured" || p.status === "missing_dependency" ? "warn" : "err");
    const toggle = h("label", { class: "switch" }, h("input", { type: "checkbox", checked: p.enabled, onchange: async (e) => {
      try { await post(`/api/plugins/${p.name}/enabled`, { enabled: e.target.checked }); load(); } catch (err) { toast("Failed", err.message, "error"); e.target.checked = !e.target.checked; }
    } }), h("span", { class: "track" }));
    const cfg = Object.entries(p.config_schema || {}).map(([k, spec]) => {
      const input = spec.type === "boolean" ? h("input", { type: "checkbox" }) : h("input", { type: spec.type === "number" ? "number" : "text", placeholder: String(spec.default ?? "") });
      cfgInputs[k] = { input, spec };
      return h("label", { class: spec.type === "boolean" ? "inline-check" : "field" }, spec.type === "boolean" ? [input, spec.description || k] : [h("span", {}, k), input, spec.description ? h("span", { class: "field-help" }, spec.description) : null]);
    });
    const secrets = (p.secrets || []).map((s) => {
      const input = h("input", { type: "password", placeholder: "stored encrypted — enter to set/replace" });
      return h("label", { class: "field" }, h("span", {}, `secret: ${s}`), h("div", { class: "btn-row" }, h("div", { style: { flex: 1 } }, input),
        h("button", { class: "btn sm", onclick: async () => { if (!input.value) return; try { await post("/api/secrets", { name: `plugin.${p.name}.${s}`, value: input.value }); input.value = ""; toast("Secret saved", s, "success"); load(); } catch (e) { toast("Failed", e.message, "error"); } } }, "Save")));
    });
    return h("section", { class: "panel" },
      h("div", { class: "panel-head" }, h("span", { class: "panel-title" }, p.title), h("span", { class: "grow" }), toggle),
      h("div", { class: "panel-body" },
        h("div", { class: "dim", style: { fontSize: "13px" } }, p.description),
        h("div", { class: "btn-row", style: { margin: "8px 0" } }, tag(p.status, statusCls), tag(`v${p.version}`), tag(`max risk: ${p.max_risk}`, `risk-${p.max_risk}`), p.builtin ? tag("built-in") : tag("user")),
        p.detail ? h("div", { class: `callout ${statusCls === "err" ? "err" : "warn"}`, style: { fontSize: "12px" } }, p.detail) : null,
        p.permissions?.length ? h("div", { class: "faint", style: { fontSize: "12px" } }, "Permissions: ", p.permissions.join(", ")) : null,
        p.tools?.length ? h("div", { class: "faint", style: { fontSize: "12px", marginTop: "4px" } }, "Tools: ", p.tools.join(", ")) : null,
        cfg.length || secrets.length ? h("details", { style: { marginTop: "8px" } }, h("summary", { style: { cursor: "pointer", color: "var(--accent)", fontSize: "12px" } }, "Configure"),
          h("div", { class: "form-grid", style: { marginTop: "8px" } }, cfg, secrets),
          cfg.length ? h("div", { class: "btn-row", style: { marginTop: "8px" } }, btn("Save configuration", async () => {
            const body = {};
            for (const [k, { input, spec }] of Object.entries(cfgInputs)) {
              if (spec.type === "boolean") body[k] = input.checked;
              else if (input.value !== "") body[k] = spec.type === "number" ? Number(input.value) : input.value;
            }
            try { await post(`/api/plugins/${p.name}/config`, body); toast("Saved", p.title, "success"); load(); } catch (e) { toast("Failed", e.message, "error"); }
          }, { cls: "sm primary" })) : null) : null));
  }
  load();
}
