"""Incremental speech: speak a reply sentence by sentence while it is still being generated.

Flow: the chat engine streams the AI reply → ``SpeechStream.feed(delta)`` → ``SentenceSplitter`` emits each complete
sentence → one ordered worker per reply synthesises it with Kokoro (the only TTS engine) → the audio is kept in
memory (never written to the slow system disk) → ``voice.segment`` event → the client queues and plays segments in
order. ``cancel()`` (Stop / barge-in / a new message) drops everything not yet spoken.
"""
from __future__ import annotations

import queue
import re
import threading
import time
import uuid
from collections import OrderedDict

from core.events import bus

# ----------------------------------------------------------------------------- sentence splitting
_ABBREV = {"mr", "mrs", "ms", "dr", "prof", "st", "vs", "etc", "e.g", "i.e", "approx", "no", "fig", "jr", "sr", "inc",
           "ltd", "co", "mt", "a.m", "p.m", "u.s", "u.k"}
_BOUNDARY = re.compile(r"([.!?…]+[\"')\]]*)(\s+)|(\n+)")
MAX_SEGMENT = 160        # split long sentences (at a comma/semicolon, else a space): Kokoro here runs ~0.85x real time,
                         # so a long chunk after a short one would leave a pause while it is generated
SOFT_SPLIT_FROM = 70
FIRST_MAX = 45           # the first segment is kept short: its synthesis time is how long until JARVIS starts speaking
GROWTH = 1.3             # each segment at most 30% longer than the previous one: Kokoro generates at ~0.75x real time
                         # here, so 0.75 x 1.3 < 1 – the next segment is ready before the current one finishes playing


class SentenceSplitter:
    """Feed streamed text; get back complete, speakable segments in order (no text lost, none repeated)."""

    def __init__(self) -> None:
        self.buf = ""
        self.in_code = False
        self.emitted = 0
        self.prev_len = 0

    def _strip_code(self) -> list[str]:
        """Handle ``` fences: text inside is not spoken (once: '(code omitted)')."""
        out = []
        while "```" in self.buf:
            i = self.buf.index("```")
            if self.in_code:
                self.buf = self.buf[i + 3:]
                nl = self.buf.find("\n")              # drop the rest of the closing fence line
                self.buf = self.buf[nl + 1:] if nl >= 0 and not self.buf[:nl].strip() else self.buf
                self.in_code = False
            else:
                out.append(self.buf[:i])
                self.buf = self.buf[i + 3:]
                self.in_code = True
                out.append("\x00code\x00")
        if self.in_code:
            self.buf = self.buf[-2:] if self.buf.endswith(("`", "``")) else ""   # keep a partial closing fence
        return out

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        pre = self._strip_code()
        segs: list[str] = []
        for p in pre:
            if p == "\x00code\x00":
                segs.append("(code omitted)")
            else:
                segs.extend(self._split(p, final=True))
        if not self.in_code:
            segs.extend(self._split_buffer())
        return [s for s in segs if s.strip()]

    def _split_buffer(self) -> list[str]:
        out = []
        while True:
            limit = FIRST_MAX if self.emitted == 0 else min(MAX_SEGMENT, max(FIRST_MAX, int(self.prev_len * GROWTH)))
            cut = self._find_cut(self.buf, limit)
            if cut is None:
                break
            seg, self.buf = self.buf[:cut], self.buf[cut:].lstrip()
            if seg.strip():
                out.append(seg.strip())
                self.emitted += 1
                self.prev_len = len(seg.strip())
        return out

    def _find_cut(self, text: str, limit: int = MAX_SEGMENT) -> int | None:
        for m in _BOUNDARY.finditer(text):
            if m.group(3):                                   # newline(s): paragraph / list item
                if text[:m.start()].strip():
                    return m.end()
                continue
            end = m.end(1)
            word = re.search(r"([\w.]+)$", text[:m.start(1)])
            w = (word.group(1).lower() if word else "")
            if m.group(1) == "." and (w in _ABBREV or re.fullmatch(r"[a-z]", w)):
                continue                                     # "Dr. Smith", "e.g. this", "J. R. R."
            if text[:end].strip():
                return m.end()
        if len(text) > limit:                                # long sentence: split at a natural pause
            start = min(SOFT_SPLIT_FROM, limit // 2)
            window = text[start:limit]
            for sep in (";", ",", ":", " – ", " - "):
                k = window.rfind(sep)
                if k >= 0:
                    return start + k + len(sep)
            if len(text) > limit * 1.6:                      # a real run-on with no pause: last resort, a space
                k = text.rfind(" ", 0, limit)
                return k if k > 0 else limit
        return None

    def _split(self, text: str, final: bool) -> list[str]:
        saved, self.buf = self.buf, text
        out = self._split_buffer()
        if final and self.buf.strip():
            out.append(self.buf.strip())
        self.buf = saved
        return out

    def flush(self) -> list[str]:
        if self.in_code:
            self.buf, self.in_code = "", False
            return []
        rest = self._split(self.buf, final=True)
        self.buf = ""
        return [s for s in rest if s.strip()]

    def reset(self) -> None:
        """Drop unspoken partial text (e.g. a tool-calling round's preamble that is not the final answer)."""
        self.buf, self.in_code = "", False


# ----------------------------------------------------------------------------- in-memory segment audio
class SegmentCache:
    def __init__(self, max_items: int = 300) -> None:
        self.max = max_items
        self._d: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, key: str, data: bytes) -> None:
        with self._lock:
            self._d[key] = data
            self._d.move_to_end(key)
            while len(self._d) > self.max:
                self._d.popitem(last=False)

    def get(self, key: str) -> bytes | None:
        with self._lock:
            return self._d.get(key)


segments = SegmentCache()
_streams: dict[str, "SpeechStream"] = {}
_streams_lock = threading.Lock()


class SpeechStream:
    """Speaks one reply incrementally. Thread-safe: feed()/finish() from the chat thread, cancel() from anywhere."""

    def __init__(self, conversation_id: int | None, stream_id: str | None = None, synth=None) -> None:
        self.id = stream_id if stream_id and re.fullmatch(r"[A-Za-z0-9_-]{6,40}", stream_id) else uuid.uuid4().hex[:16]
        self.cid = conversation_id
        self.split = SentenceSplitter()
        self.q: queue.Queue = queue.Queue()
        self.cancelled = threading.Event()
        self.seq = 0
        self.fed = False
        self.t0 = time.time()
        self.metrics: dict = {"started": self.t0, "first_delta": None, "segments": [], "error": None}
        self._synth = synth or _kokoro_bytes
        self._worker = threading.Thread(target=self._run, name=f"speech-{self.id}", daemon=True)
        with _streams_lock:
            for old in list(_streams.values()):          # one reply speaks at a time: a new one interrupts
                old.cancel()
            _streams[self.id] = self
        self._worker.start()

    # -- producer side
    def feed(self, delta: str) -> None:
        if self.cancelled.is_set() or not delta:
            return
        self.fed = True
        if self.metrics["first_delta"] is None:
            self.metrics["first_delta"] = round(time.time() - self.t0, 3)
        for seg in self.split.feed(delta):
            self._submit(seg)

    def reset(self) -> None:
        self.split.reset()
        self.fed = False

    def finish(self) -> None:
        for seg in self.split.flush():
            self._submit(seg)
        self.q.put(None)

    def cancel(self) -> None:
        if not self.cancelled.is_set():
            self.cancelled.set()
            self.q.put(None)
            bus.publish("voice.segment", {"stream_id": self.id, "conversation_id": self.cid, "cancelled": True})

    def _submit(self, text: str) -> None:
        from modules.kokoro_tts import speakable
        spoken = speakable(text)
        if not spoken or not re.search(r"\w", spoken):
            return
        self.q.put((self.seq, spoken, time.time()))
        self.seq += 1

    # -- worker side
    def _run(self) -> None:
        count = 0
        try:
            while True:
                item = self.q.get()
                if item is None or self.cancelled.is_set():
                    break
                seq, text, queued_at = item
                t = time.time()
                data = self._synth(text)
                if self.cancelled.is_set():
                    break
                key = f"{self.id}-{seq}"
                segments.put(key, data)
                done = time.time()
                self.metrics["segments"].append({"seq": seq, "chars": len(text), "queued": round(queued_at - self.t0, 3),
                                                 "synth_s": round(done - t, 3), "ready": round(done - self.t0, 3)})
                if seq == 0:
                    from core import perf
                    perf.record("voice_ttfa", ms=round((done - self.t0) * 1000, 1), stream_id=self.id)
                bus.publish("voice.segment", {"stream_id": self.id, "conversation_id": self.cid, "seq": seq,
                                              "text": text, "url": f"/api/voice/segment/{key}.mp3"})
                count += 1
        except Exception as exc:
            self.metrics["error"] = f"{type(exc).__name__}: {exc}"
            bus.publish("voice.segment", {"stream_id": self.id, "conversation_id": self.cid,
                                          "error": f"Kokoro speech failed: {exc}"})
        finally:
            if not self.cancelled.is_set():
                bus.publish("voice.segment", {"stream_id": self.id, "conversation_id": self.cid, "final": True,
                                              "count": count, "metrics": self.metrics})
            with _streams_lock:
                _streams.pop(self.id, None)


def _kokoro_bytes(text: str) -> bytes:
    from backend.services import kv
    from voice.fish_audio import _kokoro_module
    mod = _kokoro_module()
    return mod.synthesize_bytes(text, speed=float(kv.get("voice_speed", 1.0)))


def cancel_all() -> int:
    with _streams_lock:
        active = list(_streams.values())
    for s in active:
        s.cancel()
    return len(active)
