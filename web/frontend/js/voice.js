// Voice engine: microphone capture with voice-activity detection, wake word,
// continuous conversation and interruptible speech playback.
//
// Speech → text runs on the JARVIS core (Fish Audio ASR, OpenAI fallback).
// Text → speech is Fish Audio. Wake-word mode listens for speech segments and only
// acts when the transcript starts with the wake word ("jarvis").
import { api, bus, authToken } from "./api.js";

const SILENCE_MS = 1100, MIN_SPEECH_MS = 350, MAX_UTTERANCE_MS = 20000;

class Voice {
  constructor() {
    this.state = "idle";            // idle | listening | wake | thinking | speaking
    this.audio = new Audio();
    this.audio.onended = () => this._afterSpeak();
    this.queue = [];
    this.stream = null; this.ctx = null; this.analyser = null;
    this.mode = null;               // "push" | "wake"
    this.deviceId = localStorage.getItem("jarvis_mic") || "";
    this.outputId = localStorage.getItem("jarvis_speaker") || "";
    this.threshold = parseFloat(localStorage.getItem("jarvis_vad") || "0.035");
    this.wakeWord = "jarvis";
    this.continuous = true;
    this.onTranscript = null;       // set by chat view: async (text) => reply
  }

  set(state) { this.state = state; bus.emit("voice.state", state); }

  async devices() {
    try { await navigator.mediaDevices.getUserMedia({ audio: true }).then((s) => s.getTracks().forEach((t) => t.stop())); } catch {}
    const all = await navigator.mediaDevices.enumerateDevices();
    return { inputs: all.filter((d) => d.kind === "audioinput"), outputs: all.filter((d) => d.kind === "audiooutput") };
  }
  setMic(id) { this.deviceId = id; localStorage.setItem("jarvis_mic", id); if (this.stream) this.restart(); }
  async setSpeaker(id) { this.outputId = id; localStorage.setItem("jarvis_speaker", id);
    if (this.audio.setSinkId) try { await this.audio.setSinkId(id); } catch {} }
  setThreshold(v) { this.threshold = v; localStorage.setItem("jarvis_vad", String(v)); }

  async _open() {
    if (this.stream) return;
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Microphone not available (needs HTTPS or the desktop app)");
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { deviceId: this.deviceId ? { exact: this.deviceId } : undefined, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.analyser = this.ctx.createAnalyser(); this.analyser.fftSize = 1024;
    src.connect(this.analyser);
    if (this.outputId && this.audio.setSinkId) try { await this.audio.setSinkId(this.outputId); } catch {}
  }

  close() {
    this.mode = null; this._stopRecorder();
    this.stream?.getTracks().forEach((t) => t.stop()); this.stream = null;
    this.ctx?.close(); this.ctx = null;
    cancelAnimationFrame(this._raf);
    this.set("idle");
  }
  async restart() { const m = this.mode; this.close(); if (m) await this.start(m); }

  level() {
    if (!this.analyser) return 0;
    const buf = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(buf);
    let sum = 0; for (const v of buf) sum += v * v;
    return Math.sqrt(sum / buf.length);
  }

  // mode "push": record one utterance now; mode "wake": always listen for the wake word
  async start(mode = "push") {
    await this._open();
    if (this.ctx.state === "suspended") await this.ctx.resume();
    this.mode = mode;
    this.set(mode === "wake" ? "wake" : "listening");
    this._loop();
  }

  _loop() {
    let speaking = false, speechStart = 0, lastVoice = 0;
    const tick = () => {
      if (!this.mode) return;
      const lvl = this.level(); bus.emit("voice.level", lvl);
      const now = performance.now();
      const loud = lvl > this.threshold;
      if (loud && this.state === "speaking") this.interrupt();       // barge-in
      if (["listening", "wake"].includes(this.state)) {
        if (loud) {
          lastVoice = now;
          if (!speaking) { speaking = true; speechStart = now; this._startRecorder(); }
        }
        if (speaking && (now - lastVoice > SILENCE_MS || now - speechStart > MAX_UTTERANCE_MS)) {
          speaking = false;
          const dur = lastVoice - speechStart;
          this._finish(dur >= MIN_SPEECH_MS);
        }
      }
      this._raf = requestAnimationFrame(tick);
    };
    tick();
  }

  _startRecorder() {
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => window.MediaRecorder?.isTypeSupported?.(m)) || "";
    this.chunks = [];
    this.rec = new MediaRecorder(this.stream, mime ? { mimeType: mime } : undefined);
    this.rec.ondataavailable = (e) => e.data.size && this.chunks.push(e.data);
    this.rec.start(250);
  }
  _stopRecorder() { try { this.rec?.state !== "inactive" && this.rec?.stop(); } catch {} }

  _finish(keep) {
    const rec = this.rec; if (!rec) return;
    rec.onstop = async () => {
      if (!keep) return;
      const type = rec.mimeType || "audio/webm";
      const blob = new Blob(this.chunks, { type });
      await this._handleAudio(blob, type.includes("mp4") ? "speech.m4a" : type.includes("ogg") ? "speech.ogg" : "speech.webm");
    };
    this._stopRecorder();
  }

  async _handleAudio(blob, name) {
    const wakeMode = this.mode === "wake";
    const prev = this.state;
    this.set("thinking");
    try {
      const fd = new FormData(); fd.append("audio", blob, name); fd.append("language", "en");
      const res = await api("/api/voice/transcribe", { method: "POST", form: fd });
      let text = (res.text || "").trim();
      bus.emit("voice.transcript", { text, provider: res.provider });
      if (wakeMode) {
        const re = new RegExp(`^\\W*(hey\\s+|ok\\s+|okay\\s+)?${this.wakeWord}\\b[\\s,.!?]*`, "i");
        if (!re.test(text) && !this._conversing) { this.set("wake"); return; }
        text = text.replace(re, "").trim();
        if (!text) { await this.say("Yes?"); this._conversing = true; return; }
      }
      if (!text) { this.set(prev === "wake" ? "wake" : "listening"); return; }
      if (this.onTranscript) await this.onTranscript(text);
      this._conversing = wakeMode && this.continuous;
      if (this.mode === "push" && !this.continuous) this.close();
    } catch (e) {
      bus.emit("toast", { title: "Voice error", body: e.message, level: "error" });
      if (this.mode) this.set(this.mode === "wake" ? "wake" : "listening");
    }
  }

  // ---------------------------------------------------------------- speech output
  async say(text) {
    if (!text) return;
    try {
      const { url } = await api("/api/voice/speak", { method: "POST", body: { text } });
      this.play(url);
    } catch (e) { bus.emit("toast", { title: "Speech unavailable", body: e.message, level: "warning" }); this._afterSpeak(); }
  }
  play(url) {
    const sep = url.includes("?") ? "&" : "?";
    this.audio.src = `${url}${sep}token=${encodeURIComponent(authToken())}`;
    this.set("speaking");
    this.audio.play().catch(() => this._afterSpeak());
  }
  interrupt() {
    if (!this.audio.paused) { this.audio.pause(); this.audio.currentTime = 0; }
    api("/api/voice/stop", { method: "POST", body: {} }).catch(() => {});
    this._afterSpeak();
  }
  _afterSpeak() {
    if (!this.mode) { this.set("idle"); return; }
    if (this.mode === "push" && !this.continuous) { this.close(); return; }
    this.set(this.mode === "wake" ? (this._conversing ? "listening" : "wake") : "listening");
    if (this.mode === "wake" && this._conversing) {          // follow-up window
      clearTimeout(this._convTimer);
      this._convTimer = setTimeout(() => { this._conversing = false; if (this.mode === "wake") this.set("wake"); }, 8000);
    }
  }
}

export const voice = new Voice();
bus.on("voice.play", (d) => { if (document.visibilityState === "visible" && localStorage.getItem("jarvis_autoplay") !== "0") voice.play(d.url); });
bus.on("voice.stop", () => { if (!voice.audio.paused) voice.audio.pause(); });
