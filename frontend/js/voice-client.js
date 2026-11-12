// Push-to-talk. On the laptop with the voice service running, the button drives the backend
// microphone pipeline (wake-word engine, local STT). Otherwise (remote/iPhone, or voice service
// off) it records in the browser and uploads the audio for transcription.
import { api, post } from "./api.js";
import { store } from "./store.js";
import { toast } from "./ui/overlays.js";

function backendVoiceActive() {
  return store.isOwner() && store.voice?.enabled && !["off", "error"].includes(store.voice?.state);
}

export function pushToTalk(button, { onText, onState }) {
  let pressedAt = 0;
  let recorder = null;
  let chunks = [];
  let stream = null;
  let mode = null; // backend | browser
  let toggled = false;

  async function startBrowser() {
    if (!navigator.mediaDevices?.getUserMedia) { toast("Microphone unavailable", "This browser can't record audio here (needs HTTPS or localhost).", "warning"); return false; }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (e) { toast("Microphone blocked", e.message || "Permission denied", "error"); return false; }
    const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((t) => window.MediaRecorder?.isTypeSupported?.(t)) || "";
    recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    chunks = [];
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    recorder.start();
    onState?.("listening");
    return true;
  }

  async function stopBrowser() {
    if (!recorder) return;
    const done = new Promise((r) => { recorder.onstop = r; });
    recorder.stop();
    await done;
    stream?.getTracks().forEach((t) => t.stop());
    onState?.("idle");
    const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
    recorder = null;
    if (blob.size < 2000) return;
    const ext = blob.type.includes("mp4") ? "m4a" : blob.type.includes("ogg") ? "ogg" : "webm";
    const fd = new FormData();
    fd.append("file", blob, `speech.${ext}`);
    try {
      onState?.("processing");
      const r = await api("POST", "/api/voice/transcribe", fd);
      onState?.("idle");
      if (r.text?.trim()) onText(r.text.trim()); else toast("Didn't catch that", "No speech was recognised.", "info");
    } catch (e) { onState?.("idle"); toast("Transcription failed", e.message, "error"); }
  }

  async function down(e) {
    e.preventDefault();
    pressedAt = Date.now();
    if (toggled) return;
    mode = backendVoiceActive() ? "backend" : "browser";
    if (mode === "backend") {
      const r = await post("/api/voice/ptt/start").catch((err) => ({ ok: false, error: err.message }));
      if (!r.ok) { toast("Voice", r.error || "Could not start listening", "warning"); mode = null; return; }
      onState?.("listening");
    } else if (!(await startBrowser())) mode = null;
  }

  async function up(e) {
    e?.preventDefault?.();
    if (!mode) return;
    const short = Date.now() - pressedAt < 300;
    if (short && !toggled) { toggled = true; return; } // click = toggle: keep listening until next click
    toggled = false;
    if (mode === "backend") { await post("/api/voice/ptt/stop").catch(() => {}); onState?.("idle"); }
    else await stopBrowser();
    mode = null;
  }

  button.addEventListener("pointerdown", down);
  button.addEventListener("pointerup", up);
  button.addEventListener("pointerleave", (e) => { if (mode && !toggled && e.buttons) up(e); });
  button.addEventListener("click", (e) => { if (toggled && Date.now() - pressedAt > 300) up(e); });
}

export async function playTTS(text) {
  const res = await api("POST", "/api/voice/tts", { text }, { raw: true });
  const url = URL.createObjectURL(await res.blob());
  const audio = new Audio(url);
  audio.onended = () => URL.revokeObjectURL(url);
  await audio.play();
}
