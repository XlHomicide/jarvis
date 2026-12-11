// Voice engine: microphone capture with voice-activity detection, wake word,
// continuous conversation and interruptible speech playback.
//
// Speech → text runs on the JARVIS core (Fish Audio ASR, OpenAI fallback).
// Text → speech is Kokoro only. Replies are spoken *while they stream*: the core sends one
// "voice.segment" per sentence; this player fetches each as soon as it is ready and plays them
// in order, back to back. Stop / barge-in / a new message drop everything not yet spoken.
// Wake-word mode listens for speech segments and only acts when the transcript starts with the wake word.
import { api, bus, authToken, put } from "./api.js";
import { mic } from "./mic.js";

const SILENCE_MS = 1100, MIN_SPEECH_MS = 350, MAX_UTTERANCE_MS = 20000;

class Voice {
  constructor() {
    this.state = "idle";            // idle | listening | wake | thinking | speaking
    this.audio = new Audio();
    this.audio.onended = () => this._next();
    this.audio.onerror = () => this._next();
    this.sp = null;                 // streamed speech: {id, segs: Map(seq→{url|blob}), next, final, count, t0, marks}
    this.stream = null; this.ctx = null; this.analyser = null;
    this.mode = null;               // "push" | "wake"
    this.deviceId = localStorage.getItem("jarvis_mic") || "";
    this.outputId = localStorage.getItem("jarvis_speaker") || "";
    this.threshold = parseFloat(localStorage.getItem("jarvis_vad") || "0.035");
    this.wakeWord = "jarvis";
    this.continuous = true;
    this.onTranscript = null;       // set by chat view: async (text) => reply
    // Playback buffer (Settings → Voice → "Speech buffer"): seconds of audio to have ready before speaking starts,
    // and again after a sentence arrived late. 0 = start with the first sentence (lowest latency).
    this.bufferS = 0;
    this.volume = 1;
    this.loadPrefs();
  }
  loadPrefs() {
    api("/api/settings").then((s) => {
      this.bufferS = Math.max(0, Math.min(10, Number(s.preferences?.voice_buffer_s) || 0));
      this.setVolume(s.preferences?.voice_volume, false);
    }).catch(() => {});
  }
  // Volume applies to every spoken segment (they all share this.audio). persist=false is used when loading the
  // saved preference at startup, so it is not written straight back to itself.
  setVolume(v, persist = true) {
    this.volume = Math.max(0, Math.min(1, Number(v)));
    if (Number.isNaN(this.volume)) this.volume = 1;
    this.audio.volume = this.volume;
    if (persist) put("/api/settings", { preferences: { voice_volume: this.volume } }).catch(() => {});
  }

  set(state) { this.state = state; bus.emit("voice.state", state); }
  // a spoken reply is in progress: audio still being generated or played
  busy() { return !!this.sp || this.state === "speaking"; }

  // Lists microphones/speakers WITHOUT prompting (labels are blank until the user has allowed access once).
  async devices() { const d = await mic.refreshDevices(); return { inputs: d.inputs, outputs: d.outputs }; }
  setMic(id) { this.deviceId = id; localStorage.setItem("jarvis_mic", id); if (this.stream) this.restart(); }
  async setSpeaker(id) { this.outputId = id; localStorage.setItem("jarvis_speaker", id);
    if (this.audio.setSinkId) try { await this.audio.setSinkId(id); } catch {} }
  setThreshold(v) { this.threshold = v; localStorage.setItem("jarvis_vad", String(v)); }

  async _open() {
    if (this.stream && this.stream.active) return;
    this.stream = await mic.acquire(this.deviceId);        // shared single request; throws with .status/.userMessage
    this.ctx = mic.ctx; this.analyser = mic.analyser;
    this._buf = new Float32Array(this.analyser.fftSize);   // reused every tick (no per-frame allocation)
    if (this.outputId && this.audio.setSinkId) this.audio.setSinkId(this.outputId).catch(() => {});
  }

  close() {
    this.mode = null; this._stopRecorder();
    clearInterval(this._timer); this._timer = null;
    this.stream = null; this.ctx = null; this.analyser = null;
    mic.release();                                         // stops the tracks and closes the audio graph
    this.set("idle");
  }
  async restart() { const m = this.mode; this.close(); if (m) await this.start(m); }

  level() {
    if (!this.analyser) return 0;
    this.analyser.getFloatTimeDomainData(this._buf);
    let sum = 0; for (let i = 0; i < this._buf.length; i++) sum += this._buf[i] * this._buf[i];
    return Math.sqrt(sum / this._buf.length);
  }

  // mode "push": record one utterance now; mode "wake": always listen for the wake word
  async start(mode = "push") {
    await this._open();
    this.mode = mode;
    this.set(mode === "wake" ? "wake" : "listening");
    this._loop();
  }

  // Voice-activity detection runs on a 50 ms timer (20 Hz), not every animation frame: the analysis is a few hundred
  // multiplications and never competes with rendering or scrolling.
  _loop() {
    let speaking = false, speechStart = 0, lastVoice = 0;
    clearInterval(this._timer);
    this._timer = setInterval(() => {
      if (!this.mode) { clearInterval(this._timer); this._timer = null; return; }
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
    }, 50);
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
  // Start a streamed reply: returns the id to send with /api/chat {speak: true, speech_id}.
  beginSpeech() {
    this._dropSpeech();
    const id = "s" + Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
    this.sp = { id, segs: new Map(), next: 0, final: false, count: null, t0: performance.now(), marks: [], playing: false };
    this._unlock();
    return id;
  }
  // The core reported it cannot speak (Kokoro down): show why, never another voice.
  speechFailed(id, error) {
    if (this.sp?.id !== id) return;
    this._dropSpeech();
    bus.emit("toast", { title: "Kokoro could not speak", body: error || "unknown error", level: "error" });
    if (this.state === "speaking") this._afterSpeak();
  }
  _segment(d) {
    const sp = this.sp;
    if (!sp || d.stream_id !== sp.id) return;
    if (d.cancelled) { this._dropSpeech(); if (this.state === "speaking") this._afterSpeak(); return; }
    if (d.error) { this.speechFailed(sp.id, d.error); return; }
    if (d.final) { sp.final = true; sp.count = d.count; sp.server = d.metrics; if (!sp.playing) this._next(); return; }
    const seg = { seq: d.seq, text: d.text, arrived: performance.now() };
    sp.segs.set(d.seq, seg);
    // fetch at once so playback of the next sentence starts without a network gap
    seg.ready = fetch(`${d.url}?token=${encodeURIComponent(authToken())}`)
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(`segment ${r.status}`))))
      .then((b) => { seg.blobUrl = URL.createObjectURL(b); })
      .catch(() => { seg.failed = true; });
    if (!sp.playing) this._next();
  }
  async _next() {
    const sp = this.sp;
    if (!sp) { if (this.state === "speaking") this._afterSpeak(); return; }
    const seg = sp.segs.get(sp.next);
    if (!seg) {                                                    // next sentence not generated yet
      sp.playing = false;
      if (sp.next > 0 && !sp.final) { sp.underruns = (sp.underruns || 0) + 1; sp.rebuffer = true; }
      this._maybeDone(); return;
    }
    if ((sp.next === 0 || sp.rebuffer) && !sp.final && this.bufferS > 0) {
      // estimated seconds ready to play (~14 characters per spoken second at speed 1)
      let ready = 0;
      for (const x of sp.segs.values()) if (x.seq >= sp.next) ready += x.text.length / 14;
      if (ready < this.bufferS) { sp.playing = false; return; }   // wait for more audio (or the end of the reply)
    }
    sp.rebuffer = false;
    sp.playing = true;
    await seg.ready;
    if (this.sp !== sp) return;                                    // interrupted meanwhile
    sp.next += 1;
    if (seg.failed || !seg.blobUrl) { this._next(); return; }
    sp.marks.push({ seq: seg.seq, arrived: seg.arrived - sp.t0, started: performance.now() - sp.t0, chars: seg.text.length });
    if (this.state !== "speaking") this.set("speaking");
    bus.emit("voice.speaking", { seq: seg.seq, text: seg.text });
    this.audio.src = seg.blobUrl;
    this.audio.play().catch(() => this._next());
    sp.segs.delete(seg.seq);
    setTimeout(() => URL.revokeObjectURL(seg.blobUrl), 120000);
  }
  _maybeDone() {
    const sp = this.sp;
    if (!sp || sp.playing || !sp.final || sp.next < sp.count) return;
    window.__lastSpeech = { id: sp.id, marks: sp.marks, server: sp.server, underruns: sp.underruns || 0, buffer: this.bufferS };   // timing for diagnostics/tests
    bus.emit("voice.speech_done", window.__lastSpeech);
    this.sp = null;
    if (this.state === "speaking") this._afterSpeak();
  }
  _dropSpeech() {
    if (this.sp) for (const s of this.sp.segs.values()) s.blobUrl && URL.revokeObjectURL(s.blobUrl);
    this.sp = null;
    if (!this.audio.paused) { this.audio.pause(); this.audio.currentTime = 0; }
  }
  // iOS Safari only lets an <audio> element play after a user gesture: prime it while we still have one.
  _unlock() {
    if (this._unlocked) return;
    this._unlocked = true;
    try { this.audio.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA="; this.audio.play().catch(() => { this._unlocked = false; }); } catch { this._unlocked = false; }
  }
  // Speak any text (replay button, wake-word "Yes?"): streamed too, so the first sentence starts quickly.
  async say(text) {
    if (!text) return;
    const id = this.beginSpeech();
    try { await api("/api/voice/speak_stream", { method: "POST", body: { text, speech_id: id } }); }
    catch (e) { this.speechFailed(id, e.message); }
  }
  // Play one finished audio file (voice preview, briefings broadcast by the core).
  play(url) {
    this._dropSpeech();
    const sep = url.includes("?") ? "&" : "?";
    this.audio.src = `${url}${sep}token=${encodeURIComponent(authToken())}`;
    this.set("speaking");
    this.audio.play().catch(() => this._afterSpeak());
  }
  interrupt() {
    this._dropSpeech();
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
bus.on("mic.lost", () => { if (voice.mode) voice.close(); });
bus.on("voice.play", (d) => { if (document.visibilityState === "visible" && localStorage.getItem("jarvis_autoplay") !== "0") voice.play(d.url); });
bus.on("voice.stop", () => { if (!voice.audio.paused) voice.audio.pause(); });
bus.on("voice.segment", (d) => voice._segment(d));
bus.on("settings.changed", () => voice.loadPrefs());
