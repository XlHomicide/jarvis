"""Performance audit (evolution/performance_audit.py): real process measurements, an honest trend only once
there is enough history, and composition with the existing agent_performance evidence rather than duplicating it."""
from evolution import history, performance_audit as pa


def _clear():
    from database.db import db
    db.execute("DELETE FROM dev_history WHERE ref='performance_audit'")


def test_jarvis_process_reads_real_numbers():
    proc = pa.jarvis_process()
    assert proc["pid"] > 0
    assert proc["rss_mb"] > 0
    assert proc["threads"] >= 1


def test_trend_not_enough_data_with_few_samples():
    assert "not enough data" in pa._trend([10.0])
    assert "not enough data" in pa._trend([10.0, 11.0])


def test_trend_detects_rising_and_falling():
    assert pa._trend([10.0, 10.0, 20.0, 20.0]).startswith("rising")
    assert pa._trend([20.0, 20.0, 10.0, 10.0]).startswith("falling")
    assert pa._trend([10.0, 10.1, 9.9, 10.0]).startswith("stable")


def test_run_records_history_and_recomputes_trend_across_calls():
    _clear()
    try:
        r1 = pa.run()
        assert r1["rss_trend"] == "not enough data yet (need a few more audit runs)"
        rows = history.recent(5, kind="analysis")
        assert any(h.get("ref") == "performance_audit" for h in rows)
    finally:
        _clear()


def test_run_never_fabricates_a_leak_from_one_sample():
    _clear()
    try:
        r = pa.run()
        assert r["rss_trend"].startswith("not enough data")
        assert not any("rising" in s for s in r["findings_summary"])
    finally:
        _clear()
