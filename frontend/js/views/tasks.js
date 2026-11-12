// Tasks & activity history.
import { get, post, on } from "../api.js";
import { h, clear, empty, loading, time, tag } from "../util.js";
import { taskCard } from "../ui/panels.js";
import { toast } from "../ui/overlays.js";
import { section, viewHead, btn } from "./common.js";

export function render(container) {
  const goal = h("textarea", { placeholder: "Describe a complex goal, e.g. “Inspect my existing projects, identify broken applications, check all the bots and give me a report.”", style: { fontFamily: "var(--font-body)", minHeight: "70px" } });
  const list = h("div", {}, loading());
  const activity = h("div", { class: "table-wrap", style: { maxHeight: "420px" } }, loading());
  const commands = h("div", { class: "table-wrap", style: { maxHeight: "300px" } });

  container.append(viewHead("Tasks & activity", "Autonomous multi-step tasks, agent activity and command history"),
    h("div", { class: "grid cols-2" },
      section("New autonomous task", h("div", {}, goal, h("div", { class: "btn-row", style: { marginTop: "8px" } },
        btn("Plan & execute", async () => {
          if (goal.value.trim().length < 3) return;
          try { await post("/api/tasks", { goal: goal.value.trim() }); goal.value = ""; toast("Task created", "The planning agent is decomposing it now.", "success"); load(); }
          catch (e) { toast("Could not create task", e.message, "error"); }
        }, { cls: "primary" }), h("span", { class: "faint", style: { fontSize: "12px" } }, "Requires the OpenAI API for planning.")))),
      section("Command history", commands)),
    h("div", { class: "grid cols-2", style: { marginTop: "14px" } }, section("Tasks", list), section("Agent activity", activity)));

  async function load() {
    try {
      const rows = await get("/api/tasks?limit=40");
      clear(list, rows.length ? rows.map((t) => taskCard(t)) : empty("No tasks yet."));
    } catch (e) { clear(list, empty(e.message)); }
  }
  async function loadActivity() {
    try {
      const rows = await get("/api/agents/activity?limit=150");
      clear(activity, h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Time", "Agent", "State", "Activity"].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows.map((r) => h("tr", {}, h("td", { class: "dim", style: { whiteSpace: "nowrap" } }, time(r.created_at)), h("td", {}, r.agent), h("td", {}, tag(r.kind)), h("td", {}, r.summary))))));
      const t = await get("/api/terminal/running");
      clear(commands, t.history.length ? h("table", { class: "data" }, h("thead", {}, h("tr", {}, ["Time", "Command", "Exit", "Agent"].map((x) => h("th", {}, x)))),
        h("tbody", {}, t.history.slice().reverse().map((c) => h("tr", {}, h("td", { class: "dim", style: { whiteSpace: "nowrap" } }, time(c.ts)), h("td", { class: "mono", style: { fontSize: "11.5px" } }, c.command),
          h("td", {}, tag(c.timed_out ? "timeout" : String(c.exit_code), c.exit_code === 0 ? "ok" : "err")), h("td", {}, c.agent || "—"))))) : empty("No commands run yet."));
    } catch (e) { clear(activity, empty(e.message)); }
  }
  load(); loadActivity();
  const offs = [on("store.tasks", load)];
  const iv = setInterval(loadActivity, 5000);
  return () => { offs.forEach((o) => o()); clearInterval(iv); };
}
