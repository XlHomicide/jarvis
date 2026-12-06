// Media Studio – library (pictures, audio, video), transcription and video summaries, voice recorder, Kokoro speech,
// image generation, screenshots, audio processing and conversion. Every action is a JARVIS tool (same rules as chat);
// results are new files – originals are never overwritten.
import { api, get, post } from "./api.js";
import { ago, bytes, card, empty, h, modal, pill, toast } from "./ui.js";

const set = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
const btn = (label, onclick, cls = "") => h("button", { class: `btn ${cls}`, onclick }, label);
const ICON = { image: "▣", audio: "♫", video: "▶" };
const FORMATS = { audio: ["mp3", "wav", "ogg", "flac", "m4a", "opus"], video: ["mp4", "webm", "mkv", "gif", "mp3"], image: ["png", "jpg", "webp"] };
const dur = (s) => s == null ? "–" : s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}` : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const urls = new Set();

async function blobUrl(path, thumb = false) {
  const res = await api(`${thumb ? "/api/media/thumb" : "/api/files/raw"}?path=${encodeURIComponent(path)}`, { raw: true });
  if (!res.ok) throw new Error((await res.text()) || "Can't read the file");
  const u = URL.createObjectURL(await res.blob()); urls.add(u); return u;
}
async function tool(name, args, busyEl) {
  if (busyEl) set(busyEl, h("div", { class: "muted" }, "Working… (transcribing or converting can take a while)"));
  const r = await post("/api/tools/execute", { tool: name, args });
  if (r.pending_approval) toast({ title: `Approval needed (#${r.approval_id})`, body: r.message || "", level: "warning" });
  else if (!r.ok) { toast({ title: "Not done", body: r.error || r.message || "", level: "error" }); if (busyEl) set(busyEl, h("div", { class: "db-error" }, r.error || r.message || "Failed")); }
  return r;
}
const player = (kind, url) => kind === "image" ? h("img", { src: url, class: "md-full" }) : kind === "video" ? h("video", { src: url, controls: true, class: "md-full" }) : h("audio", { src: url, controls: true, style: { width: "100%" } });

export async function media(root) {
  urls.forEach((u) => URL.revokeObjectURL(u)); urls.clear();
  const q = new URLSearchParams(location.hash.split("?")[1] || "");
  let tab = q.get("tab") || "library";
  const body = h("div"), side = h("div", { class: "md-side" });
  const tabs = h("div", { class: "tabs" }, [["library", "Library"], ["record", "Record"], ["speech", "Speech"], ["images", "Image generation"], ["screenshots", "Screenshots"]]
    .map(([t, l]) => h("button", { "data-t": t, onclick: () => { tab = t; render(); } }, l)));
  root.append(h("div", { class: "view-head" }, h("div", {}, h("h1", {}, "Media Studio"),
    h("div", { class: "sub" }, "Your pictures, audio and video – transcribe, summarise, record, speak, generate, convert"))), tabs, h("div", { class: "md" }, body, side));

  function render() {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.t === tab));
    ({ library, record, speech, images, screenshots })[tab]();
  }

  // ---------------------------------------------------------------- library
  const L = { kind: "", q: "" };
  async function library() {
    const search = h("input", { class: "input", placeholder: "Search names…", value: L.q, style: { width: "220px" } });
    search.addEventListener("keydown", (e) => { if (e.key === "Enter") { L.q = search.value; library(); } });
    const grid = h("div", { class: "md-grid" }, h("div", { class: "muted" }, "Scanning your media folders…"));
    const head = h("div", { class: "row wrap", style: { gap: "6px", marginBottom: "8px" } });
    set(body, head, grid);
    let r;
    try { r = await get(`/api/media/library?${new URLSearchParams({ ...(L.kind ? { kind: L.kind } : {}), ...(L.q ? { q: L.q } : {}), limit: 600 })}`); }
    catch (e) { return set(grid, empty(e.message)); }
    set(head, ["", "image", "audio", "video"].map((k) => btn(k ? `${ICON[k]} ${k} (${r.counts[k]})` : `All (${r.total})`, () => { L.kind = k; library(); }, `sm ${L.kind === k ? "primary" : ""}`)),
      h("span", { class: "grow" }), search, btn("Search", () => { L.q = search.value; library(); }, "sm"));
    if (!r.items.length) return set(grid, empty("No media found."));
    const io = new IntersectionObserver((ents) => ents.forEach(async (e) => {
      if (!e.isIntersecting) return; io.unobserve(e.target);
      try { e.target.style.backgroundImage = `url(${await blobUrl(e.target.dataset.path, true)})`; e.target.classList.add("has"); } catch { /* icon stays */ }
    }), { rootMargin: "200px" });
    let shown = 120;
    const draw = () => {
      set(grid, r.items.slice(0, shown).map((it) => {
        const th = h("div", { class: "md-thumb", "data-path": it.path }, ICON[it.kind]);
        if (it.kind !== "audio" && !it.name.toLowerCase().endsWith(".svg")) io.observe(th);
        return h("div", { class: "md-tile", title: it.path, onclick: () => detail(it) }, th, h("div", { class: "md-name" }, it.name),
          h("div", { class: "muted md-meta" }, `${bytes(it.size)} · ${ago(it.mtime)}`));
      }), shown < r.items.length ? btn(`Show more (${r.items.length - shown})`, () => { shown += 120; draw(); }, "sm") : null);
    };
    draw();
    if (q.get("path")) { const it = r.items.find((x) => x.path === q.get("path")); if (it) detail(it); }
  }

  async function detail(it) {
    const prev = h("div", { class: "muted" }, "Loading…"), info = h("div"), out = h("div");
    set(side, card(it.name, h("div", { class: "col" }, prev, info,
      h("div", { class: "row wrap", style: { gap: "6px" } },
        it.kind !== "image" ? btn("Transcribe", async () => { const r = await tool("transcribe_media", { path: it.path }, out); if (r.ok) set(out, transcript(r.result)); }, "sm primary") : null,
        it.kind !== "image" ? btn("Summarise", async () => { const r = await tool("summarise_media", { path: it.path }, out); if (r.ok) set(out, summary(r.result)); }, "sm") : null,
        btn("Convert…", () => convertDlg(it, out), "sm"), it.kind !== "image" ? btn("Audio tools…", () => processDlg(it, out), "sm") : null,
        btn("Show in File Commander", () => { location.hash = `#/files?left=${encodeURIComponent(it.path.replace(/\/[^/]+$/, ""))}`; }, "sm")), out)));
    try {
      if (it.size > 300 * 2 ** 20) set(prev, empty(`Too large to preview here (${bytes(it.size)}).`));
      else set(prev, player(it.kind, await blobUrl(it.path)));
    } catch (e) { set(prev, empty(e.message)); }
    try {
      const m = await get(`/api/media/info?path=${encodeURIComponent(it.path)}`);
      set(info, h("div", { class: "md-info" }, [["Size", bytes(m.size)], ["Length", m.duration ? dur(m.duration) : null], ["Video", m.video ? `${m.video.width}×${m.video.height} ${m.video.codec}${m.video.fps ? ` · ${m.video.fps} fps` : ""}` : null],
        ["Audio", m.audio ? `${m.audio.codec} · ${m.audio.channels} ch · ${m.audio.sample_rate} Hz` : null], ["Format", m.format], ...Object.entries(m.tags || {})]
        .filter(([, v]) => v).map(([k, v]) => h("div", {}, h("span", { class: "muted" }, `${k}: `), String(v)))));
    } catch { set(info); }
  }
  const transcript = (r) => card(`Transcript – ${r.words} words`, h("div", { class: "col" }, h("pre", { class: "out md-text" }, r.text || "(no speech found)"),
    h("div", { class: "muted", style: { fontSize: "12px" } }, `${r.provider || ""} · saved to ${r.saved_to}`), btn("Copy", () => { navigator.clipboard.writeText(r.text); toast({ title: "Copied" }); }, "sm")));
  const summary = (r) => card("Summary", h("div", { class: "col" }, h("pre", { class: "out md-text" }, r.summary), h("div", { class: "muted", style: { fontSize: "12px" } }, `from ${r.words} words · saved to ${r.summary_saved_to || r.saved_to}`)));
  const done = (r, out) => {
    if (!r.ok) return;
    const x = r.result;
    set(out, card(x.background_job ? "Started" : "Done", h("div", { class: "col" }, h("div", { class: "mono", style: { fontSize: "12px" } }, x.output),
      x.background_job ? h("div", { class: "muted" }, `${x.note} (job #${x.background_job})`) : h("div", { class: "muted" }, bytes(x.size)))));
    if (!x.background_job) toast({ title: "New file saved", body: x.output.split("/").pop() });
  };
  async function convertDlg(it, out) {
    const sel = h("select", { class: "input" }, FORMATS[it.kind].filter((f) => !it.name.toLowerCase().endsWith(`.${f}`)).map((f) => h("option", { value: f }, f)));
    if (!await modal(`Convert ${it.name}`, h("div", { class: "col" }, h("label", {}, "To ", sel), h("div", { class: "muted" }, "A new file is made next to the original. Video runs in the background.")), [{ label: "Convert" }])) return;
    done(await tool("convert_media", { path: it.path, format: sel.value }, out), out);
  }
  async function processDlg(it, out) {
    const op = h("select", { class: "input" }, [["trim", "Trim"], ["normalize", "Normalise loudness"], ["volume", "Change volume"], ["mono", "Make mono"], ["fade", "Fade in/out"], ...(it.kind === "video" ? [["extract_audio", "Extract audio (mp3)"]] : [])]
      .map(([v, l]) => h("option", { value: v }, l)));
    const s = h("input", { class: "input", type: "number", step: "0.1", placeholder: "start (s)", style: { width: "110px" } });
    const e = h("input", { class: "input", type: "number", step: "0.1", placeholder: "end (s)", style: { width: "110px" } });
    const db = h("input", { class: "input", type: "number", step: "1", placeholder: "dB, e.g. 6 or -6", style: { width: "140px" } });
    const extra = h("div", { class: "row", style: { gap: "6px" } });
    const upd = () => set(extra, op.value === "trim" ? [s, e] : op.value === "volume" ? [db] : []);
    op.addEventListener("change", upd); upd();
    if (!await modal(`Audio tools – ${it.name}`, h("div", { class: "col" }, op, extra, h("div", { class: "muted" }, "The result is a new file; the original is untouched.")), [{ label: "Apply" }])) return;
    const args = { path: it.path, operation: op.value };
    if (op.value === "trim") { if (s.value) args.start = Number(s.value); if (e.value) args.end = Number(e.value); }
    if (op.value === "volume") args.db = Number(db.value);
    done(await tool("process_audio", args, out), out);
  }

  // ---------------------------------------------------------------- record
  function record() {
    set(side);
    const status = h("div", { class: "muted" }, "Press Record and allow the microphone."), out = h("div"), meter = h("div", { class: "md-meter" }, h("div"));
    let rec = null, chunks = [], stream = null, t0 = 0, timer = null, ctx = null;
    const recBtn = btn("● Record", async () => {
      if (rec) { rec.stop(); return; }
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (e) { return set(status, h("span", { class: "db-error" }, `Microphone unavailable: ${e.message}`)); }
      ctx = new AudioContext(); const an = ctx.createAnalyser(); ctx.createMediaStreamSource(stream).connect(an); const buf = new Uint8Array(an.fftSize);
      chunks = []; rec = new MediaRecorder(stream); rec.ondataavailable = (e) => chunks.push(e.data);
      rec.onstop = async () => {
        clearInterval(timer); stream.getTracks().forEach((t) => t.stop()); ctx.close(); rec = null; recBtn.textContent = "● Record"; recBtn.classList.remove("danger");
        const blob = new Blob(chunks, { type: "audio/webm" }); set(status, `Saving ${bytes(blob.size)}…`);
        const fd = new FormData(); fd.append("file", blob, "recording.webm");
        try {
          const r = await api("/api/media/upload", { method: "POST", form: fd });
          set(status, `Saved: ${r.path}`);
          set(out, h("audio", { src: URL.createObjectURL(blob), controls: true, style: { width: "100%" } }), h("div", { class: "row", style: { gap: "6px", marginTop: "8px" } },
            btn("Transcribe", async () => { const t = await tool("transcribe_media", { path: r.path }, res); if (t.ok) set(res, transcript(t.result)); }, "sm primary"),
            btn("Convert to mp3", async () => done(await tool("convert_media", { path: r.path, format: "mp3" }, res), res), "sm")), res);
        } catch (e) { set(status, h("span", { class: "db-error" }, e.message)); }
      };
      const res = h("div");
      rec.start(); t0 = Date.now(); recBtn.textContent = "■ Stop"; recBtn.classList.add("danger");
      timer = setInterval(() => { an.getByteTimeDomainData(buf); const peak = Math.max(...buf.map((v) => Math.abs(v - 128))) / 128;
        meter.firstChild.style.width = `${Math.min(100, peak * 140)}%`; set(status, `Recording… ${dur((Date.now() - t0) / 1000)}`); }, 100);
    }, "primary");
    set(body, card("Voice recorder", h("div", { class: "col" }, h("div", { class: "row", style: { gap: "8px" } }, recBtn, status), meter, out,
      h("div", { class: "muted", style: { fontSize: "12px" } }, "Recordings are saved in JARVIS's media folder (only your account can read it)."))));
  }

  // ---------------------------------------------------------------- speech (Kokoro only)
  function speech() {
    set(side);
    const ta = h("textarea", { class: "input", rows: 6, placeholder: "Type what JARVIS should say…" });
    const speed = h("input", { type: "range", min: "0.7", max: "1.3", step: "0.05", value: "1" }), out = h("div");
    set(body, card("Text to speech", h("div", { class: "col" }, ta, h("label", { class: "row", style: { gap: "8px" } }, "Speed", speed),
      btn("Create speech", async () => {
        const r = await tool("speech_to_file", { text: ta.value, speed: Number(speed.value) }, out);
        if (r.ok) set(out, h("audio", { src: await blobUrl(r.result.path), controls: true, autoplay: true, style: { width: "100%" } }), h("div", { class: "muted mono", style: { fontSize: "12px" } }, r.result.path));
      }, "primary"), out, h("div", { class: "muted", style: { fontSize: "12px" } }, "Uses JARVIS's Kokoro voice. If Kokoro isn't working you'll see the error – it never switches to another voice."))));
  }

  // ---------------------------------------------------------------- image generation
  async function images() {
    set(side);
    const prompt = h("textarea", { class: "input", rows: 3, placeholder: "Describe the image…" });
    const size = h("select", { class: "input", style: { width: "auto" } }, [["1024x1024", "Square"], ["1536x1024", "Landscape"], ["1024x1536", "Portrait"]].map(([v, l]) => h("option", { value: v }, l)));
    const quality = h("select", { class: "input", style: { width: "auto" } }, ["low", "medium", "high"].map((v) => h("option", { value: v, selected: v === "medium" }, v)));
    const out = h("div"), gallery = h("div", { class: "md-grid" });
    set(body, card("Generate an image", h("div", { class: "col" }, prompt, h("div", { class: "row", style: { gap: "6px" } }, size, quality,
      btn("Generate", async () => {
        const r = await tool("generate_image", { prompt: prompt.value, size: size.value, quality: quality.value }, out);
        if (r.ok) { set(out, h("img", { src: await blobUrl(r.result.path), class: "md-full" }), h("div", { class: "muted mono", style: { fontSize: "12px" } }, r.result.path)); loadGallery(); }
      }, "primary")), h("div", { class: "muted", style: { fontSize: "12px" } }, "Uses OpenAI image generation with your key – each image costs money (low ≈ cents, high more)."), out)),
      h("div", { style: { height: "10px" } }), card("Generated images", gallery));
    async function loadGallery() {
      const r = await get(`/api/media/library?kind=image&limit=60`);
      const mine = r.items.filter((i) => i.path.includes("/media/images/"));
      set(gallery, mine.length ? mine.map((it) => { const th = h("div", { class: "md-thumb" }, "▣"); blobUrl(it.path, true).then((u) => { th.style.backgroundImage = `url(${u})`; th.classList.add("has"); }).catch(() => {});
        return h("div", { class: "md-tile", onclick: () => { tab = "library"; render(); setTimeout(() => detail(it), 50); } }, th, h("div", { class: "md-name" }, it.name)); }) : empty("None yet."));
    }
    loadGallery();
  }

  // ---------------------------------------------------------------- screenshots
  async function screenshots() {
    set(side);
    const grid = h("div", { class: "md-grid" });
    set(body, card("Screenshots", h("div", { class: "col" }, h("div", { class: "row" }, btn("Take screenshot now", async () => {
      const r = await tool("take_screenshot", {}); if (r.ok) { toast({ title: "Screenshot saved" }); screenshots(); }
    }, "primary")), grid)));
    const list = await get("/api/media/screenshots");
    set(grid, list.length ? list.slice(0, 120).map((s) => { const th = h("div", { class: "md-thumb" }, "▣"); blobUrl(s.path, true).then((u) => { th.style.backgroundImage = `url(${u})`; th.classList.add("has"); }).catch(() => {});
      return h("div", { class: "md-tile", title: s.path, onclick: () => detail({ ...s, kind: "image" }) }, th, h("div", { class: "md-name" }, s.name), h("div", { class: "muted md-meta" }, ago(s.mtime))); }) : empty("No screenshots yet."));
  }

  render();
}
