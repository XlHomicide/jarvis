// Microphone manager – the ONLY place that calls getUserMedia.
//  * never asks on its own: permission is requested only from a user action (acquire()), never when a page opens;
//  * one request at a time (concurrent callers share the in-flight request – no leaked streams);
//  * fully asynchronous: nothing here blocks rendering or scrolling, and a prompt that is never answered just leaves
//    the status at "waiting" while the rest of the interface keeps working;
//  * reports permission (granted / denied / prompt), device availability, and live loss of the device;
//  * releases tracks and the audio context when released.
import { bus } from "./api.js";

const PROMPT_PATIENCE_MS = 20000;

class MicManager {
  constructor() {
    this.status = "idle";           // idle | requesting | waiting | active | denied | unavailable | busy | disconnected | error
    this.permission = "unknown";    // granted | denied | prompt | unknown (Permissions API missing)
    this.devices = [];              // audio inputs; labels are empty until permission is granted
    this.error = null;
    this.stream = null; this.ctx = null; this.analyser = null; this.source = null;
    this._pending = null; this._permStatus = null; this._seq = 0;
    this.isElectron = !!window.jarvisDesktop;
    navigator.mediaDevices?.addEventListener?.("devicechange", () => this._onDeviceChange());
    this.watchPermission();
    this.refreshDevices();
  }

  snapshot() { return { status: this.status, permission: this.permission, devices: this.devices, error: this.error, electron: this.isElectron, supported: !!navigator.mediaDevices?.getUserMedia }; }
  _set(status, error = null) { this.status = status; this.error = error; bus.emit("mic.status", this.snapshot()); }

  async watchPermission() {
    try {
      const p = await navigator.permissions.query({ name: "microphone" });
      this._permStatus = p; this.permission = p.state;
      p.onchange = () => {                        // Allow / Block changed at runtime (site settings, OS, Electron)
        this.permission = p.state;
        if (p.state === "denied" && this.stream) this.release("denied");
        else bus.emit("mic.status", this.snapshot());
        this.refreshDevices();
      };
      bus.emit("mic.status", this.snapshot());
    } catch { this.permission = "unknown"; }     // Safari / some embedded browsers have no microphone permission query
  }

  // listing never prompts. Labels stay blank until the user has granted access once.
  async refreshDevices() {
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      this.devices = all.filter((d) => d.kind === "audioinput");
      this.outputs = all.filter((d) => d.kind === "audiooutput");
    } catch { this.devices = []; this.outputs = []; }
    if (this.status === "idle" && !this.devices.length && navigator.mediaDevices) this.status = "idle";
    bus.emit("mic.status", this.snapshot());
    return { inputs: this.devices, outputs: this.outputs || [] };
  }

  _onDeviceChange() {
    this.refreshDevices().then(() => {
      if (!this.stream) return;
      const id = this.stream.getAudioTracks()[0]?.getSettings?.().deviceId;
      if (id && !this.devices.some((d) => d.deviceId === id)) this.release("disconnected");
    });
  }

  static explain(e) {
    const n = e?.name || "";
    if (n === "NotAllowedError" || n === "SecurityError") return ["denied", "Microphone access was blocked. Allow it for JARVIS in the browser's site settings (or your system's privacy settings), then press Retry."];
    if (n === "NotFoundError" || n === "DevicesNotFoundError") return ["unavailable", "No microphone was found. Connect one, then press Retry."];
    if (n === "NotReadableError" || n === "TrackStartError") return ["busy", "The microphone is in use by another program or cannot be opened. Close the other program, then press Retry."];
    if (n === "OverconstrainedError") return ["unavailable", "The selected microphone is not available."];
    if (n === "AbortError") return ["error", "The microphone request was interrupted. Press Retry."];
    return ["error", e?.message || "The microphone could not be opened."];
  }

  // Open the microphone. Safe to call repeatedly / concurrently: callers share one request.
  acquire(deviceId = "") {
    if (this.stream && this.stream.active) return Promise.resolve(this.stream);
    if (this._pending) return this._pending;
    if (!navigator.mediaDevices?.getUserMedia) {
      this._set("unavailable", "This page cannot use the microphone (it needs HTTPS or the desktop app).");
      return Promise.reject(Object.assign(new Error(this.error), { name: "NotSupportedError", status: "unavailable" }));
    }
    const seq = ++this._seq;
    this._set("requesting");
    const waiting = setTimeout(() => { if (this._seq === seq && this.status === "requesting") this._set("waiting"); }, PROMPT_PATIENCE_MS);
    const ask = (id) => navigator.mediaDevices.getUserMedia({ audio: { deviceId: id ? { exact: id } : undefined, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    this._pending = ask(deviceId).catch((e) => {
      if (e?.name === "OverconstrainedError" && deviceId) return ask("");      // saved microphone is gone: use the default one
      throw e;
    }).then(async (stream) => {
      clearTimeout(waiting);
      if (this._seq !== seq) { stream.getTracks().forEach((t) => t.stop()); throw Object.assign(new Error("cancelled"), { name: "AbortError" }); }
      this.stream = stream;
      stream.getAudioTracks().forEach((t) => t.addEventListener("ended", () => this.release("disconnected")));
      this.ctx = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: "interactive" });
      this.source = this.ctx.createMediaStreamSource(stream);
      this.analyser = this.ctx.createAnalyser(); this.analyser.fftSize = 1024;
      this.source.connect(this.analyser);
      if (this.ctx.state === "suspended") this.ctx.resume().catch(() => {});
      this.permission = "granted";
      await this.refreshDevices();
      this._set("active");
      return stream;
    }).catch((e) => {
      clearTimeout(waiting);
      const [status, msg] = MicManager.explain(e);
      if (e?.message !== "cancelled") { if (status === "denied") this.permission = "denied"; this._set(status, msg); }
      e.status = status; e.userMessage = msg;
      throw e;
    }).finally(() => { this._pending = null; });
    return this._pending;
  }

  // Stop using the microphone: tracks stopped (hardware light off), audio graph closed.
  release(reason = "idle") {
    this._seq++;                                     // invalidates any in-flight request
    this.stream?.getTracks().forEach((t) => { try { t.stop(); } catch { /* already ended */ } });
    this.stream = null;
    try { this.source?.disconnect(); } catch { /* not connected */ }
    this.source = null; this.analyser = null;
    this.ctx?.close().catch(() => {}); this.ctx = null;
    if (reason === "disconnected") { this._set("disconnected", "The microphone was disconnected. Reconnect it and press Retry."); bus.emit("mic.lost", reason); }
    else if (reason === "denied") { this._set("denied", "Microphone permission was revoked."); bus.emit("mic.lost", reason); }
    else this._set(this.status === "active" ? "idle" : this.status, this.status === "active" ? null : this.error);
  }
}

export const mic = new MicManager();
export const describe = (snap) => ({
  active: ["ok", "Microphone on"], idle: [snap.permission === "granted" ? "ok" : "", snap.permission === "granted" ? "Allowed – not in use" : snap.permission === "denied" ? "Blocked" : snap.devices.length ? "Not enabled yet" : "No microphone detected"],
  requesting: ["info", "Waiting for permission…"], waiting: ["warn", "Waiting for you to answer the permission prompt"],
  denied: ["err", "Blocked"], unavailable: ["err", "No microphone available"], busy: ["warn", "Microphone busy"],
  disconnected: ["warn", "Microphone disconnected"], error: ["err", "Microphone error"],
}[snap.status] || ["", snap.status]);

// ---- UI: status pill + explanation + Enable / Retry. Updates live; never prompts until the user presses the button.
import { h, pill, toast } from "./ui.js";
export function micControl() {
  const wrap = h("div", { class: "col" });
  let attached = false, off = null;
  const draw = () => {
    if (wrap.isConnected) attached = true;
    else if (attached) { off?.(); return; }                      // view was removed: stop listening
    const snap = mic.snapshot(), [cls, label] = describe(snap);
    const bad = ["denied", "unavailable", "busy", "disconnected", "error"].includes(snap.status);
    const where = snap.electron
      ? "In the JARVIS desktop app, microphone access is also controlled by your system's sound settings (PipeWire/PulseAudio)."
      : "In the browser, click the lock/tune icon next to the address bar → Site settings → Microphone → Allow.";
    wrap.replaceChildren(
      h("div", { class: "row wrap" }, pill(label, cls), snap.devices.length ? h("span", { class: "muted" }, `${snap.devices.length} input device${snap.devices.length > 1 ? "s" : ""} detected`) : h("span", { class: "muted" }, "no input devices detected"),
        snap.status === "active" ? h("button", { class: "btn sm", onclick: () => mic.release() }, "Turn off") : null,
        bad || (snap.status === "idle" && snap.permission !== "granted") ? h("button", { class: "btn sm primary", disabled: snap.status === "requesting" || snap.status === "waiting", onclick: test }, bad ? "Retry" : "Enable microphone") : null),
      snap.error ? h("div", { class: `banner ${snap.status === "denied" ? "err" : "warn"}` }, snap.error, snap.status === "denied" ? h("div", { class: "muted" }, where) : null) : null,
      snap.status === "waiting" ? h("div", { class: "banner" }, "Waiting for the permission prompt. You can keep using JARVIS – nothing is blocked while it is open.") : null);
  };
  const test = async () => {                                      // user-initiated: ask once, then release (listening starts from the mic button)
    try { await mic.acquire(localStorage.getItem("jarvis_mic") || ""); toast({ title: "Microphone allowed" }); mic.release(); }
    catch (e) { if (e.message !== "cancelled") toast({ title: "Microphone", body: e.userMessage || e.message, level: "warning" }, 8000); }
  };
  off = bus.on("mic.status", draw);
  draw();
  return wrap;
}
