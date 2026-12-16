"""Mem0 module: shutdown() closes the underlying Qdrant client(s) before interpreter teardown."""
from modules.mem0_memory import Mem0


class FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeStore:
    def __init__(self):
        self.client = FakeClient()


class FakeMemory:
    def __init__(self):
        self.vector_store = FakeStore()
        self._telemetry_vector_store = FakeStore()
        self.closed = False

    def close(self):
        self.closed = True


def test_shutdown_closes_both_qdrant_clients_and_clears_cache():
    m = Mem0()
    fake = FakeMemory()
    m._mem, m._sig = fake, ("x",)
    m.shutdown()
    assert fake.vector_store.client.closed and fake._telemetry_vector_store.client.closed and fake.closed
    assert m._mem is None and m._sig is None


def test_shutdown_is_a_no_op_when_never_connected():
    m = Mem0()
    m._mem, m._sig = None, None
    m.shutdown()  # must not raise
    assert m._mem is None


def test_shutdown_tolerates_a_client_that_fails_to_close():
    m = Mem0()
    fake = FakeMemory()
    fake.vector_store.client.close = lambda: (_ for _ in ()).throw(RuntimeError("already gone"))
    m._mem, m._sig = fake, ("x",)
    m.shutdown()  # must not raise even though one close() fails
    assert fake._telemetry_vector_store.client.closed and fake.closed


def test_shutdown_gives_up_quickly_if_a_health_check_is_mid_flight(monkeypatch):
    """Regression: shutdown() used to block forever on a lock a background health check holds while
    Qdrant initialises (slow on this hardware), which once delayed service shutdown into a systemd
    SIGKILL. It must give up well within systemd's stop timeout instead of blocking indefinitely."""
    import time
    m = Mem0()
    fake = FakeMemory()
    m._mem, m._sig = fake, ("x",)
    m._lock.acquire()  # simulate a background health check holding the lock
    try:
        start = time.monotonic()
        m.shutdown()  # must not raise and must not hang
        assert time.monotonic() - start < 5
    finally:
        m._lock.release()
    # the lock was held throughout, so shutdown must have backed off without touching _mem
    assert m._mem is fake and not fake.closed
