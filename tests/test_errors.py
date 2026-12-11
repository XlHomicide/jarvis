"""core/errors.py – structured explanations for failed operations, jobs and downloads."""
from core.errors import explain, explain_dict


def test_permission_denied():
    e = explain("PermissionError: [Errno 13] Permission denied: '/etc/shadow'")
    assert e.likely_cause and "permission" in e.likely_cause.lower()
    assert e.retry_safe is False


def test_missing_module():
    e = explain("ModuleNotFoundError: No module named 'frobnicate'")
    assert e.likely_cause and "package" in e.likely_cause.lower()
    assert e.retry_safe is True


def test_checksum_mismatch():
    e = explain("Checksum mismatch: expected abc123…, got def456… – file removed.")
    assert "checksum" in e.likely_cause.lower()
    assert e.retry_safe is True


def test_unknown_error_has_no_fabricated_cause():
    e = explain("some totally novel error the classifier has never seen before xyz123")
    assert e.likely_cause is None
    assert e.suggestion is None
    assert e.retry_safe is None
    assert e.raw  # the real text is still preserved


def test_empty_error():
    e = explain(None)
    assert e.raw == "" and e.likely_cause is None


def test_explain_dict_shape():
    d = explain_dict("Connection refused")
    assert set(d) == {"raw", "likely_cause", "suggestion", "retry_safe"}
    assert d["likely_cause"]
