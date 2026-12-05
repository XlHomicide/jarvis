"""Streamed speech: sentences are spoken as the reply streams – in order, none lost, none repeated, interruptible."""
import random
import threading
import time

import pytest

from voice import streaming
from voice.streaming import SentenceSplitter, SpeechStream


def split_all(text, chunk_sizes=None):
    sp, out, i = SentenceSplitter(), [], 0
    rnd = random.Random(7)
    while i < len(text):
        n = rnd.randint(1, 9) if chunk_sizes is None else chunk_sizes
        out += sp.feed(text[i:i + n])
        i += n
    return out + sp.flush()


def norm(s):
    return " ".join(s.split())


REPLY = ("Certainly, sir. Dr. Smith said the U.K. office opens at 9 a.m. tomorrow! Is that convenient? "
         "The CPU is at 34% and memory at 29%, e.g. well within limits.\n\n- First item\n- Second item\n"
         "Version 2.5 is installed… All systems nominal.")


def test_no_text_lost_or_repeated_any_chunking():
    for size in (None, 1, 3, 50, 10_000):
        segs = split_all(REPLY, size)
        assert norm(" ".join(segs)) == norm(REPLY)


def test_sentence_boundaries_and_abbreviations():
    segs = split_all(REPLY)
    assert segs[0] == "Certainly, sir."
    joined = " | ".join(segs)
    for phrase in ("Dr. Smith", "U.K. office", "9 a.m. tomorrow!", "e.g. well within limits.", "Version 2.5 is installed…"):
        assert any(phrase in s for s in segs), (phrase, joined)       # abbreviations/decimals never torn apart
    assert "Is that convenient?" in segs
    assert "- First item" in segs and "- Second item" in segs
    for s in segs:                                                     # only split at sentence ends or pauses
        assert s.endswith((".", "!", "?", "…", ",", ";", ":", "item")), (s, joined)


def test_first_sentence_emitted_before_reply_finishes():
    sp = SentenceSplitter()
    assert sp.feed("Certainly") == []
    assert sp.feed(", sir. The CPU") == ["Certainly, sir."]


def test_long_run_on_sentence_is_split_early():
    text = ("This is a very long first sentence that keeps going, with many clauses and asides, "
            "because the model likes to talk, and it never seems to reach a full stop at all so we must cut it somewhere")
    sp = SentenceSplitter()
    first = []
    for ch in text:
        first = sp.feed(ch)
        if first:
            break
    assert first and len(first[0]) <= streaming.FIRST_MAX


def test_code_blocks_are_not_read_out():
    segs = split_all("Run this:\n```bash\nrm -rf /tmp/x\necho done\n```\nThen restart.")
    assert segs == ["Run this:", "(code omitted)", "Then restart."]


class Recorder:
    def __init__(self, delay=0.0, fail_at=None):
        self.delay, self.fail_at, self.texts = delay, fail_at, []

    def __call__(self, text):
        if self.fail_at is not None and len(self.texts) == self.fail_at:
            raise RuntimeError("kokoro died")
        self.texts.append(text)
        time.sleep(self.delay)
        return f"MP3:{text}".encode()


@pytest.fixture
def events(monkeypatch):
    got = []
    monkeypatch.setattr(streaming.bus, "publish", lambda ev, data=None: got.append((ev, data)))
    return got


def wait_final(events, sid, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if any(e == "voice.segment" and d.get("stream_id") == sid and (d.get("final") or d.get("cancelled") or d.get("error"))
               for e, d in events):
            return
        time.sleep(0.01)
    raise AssertionError("stream did not finish")


def test_stream_speaks_in_order_while_feeding(events):
    rec = Recorder()
    s = SpeechStream(1, "testorder1", synth=rec)
    s.feed("Hello there. ")
    time.sleep(0.2)
    assert rec.texts == ["Hello there."]          # spoken before the reply is complete
    s.feed("Second sentence! Third")
    s.feed(" one?")
    s.finish()
    wait_final(events, s.id)
    segs = [d for e, d in events if e == "voice.segment" and "seq" in d]
    assert [d["seq"] for d in segs] == [0, 1, 2]
    assert [d["text"] for d in segs] == ["Hello there.", "Second sentence!", "Third one?"]
    assert streaming.segments.get(f"{s.id}-1") == b"MP3:Second sentence!"
    final = [d for e, d in events if e == "voice.segment" and d.get("final")][0]
    assert final["count"] == 3


def test_cancel_stops_remaining_segments(events):
    rec = Recorder(delay=0.15)
    s = SpeechStream(1, "testcancel", synth=rec)
    s.feed("One. Two. Three. Four. Five. ")
    time.sleep(0.05)
    s.cancel()
    s.finish()
    time.sleep(0.4)
    assert len(rec.texts) <= 1
    assert any(d.get("cancelled") for e, d in events if e == "voice.segment")
    assert not any(d.get("final") for e, d in events if e == "voice.segment")


def test_new_reply_interrupts_previous(events):
    a = SpeechStream(1, "streamAAA", synth=Recorder(delay=0.1))
    a.feed("Old reply one. Old reply two. ")
    b = SpeechStream(1, "streamBBB", synth=Recorder())
    assert a.cancelled.is_set() and not b.cancelled.is_set()
    b.feed("New reply.")
    b.finish()
    wait_final(events, b.id)


def test_kokoro_failure_reported_not_replaced(events):
    s = SpeechStream(1, "testfail1", synth=Recorder(fail_at=1))
    s.feed("Fine. This one fails. Never spoken.")
    s.finish()
    wait_final(events, s.id)
    errs = [d["error"] for e, d in events if e == "voice.segment" and d.get("error")]
    assert errs and "Kokoro speech failed: kokoro died" in errs[0]


def test_reset_drops_tool_round_preamble(events):
    rec = Recorder()
    s = SpeechStream(1, "testreset", synth=rec)
    s.feed("Let me check")
    s.reset()
    s.feed("CPU is fine.")
    s.finish()
    wait_final(events, s.id)
    assert rec.texts == ["CPU is fine."]


def _fake_openai(chunks):
    from types import SimpleNamespace as NS
    from core.intelligence import providers
    prov = providers.OpenAICompatible("openai", "OpenAI", None, needs_key=False)
    prov.client = lambda: NS(chat=NS(completions=NS(create=lambda **k: iter(chunks()))))
    return prov


def test_engine_streams_deltas_and_speech(monkeypatch, events):
    """The chat engine feeds streamed tokens to speech before the reply is complete."""
    from types import SimpleNamespace as NS
    from core.intelligence import engine

    tokens = ["Certainly", ", sir.", " All", " systems", " are", " nominal."]
    fed_at = {}
    sent = [0]

    class Speech:
        cid, fed = None, False
        def feed(self, t):
            self.fed = True
            fed_at.setdefault(len(fed_at), (t, sent[0]))
        def reset(self): pass
        def finish(self): pass

    def chunks():
        for t in tokens:
            sent[0] += 1
            yield NS(usage=None, choices=[NS(delta=NS(content=t, tool_calls=None))])
        yield NS(usage=NS(prompt_tokens=5, completion_tokens=6), choices=[])

    content, calls = engine._model_round(_fake_openai(chunks), "m", [], [], 7, Speech(), {}, True)
    assert content == "Certainly, sir. All systems are nominal." and calls == []
    assert fed_at[0] == ("Certainly", 1)                    # fed as soon as the first token arrived
    deltas = [d["text"] for e, d in events if e == "chat.delta"]
    assert "".join(deltas) == content


def test_engine_tool_round_not_spoken(monkeypatch, events):
    from types import SimpleNamespace as NS
    from core.intelligence import engine
    fed = []

    class Speech:
        def feed(self, t): fed.append(t)
        def reset(self): fed.append("<reset>")

    tc = NS(index=0, id="call1", function=NS(name="system_status", arguments="{}"))
    chunks = lambda: [NS(usage=None, choices=[NS(delta=NS(content=None, tool_calls=[tc]))])]
    content, calls = engine._model_round(_fake_openai(chunks), "m", [], [], 7, Speech(), {}, True)
    assert calls == [{"id": "call1", "name": "system_status", "arguments": "{}"}]
    assert fed == ["<reset>"]


def test_segments_grow_gradually_so_audio_never_waits():
    """No segment is much longer than the one before it (a long chunk after a short one leaves a pause)."""
    text = ("Hello, sir. A refrigerator works by moving heat out of the insulated box, rather than by adding cold, "
            "using a refrigerant that evaporates inside the coils at low pressure, absorbing heat from the food, and "
            "then condenses again in the coils at the back where that heat is released into the kitchen air. "
            "The compressor keeps the cycle going.")
    segs = split_all(text)
    assert norm(" ".join(segs)) == norm(text)
    for a, b in zip(segs, segs[1:]):
        assert len(b) <= max(streaming.FIRST_MAX, int(len(a) * streaming.GROWTH)) + 12, (a, b)
