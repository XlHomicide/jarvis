// City settings – cached per device (localStorage) for an instant synchronous read, and backed up to the
// JARVIS core (/api/city/settings) so the same preferences follow the owner to another browser or device.
// Every effect can be switched on or off individually.
import { get, put } from "./api.js";
import { DEFAULTS } from "./citysim.js";
import { THEMES, themeIds, getTheme } from "./citythemes.js";
import { h, modal } from "./ui.js";

const KEY = "jarvis_city_settings";
export function loadSettings() { try { const s = JSON.parse(localStorage.getItem(KEY) || "{}"); return { ...DEFAULTS, ...s, fx: { ...DEFAULTS.fx, ...(s.fx || {}) }, sound: { ...DEFAULTS.sound, ...(s.sound || {}), on: false } }; } catch { return { ...DEFAULTS }; } }   // sound is never on at start-up
export function saveSettings(cfg) {
  localStorage.setItem(KEY, JSON.stringify({ ...cfg, sound: { ...cfg.sound, on: false } }));
  put("/api/city/settings", { settings: cfg }).catch(() => {});       // best-effort cross-device backup
}

/** Pull the backend's copy (if any) into the local cache *before* loadSettings() is called, so a device that
 * has never had this saved locally (a new browser, a reinstalled PWA) still starts with the owner's settings. */
export async function syncSettingsFromBackend() {
  try {
    const { settings } = await get("/api/city/settings");
    if (settings && typeof settings === "object") localStorage.setItem(KEY, JSON.stringify(settings));
  } catch { /* offline or not logged in yet – keep whatever is cached locally */ }
}

/** Settings panel. `cfg` is mutated in place; `onChange(key)` tells the city what to apply. */
export function settingsPanel(cfg, onChange, { generate, aiStatus } = {}) {
  const row = (label, ctl, hint) => h("label", { class: "cs-row" }, h("span", {}, label, hint ? h("small", { class: "muted" }, ` ${hint}`) : null), ctl);
  const range = (get, set, min, max, step, fmt, key) => { const out = h("b", { class: "mono" }, fmt(get())); const i = h("input", { type: "range", min, max, step, value: get() }); i.oninput = () => { set(+i.value); out.textContent = fmt(+i.value); saveSettings(cfg); onChange(key); }; return h("span", { class: "cs-ctl" }, i, out); };
  const check = (get, set, key) => { const i = h("input", { type: "checkbox", checked: !!get() }); i.onchange = () => { set(i.checked); saveSettings(cfg); onChange(key); }; return i; };
  const sel = (get, set, opts, key) => { const s = h("select", { class: "input" }, opts.map(([v, l]) => h("option", { value: v, selected: v === get() }, l))); s.onchange = () => { set(s.value); saveSettings(cfg); onChange(key); }; return s; };
  // Ultra adds real shadows, a static glass-reflection map and baked ambient occlusion – genuinely heavier than
  // High on a laptop with no dedicated GPU, so it needs an explicit, plainly-worded opt-in, never a default.
  const qualitySel = (() => {
    const opts = [["auto", "Auto (adapts to this laptop)"], ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["ultra", "Ultra (experimental)"]];
    const s = h("select", { class: "input", id: "cs-quality" }, opts.map(([v, l]) => h("option", { value: v, selected: v === cfg.quality }, l)));
    s.onchange = async () => {
      if (s.value === "ultra") {
        const ok = await modal("Turn on Ultra graphics?", h("div", { class: "col" },
          h("p", {}, "Ultra adds real shadows, reflective glass and ambient occlusion. This laptop has no dedicated graphics card and no swap space, and has frozen before under heavy load."),
          h("p", { class: "muted" }, "It will switch back to High automatically if it turns out too slow here.")), [{ label: "Turn on Ultra" }]);
        if (!ok) { s.value = cfg.quality; return; }
      }
      cfg.quality = s.value; saveSettings(cfg); onChange("quality");
    };
    return s;
  })();
  const fxs = [["skyline", "Megacity skyline & highways"], ["atmosphere", "Haze, clouds, particles & beams"], ["aircraft", "Distant aircraft"], ["rain", "Rain (always; the rainy preset has it on)"], ["pedestrians", "People (NPCs)"], ["vehicles", "Vehicles"], ["lights", "Traffic lights"], ["screens", "Animated building screens"], ["ads", "Holographic advertisements"], ["feed", "City event notifications"]];
  const snds = [["footsteps", "Footsteps"], ["voices", "Distant conversations"], ["office", "Office ambience"], ["vehicles", "Vehicle sounds"], ["ambience", "City atmosphere"]];
  const aiBtn = h("button", { class: "btn sm", onclick: async (e) => { e.target.disabled = true; try { e.target.textContent = await generate?.(); } catch (er) { e.target.textContent = `Failed: ${er.message.slice(0, 60)}`; } setTimeout(() => { e.target.disabled = false; e.target.textContent = "Generate more dialogue with AI"; }, 6000); } }, "Generate more dialogue with AI");
  return h("div", { class: "jc-settings" }, h("h4", {}, "City settings"),
    row("NPC population", range(() => cfg.population, (v) => (cfg.population = v), 0, 150, 5, (v) => String(v), "population")),
    row("Walking speed", range(() => cfg.speed, (v) => (cfg.speed = v), 0.5, 2, 0.1, (v) => `${v.toFixed(1)}×`, "speed")),
    row("Conversation frequency", range(() => cfg.conversation, (v) => (cfg.conversation = v), 0, 2, 0.1, (v) => (v === 0 ? "off" : `${v.toFixed(1)}×`), "conversation")),
    row("Speech bubbles", check(() => cfg.bubbles, (v) => (cfg.bubbles = v), "bubbles")), row("Thought bubbles", check(() => cfg.thoughts, (v) => (cfg.thoughts = v), "thoughts")),
    row("Max bubbles at once", range(() => cfg.maxBubbles, (v) => (cfg.maxBubbles = v), 1, 12, 1, (v) => String(v), "maxBubbles")),
    row("Vehicle traffic", range(() => cfg.traffic, (v) => (cfg.traffic = v), 0, 100, 5, (v) => `${v}%`, "traffic")),
    row("Animation quality", qualitySel),
    row("City theme", sel(() => cfg.theme, (v) => { cfg.theme = v; cfg.env = getTheme(v).env; }, themeIds().map((id) => [id, THEMES[id].name]), "theme"), "changes roads, buildings and lighting together – switches live"),
    row("Environment", sel(() => cfg.env, (v) => (cfg.env = v), [["night", "Futuristic night"], ["neon", "Neon midnight"], ["blue", "Atmospheric blue"], ["rain", "Rainy cyberpunk"], ["evening", "Clear futuristic evening"]], "env"), "fine-tune the backdrop independently of the theme"),
    row("Day / night cycle", check(() => cfg.dayNight, (v) => (cfg.dayNight = v), "dayNight")),
    row("Day length", range(() => cfg.dayLength, (v) => (cfg.dayLength = v), 2, 30, 1, (v) => `${v} min`, "dayLength"), "real minutes per city day"),
    row("Time of day", range(() => Math.round(cfg.hour), (v) => (cfg.hour = v), 0, 23, 1, (v) => `${String(v).padStart(2, "0")}:00`, "hour"), "used when the cycle is off"),
    h("div", { class: "cs-group" }, h("b", {}, "Effects"), ...fxs.map(([k, l]) => row(l, check(() => cfg.fx[k], (v) => (cfg.fx[k] = v), `fx.${k}`)))),
    h("div", { class: "cs-group" }, h("b", {}, "Sound (off until you enable it)"), row("Enable city sound", check(() => cfg.sound.on, (v) => (cfg.sound.on = v), "sound.on")), ...snds.map(([k, l]) => row(l, check(() => cfg.sound[k], (v) => (cfg.sound[k] = v), `sound.${k}`)))),
    h("div", { class: "cs-group" }, h("b", {}, "Dialogue"), h("small", { class: "muted" }, "NPCs speak from a large local library and never need the internet. Optionally JARVIS can write extra lines in the background using your AI provider; they are cached, are plain text only and can never run commands."), aiBtn, h("small", { class: "muted", id: "cs-ai" }, aiStatus?.() || "")),
    h("button", { class: "btn sm", onclick: () => { Object.assign(cfg, JSON.parse(JSON.stringify(DEFAULTS))); saveSettings(cfg); qualitySel.value = cfg.quality; onChange("reset"); } }, "Reset to defaults"));
}
