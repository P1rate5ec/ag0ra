import logging

from agora.core.http import RedactingLogFilter, install_log_redaction, redact_path, redact_text

UID = "3f2b9c0e8d7a4b1c9e6f5a4d3c2b1a09"


def _rec(name: str, msg: str, args) -> logging.LogRecord:
    return logging.LogRecord(name, logging.INFO, __file__, 1, msg, args, None)


def test_redact_path_replaces_ids_and_query():
    assert redact_path(f"/v1/profile/{UID}") == "/v1/profile/{id}"
    assert redact_path(f"/v1/vault/keys/usr_{UID}?token=abc") == "/v1/vault/keys/{id}"
    assert redact_path(f"/v1/assists/user/{UID}") == "/v1/assists/user/{id}"
    assert redact_path("/v1/groups/3f2b9c0e-8d7a-4b1c-9e6f-5a4d3c2b1a09/members") == "/v1/groups/{id}/members"
    assert redact_path("/v1/moderation/policy") == "/v1/moderation/policy"


def test_redact_text_ips_and_ids():
    out = redact_text(f"client 203.0.113.7:5123 and 2001:db8::1 fetched /v1/profile/{UID}?q=secret at 12:30:45")
    assert "203.0.113" not in out and "2001:db8" not in out and UID not in out and "secret" not in out
    assert "12:30:45" in out and "/v1/profile/{id}" in out


def test_uvicorn_access_record_keeps_shape():
    rec = _rec("uvicorn.access", '%s - "%s %s HTTP/%s" %d', ("198.51.100.4:4431", "GET", f"/v1/profile/{UID}?x=1", "1.1", 200))
    assert RedactingLogFilter().filter(rec)
    assert rec.args == ("-", "GET", "/v1/profile/{id}", "1.1", 200)
    assert rec.getMessage() == '- - "GET /v1/profile/{id} HTTP/1.1" 200'


def test_other_records_redacted_through_root_handler(caplog):
    install_log_redaction()
    caplog.handler.addFilter(RedactingLogFilter())  # caplog's handler is attached after install
    logging.getLogger("agora.modules.something").warning("user %s from %s", UID, "192.0.2.10")
    text = caplog.text
    assert UID not in text and "192.0.2.10" not in text and "{id}" in text and "[ip]" in text


def test_app_access_log_redacted(client, make_user, caplog):
    u = make_user("U")
    with caplog.at_level(logging.INFO, logger="agora.http"):
        client.get(f"/v1/profile/{u.id}?token=zzz", headers={"Authorization": f"Bearer dev:{u.id}", "x-request-id": "abc123"})
    lines = [r.getMessage() for r in caplog.records if r.name == "agora.http"]
    assert lines and all(u.id not in line and "zzz" not in line and "testclient" not in line for line in lines)
    assert any("/v1/profile/{id}" in line and "rid=abc123" in line for line in lines)


def test_installed_on_uvicorn_loggers():
    install_log_redaction()
    install_log_redaction()  # idempotent
    for name in ("uvicorn.access", "agora"):
        filters = logging.getLogger(name).filters
        assert sum(isinstance(f, RedactingLogFilter) for f in filters) == 1


def test_last_resort_and_tracebacks_redacted():
    install_log_redaction()
    assert any(isinstance(f, RedactingLogFilter) for f in logging.lastResort.filters)
    try:
        raise ValueError(f"no profile for {UID} from 10.1.2.3")
    except ValueError:
        import sys

        rec = logging.LogRecord("agora.x", logging.ERROR, __file__, 1, "boom", (), sys.exc_info())
    RedactingLogFilter().filter(rec)
    out = logging.Formatter().format(rec)
    assert "ValueError" in out and UID not in out and "10.1.2.3" not in out
