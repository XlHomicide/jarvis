// Optional ambient city sound, synthesised with the Web Audio API (no audio files). OFF by default: nothing is created until the user enables it from
// City settings (a click, so the browser allows audio). Categories can be switched individually; everything stops when the city is not visible.
export function createCityAudio() {
  let ctx = null, master = null, nodes = {}, timer = 0, on = false, getState = () => ({ walking: 0, talking: 0, traffic: 0 });
  const noiseBuf = () => { const b = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate), d = b.getChannelData(0); let last = 0; for (let i = 0; i < d.length; i++) { const w = Math.random() * 2 - 1; last = (last + 0.02 * w) / 1.02; d[i] = last * 3.5; } return b; };
  function build() {
    ctx = new (window.AudioContext || window.webkitAudioContext)(); master = ctx.createGain(); master.gain.value = 0.7; master.connect(ctx.destination);
    const loop = (filterType, freq, q, gain) => { const src = ctx.createBufferSource(); src.buffer = noiseBuf(); src.loop = true; const f = ctx.createBiquadFilter(); f.type = filterType; f.frequency.value = freq; f.Q.value = q; const g = ctx.createGain(); g.gain.value = 0; src.connect(f); f.connect(g); g.connect(master); src.start(); return { g, f, base: gain }; };
    nodes.ambience = loop("lowpass", 380, 0.7, 0.16); nodes.office = loop("bandpass", 1100, 0.9, 0.05); nodes.vehicles = loop("lowpass", 160, 1.2, 0.18);
    const hum = ctx.createOscillator(); hum.frequency.value = 52; const hg = ctx.createGain(); hg.gain.value = 0; hum.connect(hg); hg.connect(master); hum.start(); nodes.hum = { g: hg, base: 0.018 };
  }
  function burst(freq, dur, gain, type = "highpass", q = 1) { if (!ctx) return; const src = ctx.createBufferSource(); src.buffer = noiseBuf(); const f = ctx.createBiquadFilter(); f.type = type; f.frequency.value = freq; f.Q.value = q; const g = ctx.createGain(); const t = ctx.currentTime; g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(gain, t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, t + dur); src.connect(f); f.connect(g); g.connect(master); src.start(t, Math.random()); src.stop(t + dur + 0.05); }
  function tick(cfg) {
    if (!ctx || !on) return; const s = getState(), c = cfg.sound, set = (n, v) => n.g.gain.setTargetAtTime(v, ctx.currentTime, 0.6);
    set(nodes.ambience, c.ambience ? nodes.ambience.base : 0); set(nodes.hum, c.ambience ? nodes.hum.base : 0); set(nodes.office, c.office ? nodes.office.base * Math.min(1, 0.3 + s.working / 25) : 0);
    set(nodes.vehicles, c.vehicles && cfg.fx.vehicles ? nodes.vehicles.base * Math.min(1, s.traffic / 40) : 0);
    if (c.footsteps && s.walking > 0 && Math.random() < Math.min(0.9, s.walking / 12)) burst(2600, 0.04, 0.05);                       // a footstep tick for the people near the camera
    if (c.voices && s.talking > 0 && Math.random() < 0.55) burst(520 + Math.random() * 260, 0.22 + Math.random() * 0.2, 0.05, "bandpass", 2.5);   // distant murmur while someone is talking
  }
  return {
    async enable(getS, cfg) { getState = getS; if (!ctx) build(); await ctx.resume(); on = true; clearInterval(timer); timer = setInterval(() => tick(cfg), 130); tick(cfg); },
    disable() { on = false; clearInterval(timer); if (ctx) { for (const n of Object.values(nodes)) n.g.gain.setTargetAtTime(0, ctx.currentTime, 0.2); ctx.suspend(); } },
    pause() { if (ctx && on) ctx.suspend(); }, resume() { if (ctx && on) ctx.resume(); }, get active() { return on; }, dispose() { clearInterval(timer); on = false; ctx?.close(); ctx = null; nodes = {}; },
  };
}
