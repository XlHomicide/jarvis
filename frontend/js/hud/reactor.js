// Holographic core visualiser. Original design: concentric segmented rings, tick scale,
// orbiting markers and a luminous core that reacts to JARVIS' state and live audio level.

const STATE_STYLE = {
  idle: { speed: 0.35, glow: 0.55, label: "Standing by" },
  ptt_only: { speed: 0.35, glow: 0.55, label: "Standing by" },
  listening: { speed: 0.9, glow: 1.0, label: "Listening" },
  processing: { speed: 2.2, glow: 0.85, label: "Processing" },
  thinking: { speed: 2.2, glow: 0.85, label: "Processing" },
  speaking: { speed: 0.8, glow: 0.95, label: "Speaking" },
  error: { speed: 0.2, glow: 0.4, label: "Attention required", color: "255,77,97" },
  offline: { speed: 0.08, glow: 0.18, label: "Offline" },
  booting: { speed: 1.4, glow: 0.7, label: "Initialising" },
  off: { speed: 0.35, glow: 0.55, label: "Standing by" },
};

function accentRGB() {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--accent-rgb").trim();
  return v || "25,230,255";
}

export class Reactor {
  constructor(canvas, { mini = false } = {}) {
    this.c = canvas;
    this.ctx = canvas.getContext("2d");
    this.mini = mini;
    this.state = "idle";
    this.level = 0;
    this.targetLevel = 0;
    this.t = 0;
    this.rot = [0, 0, 0, 0];
    this.intensity = 1;
    this.collapse = 0; // 0..1 for shutdown
    this.build = mini ? 1 : 0; // 0..1 for boot draw-in
    this.ripples = [];
    this.last = performance.now();
    this.running = true;
    this.rgb = accentRGB();
    this._frame = this._frame.bind(this);
    this._resize();
    new ResizeObserver(() => this._resize()).observe(canvas);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { this.last = performance.now(); requestAnimationFrame(this._frame); } });
    requestAnimationFrame(this._frame);
  }

  setState(s) {
    if (s !== this.state && s === "listening") this.ripples.push({ r: 0, a: 1 });
    this.state = s;
  }
  setLevel(v) { this.targetLevel = Math.max(0, Math.min(1, v)); }
  refreshColor() { this.rgb = accentRGB(); }

  _resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const r = this.c.getBoundingClientRect();
    this.w = Math.max(10, r.width);
    this.hgt = Math.max(10, r.height);
    this.c.width = this.w * dpr;
    this.c.height = this.hgt * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  _frame(now) {
    if (!this.running || document.hidden) return;
    const dt = Math.min(0.1, (now - this.last) / 1000);
    const st = STATE_STYLE[this.state] || STATE_STYLE.idle;
    const busy = ["listening", "processing", "thinking", "speaking", "booting"].includes(this.state) || this.collapse > 0 || this.build < 1;
    const minInterval = this.mini ? (busy ? 33 : 100) : (busy ? 16 : 40);
    if (now - this.last < minInterval - 1) { requestAnimationFrame(this._frame); return; }
    this.last = now;
    this.t += dt;
    const reduce = document.documentElement.dataset.motion === "reduce";
    const sp = reduce ? 0.05 : st.speed;
    this.rot[0] += dt * 0.12 * sp;
    this.rot[1] -= dt * 0.28 * sp;
    this.rot[2] += dt * 0.55 * sp;
    this.rot[3] -= dt * 0.9 * sp;
    if (this.state === "speaking" && this.targetLevel < 0.05) this.targetLevel = 0.25 + 0.25 * Math.abs(Math.sin(this.t * 7.3)) * Math.abs(Math.sin(this.t * 3.1));
    this.level += (this.targetLevel - this.level) * Math.min(1, dt * 10);
    if (this.state !== "speaking" && this.state !== "listening") this.targetLevel *= 0.9;
    if (this.build < 1) this.build = Math.min(1, this.build + dt * 0.55);
    this._draw(st);
    requestAnimationFrame(this._frame);
  }

  _draw(st) {
    const { ctx, w, hgt } = this;
    const rgb = st.color || this.rgb;
    ctx.clearRect(0, 0, w, hgt);
    const cx = w / 2, cy = hgt / 2;
    const R = Math.min(w, hgt) * 0.46 * (1 - this.collapse * 0.85);
    if (R < 2) return;
    const b = this.build;
    const ease = (x) => 1 - Math.pow(1 - x, 3);
    const glow = st.glow * this.intensity * (1 - this.collapse);
    const col = (a) => `rgba(${rgb},${Math.max(0, Math.min(1, a))})`;

    // ambient bloom
    const g = ctx.createRadialGradient(cx, cy, R * 0.05, cx, cy, R * 1.25);
    g.addColorStop(0, col(0.22 * glow + this.level * 0.25));
    g.addColorStop(0.35, col(0.07 * glow));
    g.addColorStop(1, col(0));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, hgt);

    ctx.lineCap = "round";
    // 1. outer tick scale
    const ticks = this.mini ? 36 : 120;
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(this.rot[0]);
    for (let i = 0; i < ticks * ease(b); i++) {
      const a = (i / ticks) * Math.PI * 2;
      const major = i % (ticks / 12) === 0;
      const r1 = R * (major ? 0.9 : 0.94), r2 = R * 0.985;
      ctx.strokeStyle = col(major ? 0.75 * glow + 0.15 : 0.25 * glow + 0.05);
      ctx.lineWidth = major ? 2 : 1;
      ctx.beginPath(); ctx.moveTo(Math.cos(a) * r1, Math.sin(a) * r1); ctx.lineTo(Math.cos(a) * r2, Math.sin(a) * r2); ctx.stroke();
    }
    ctx.restore();

    // 2. segmented ring
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(this.rot[1]);
    const segs = 8;
    ctx.lineWidth = Math.max(2, R * 0.035);
    for (let i = 0; i < segs; i++) {
      const a0 = (i / segs) * Math.PI * 2 + 0.06, a1 = a0 + (Math.PI * 2 / segs) * (0.62 + 0.18 * Math.sin(this.t * 0.7 + i)) * ease(b);
      ctx.strokeStyle = col(0.55 * glow + 0.1);
      ctx.shadowColor = col(0.9); ctx.shadowBlur = this.mini ? 4 : 12 * glow;
      ctx.beginPath(); ctx.arc(0, 0, R * 0.8, a0, a1); ctx.stroke();
    }
    ctx.restore();

    // 3. thin dashed orbit with markers
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(this.rot[2]);
    ctx.setLineDash([2, 7]); ctx.lineWidth = 1; ctx.strokeStyle = col(0.35 * glow + 0.05);
    ctx.beginPath(); ctx.arc(0, 0, R * 0.69, 0, Math.PI * 2 * ease(b)); ctx.stroke(); ctx.setLineDash([]);
    for (let i = 0; i < 3; i++) {
      const a = (i / 3) * Math.PI * 2;
      ctx.fillStyle = col(0.9 * glow + 0.1);
      ctx.beginPath(); ctx.arc(Math.cos(a) * R * 0.69, Math.sin(a) * R * 0.69, Math.max(1.5, R * 0.018), 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();

    // 4. reactive inner ring (audio / processing)
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(this.rot[3]);
    const bars = this.mini ? 24 : 72;
    const base = R * 0.5;
    for (let i = 0; i < bars; i++) {
      const a = (i / bars) * Math.PI * 2;
      let amp;
      if (this.state === "processing" || this.state === "thinking" || this.state === "booting") amp = 0.25 + 0.75 * Math.max(0, Math.sin(a * 3 - this.t * 6));
      else amp = 0.12 + this.level * (0.6 + 0.4 * Math.sin(i * 1.7 + this.t * 9)) + 0.05 * Math.sin(this.t * 2 + i);
      const len = R * 0.11 * Math.max(0.08, amp) * ease(b);
      ctx.strokeStyle = col(0.3 + 0.6 * amp * glow);
      ctx.lineWidth = Math.max(1, R * 0.012);
      ctx.beginPath(); ctx.moveTo(Math.cos(a) * base, Math.sin(a) * base); ctx.lineTo(Math.cos(a) * (base + len), Math.sin(a) * (base + len)); ctx.stroke();
    }
    ctx.restore();

    // 5. core triangle frame + core
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(-this.rot[0] * 2);
    ctx.strokeStyle = col(0.4 * glow + 0.1); ctx.lineWidth = 1.2;
    ctx.beginPath();
    for (let i = 0; i <= 3; i++) {
      const a = (i / 3) * Math.PI * 2 - Math.PI / 2;
      const p = [Math.cos(a) * R * 0.4, Math.sin(a) * R * 0.4];
      i === 0 ? ctx.moveTo(...p) : ctx.lineTo(...p);
    }
    ctx.stroke();
    ctx.restore();
    const pulse = 0.88 + 0.12 * Math.sin(this.t * (this.state === "listening" ? 5 : 1.6)) + this.level * 0.35;
    const coreR = R * 0.27 * pulse * ease(b);
    const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
    cg.addColorStop(0, `rgba(255,255,255,${0.85 * glow + 0.1})`);
    cg.addColorStop(0.25, col(0.85 * glow + 0.1));
    cg.addColorStop(0.7, col(0.25 * glow));
    cg.addColorStop(1, col(0));
    ctx.fillStyle = cg;
    ctx.beginPath(); ctx.arc(cx, cy, coreR, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = col(0.8 * glow + 0.1); ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.3 * ease(b), 0, Math.PI * 2); ctx.stroke();

    // listening ripples
    for (const rp of this.ripples) {
      rp.r += 0.02; rp.a -= 0.018;
      ctx.strokeStyle = col(rp.a * 0.6); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(cx, cy, R * (0.3 + rp.r), 0, Math.PI * 2); ctx.stroke();
    }
    this.ripples = this.ripples.filter((r) => r.a > 0);
    if (this.state === "listening" && Math.random() < 0.02) this.ripples.push({ r: 0, a: 0.8 });

    if (!this.mini && R > 110) {
      ctx.fillStyle = col(0.9 * glow + 0.1);
      ctx.font = `700 ${Math.max(9, R * 0.065)}px Rajdhani, sans-serif`;
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("J.A.R.V.I.S", cx, cy + R * 0.58);
    }
  }

  async shutdown() {
    this.state = "offline";
    return new Promise((resolve) => {
      const start = performance.now();
      const step = (now) => {
        this.collapse = Math.min(1, (now - start) / 1600);
        if (this.collapse < 1) requestAnimationFrame(step); else resolve();
      };
      requestAnimationFrame(step);
    });
  }
}

export function stateLabel(s) { return (STATE_STYLE[s] || STATE_STYLE.idle).label; }
