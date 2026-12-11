// Voice – the speech engine page: status, voice selection with preview, speed, volume, microphone and a live test.
// Uses the same endpoints as Settings → Voice; text-to-speech is Kokoro (JARVIS's only engine), recognition is
// Fish Audio with an OpenAI fallback, or local Whisper.
import { get, post, put } from "./api.js";
import { card, h, pill, toast } from "./ui.js";
import { lifecycle } from "./lifecycle.js";
import { voice } from "./voice.js";
import { micControl } from "./mic.js";

const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));

export async function voicePage(root) {
  const box = h("div", { class: "col" });
  async function draw() {
    const [st, eng, cfg] = await Promise.all([get("/api/voice/status"), get("/api/voice/engines").catch(() => null), get("/api/settings")]);
    const p = cfg.preferences, k = eng?.kokoro;
    const speed = h("input", { type: "range", min: "0.6", max: "1.6", step: "0.05", value: p.voice_speed ?? 1 });
    const speedL = h("b", {}, `${Number(p.voice_speed ?? 1).toFixed(2)}×`);
    speed.oninput = () => (speedL.textContent = `${Number(speed.value).toFixed(2)}×`);
    speed.onchange = () => put("/api/settings", { preferences: { voice_speed: +speed.value } }).then(() => toast({ title: "Speed saved" })).catch((e) => toast({ title: "Not saved", body: e.message, level: "error" }));
    const vol = h("input", { type: "range", min: "0", max: "1", step: "0.05", value: p.voice_volume ?? 1 });
    const volL = h("b", {}, `${Math.round((p.voice_volume ?? 1) * 100)}%`);
    vol.oninput = () => { volL.textContent = `${Math.round(vol.value * 100)}%`; voice.setVolume(+vol.value); };
    const buf = h("input", { type: "range", min: "0", max: "5", step: "0.5", value: p.voice_buffer_s ?? 0 });
    const bufL = h("b", {}, `${p.voice_buffer_s ?? 0}s`);
    buf.oninput = () => (bufL.textContent = `${buf.value}s`);
    buf.onchange = () => put("/api/settings", { preferences: { voice_buffer_s: +buf.value } }).then(() => { voice.loadPrefs(); toast({ title: "Buffer saved" }); });
    const voices = (k?.voices || []).filter((v) => v.supported);
    const sel = h("select", { class: "input" }, voices.map((v) => h("option", { value: v.id, selected: v.id === k.voice }, `${v.name} · ${v.language} · ${v.gender}${v.id === k.voice ? " (active)" : ""}`)));
    const text = h("input", { class: "input", value: "Good evening. All systems are online and ready." });
    set(box,
      card("Engine", h("div", { class: "col" }, h("div", { class: "row wrap" }, pill(st.tts ? `Kokoro speaking as ${st.voice}` : "Kokoro not operational", st.tts ? "ok" : "err"),
        pill(st.fish_asr ? "Fish Audio recognition" : "Fish Audio not configured", st.fish_asr ? "ok" : "warn"), st.stt_fallback_openai ? pill("OpenAI transcription fallback", "info") : null, pill(`STT: ${st.stt_provider}`)),
        eng?.last_engine?.error ? h("div", { class: "banner warn" }, `Last speech error: ${eng.last_engine.error}`) : null,
        !k?.operational ? h("div", { class: "banner err" }, `Kokoro is ${k?.status || "unavailable"}: ${k?.detail || ""} `, h("a", { href: "#/modules" }, "Open Modules")) : null)),
      card("Microphone", micControl()),
      card("Voice", k ? h("div", { class: "col" }, h("label", { class: "field" }, "Voice", sel),
        h("div", { class: "row wrap" }, btn("▶ Preview", async (e) => { e.target.disabled = true; try { const r = await post("/api/voice/preview", { voice: sel.value }); voice.play(r.url); } catch (x) { toast({ title: "Preview", body: x.message, level: "error" }); } finally { e.target.disabled = false; } }, "sm"),
          btn("Use this voice", async () => { try { await put("/api/voice/kokoro", { voice: sel.value }); toast({ title: "Voice saved", body: sel.value }); draw(); } catch (x) { toast({ title: "Voice", body: x.message, level: "error" }); } }, "primary sm"))) : h("div", { class: "muted" }, "Voice list unavailable.")),
      card("Pacing & volume", h("div", { class: "col" }, h("label", { class: "field" }, "Speaking speed ", speedL, speed), h("label", { class: "field" }, "Volume ", volL, vol),
        h("label", { class: "field" }, "Start-up buffer ", bufL, buf), h("div", { class: "muted" }, "Replies are spoken sentence by sentence while they are still being written. Raise the buffer if you hear pauses between sentences on a busy computer."))),
      card("Test", h("div", { class: "col" }, text, h("div", { class: "row wrap" }, btn("Speak", () => voice.say(text.value), "primary sm"), btn("■ Stop speaking", () => voice.interrupt(), "sm danger")))));
  }
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Voice"), h("div", { class: "sub" }, "Streaming, interruptible speech – Kokoro runs on this computer"))), box);
  await draw();
  return lifecycle(() => {}, { onShow: () => draw().catch(() => {}) });
}
