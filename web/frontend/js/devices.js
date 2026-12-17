// Devices – universal command execution. Pair a device by running companion/jarvis_companion.py on it; the
// request shows up in the normal Approvals feed (desktop/Face ID only, like any dangerous action). Once a
// device is active, running a job on it goes straight through – no per-command approval – but every run is
// logged here and the hard forbidden-pattern floor still blocks destructive commands regardless.
import { get, post } from "./api.js";
import { ago, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const statusPill = (s) => pill(s, s === "active" ? "ok" : s === "pending" ? "warn" : "err");

export async function devices(root) {
  const box = h("div", { class: "col" });
  set(root, box);

  async function render() {
    let list;
    try { list = await get("/api/devices"); }
    catch (e) { set(box, card("Devices", h("div", { class: "muted" }, `Unavailable: ${e.message}`))); return; }

    const rows = list.length ? list.map(deviceRow) : [empty("No devices paired yet. Run companion/jarvis_companion.py on a device you own to request pairing.")];
    const howTo = h("div", { class: "muted", style: "font-size:12px" },
      "On this laptop (or any device you own): python3 companion/jarvis_companion.py --server <this JARVIS URL> --name \"my-device\". "
      + "Pairing then waits for your approval in the Approvals feed – nothing runs before that.");
    set(box, card("Paired devices", h("div", { class: "col" }, howTo, ...rows)));

    function deviceRow(d) {
      const runnable = d.status === "active";
      return h("div", { class: "row", style: "justify-content:space-between;align-items:center" },
        h("div", { style: "min-width:0" },
          h("div", {}, statusPill(d.status), " ", h("b", {}, d.name),
            h("span", { class: "muted", style: "font-size:12px" }, ` · ${d.os || "unknown OS"} ${d.arch || ""}`.trimEnd())),
          h("div", { class: "muted", style: "font-size:12px" },
            `paired ${d.paired_at ? ago(d.paired_at) : "—"} · last seen ${d.last_seen ? ago(d.last_seen) : "never"}`)),
        h("div", { class: "row" },
          runnable ? btn("Run…", () => runDialog(d), "sm primary") : null,
          d.status !== "revoked" ? btn("Revoke", () => revokeDevice(d), "sm") : null));
    }
  }

  async function runDialog(d) {
    const kind = h("select", { class: "input" }, h("option", { value: "shell" }, "Shell command"), h("option", { value: "python" }, "Python script"));
    const script = h("textarea", { class: "input", rows: 4, placeholder: "e.g. echo hi   —   or, as Python: print('hi')" });
    const timeout = h("input", { class: "input", type: "number", value: "60" });
    const ok = await modal(`Run on ${d.name}`, h("div", { class: "col" },
      h("label", { class: "field" }, "Kind", kind), h("label", { class: "field" }, "Command / script", script),
      h("label", { class: "field" }, "Timeout (seconds)", timeout),
      h("div", { class: "muted", style: "font-size:12px" }, "This device is already paired, so this runs immediately – it still shows up in the Activity feed, and destructive patterns are still refused.")),
      [{ label: "Run" }]);
    if (!ok || !script.value.trim()) return;
    try {
      const r = await post("/api/tools/execute", { tool: "device_run", args: { device_id: d.device_id, kind: kind.value, script: script.value, timeout: Number(timeout.value) || 60 } });
      if (r.pending_approval) { toast({ title: "Needs approval", body: r.message, level: "warning" }); return; }
      const res = r.result || {};
      modal(`Result · ${d.name}`, h("div", { class: "col" },
        h("div", {}, pill(res.ok === false ? "failed" : "done", res.ok === false ? "err" : "ok"), ` exit ${res.exit_code ?? "?"}`),
        res.stdout ? h("pre", { style: "max-height:40vh;overflow:auto;white-space:pre-wrap" }, res.stdout) : null,
        res.stderr ? h("div", { style: "color:var(--warn)" }, h("b", {}, "stderr"), h("pre", { style: "max-height:20vh;overflow:auto;white-space:pre-wrap" }, res.stderr)) : null,
        res.error ? h("div", { style: "color:var(--err)" }, res.error) : null));
    } catch (e) { toast({ title: "Run failed", body: e.message, level: "error" }); }
  }

  async function revokeDevice(d) {
    try { await post(`/api/devices/${d.device_id}/revoke`); toast({ title: "Device revoked", body: d.name }); render(); }
    catch (e) { toast({ title: "Revoke failed", body: e.message, level: "error" }); }
  }

  await render();
}
