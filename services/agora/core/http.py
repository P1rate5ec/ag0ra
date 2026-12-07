"""HTTP hardening middleware: request ids + access log (no bodies), security headers, CORS from settings,
and a per-IP rate limit for unauthenticated requests (in-process; put a shared limiter at the proxy for >1 replica).

Log hygiene (OPSEC P1-2): logs never say who looked at whom. `RedactingLogFilter` (installed on the app's and
uvicorn's loggers and handlers) drops client IPs, query strings, and replaces id path segments with `{id}`."""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import Settings

log = logging.getLogger("agora.http")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}
# Explicit upload routes that may exceed the default body limit (method POST/PUT, regex on the path).
UPLOAD_PATH_PATTERNS = (re.compile(r"^/v1/publishing/manuscripts/[^/]+/figures$"),)
_EXEMPT = ("/docs", "/redoc", "/openapi.json")

# ---- log redaction ---------------------------------------------------------------------------------------------
# Ids are uuid4 hex (agora.core.ids.new_id), optionally "<prefix>_", or dashed UUIDs (Keycloak subs, external ids).
_ID_SEGMENT = re.compile(r"^(?:[A-Za-z]{1,16}_)?(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})$")
_ID_ANYWHERE = re.compile(r"(?<![0-9A-Za-z])(?:[A-Za-z]{1,16}_)?(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}"
                          r"-[0-9a-fA-F]{12})(?![0-9A-Za-z])")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?![\d.])")
_IPV6 = re.compile(r"(?<![0-9A-Za-z:])(?:(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}"
                   r"|(?:[0-9a-fA-F]{1,4}:){0,6}[0-9a-fA-F]{0,4}::(?:[0-9a-fA-F]{1,4}:){0,6}[0-9a-fA-F]{0,4})(?![0-9A-Za-z:])")
_PATHISH = re.compile(r"/[^\s\"']*")


def redact_path(path: str) -> str:
    """'/v1/profile/<uuid>?x=1' -> '/v1/profile/{id}': no query string, id segments replaced."""
    path = path.split("?", 1)[0]
    return "/".join("{id}" if _ID_SEGMENT.match(seg) else seg for seg in path.split("/"))


def redact_text(text: str) -> str:
    """Remove IPs and ids from a free-form log message; paths lose their query strings."""
    text = _PATHISH.sub(lambda m: m.group(0).split("?", 1)[0], text)
    text = _ID_ANYWHERE.sub("{id}", text)
    text = _IPV4.sub("[ip]", text)
    return _IPV6.sub("[ip]", text)


class RedactingLogFilter(logging.Filter):
    """Never drops a record; rewrites it. uvicorn's access records keep their 5-tuple args (its formatter unpacks
    them) with the client address blanked and the path redacted; other records are formatted, then redacted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_agora_redacted", False):
            return True
        try:
            args = record.args
            if record.name == "uvicorn.access" and isinstance(args, tuple) and len(args) == 5:
                record.args = ("-", args[1], redact_path(str(args[2])), args[3], args[4])
            else:
                record.msg, record.args = redact_text(record.getMessage()), ()
            if record.exc_info and not record.exc_text:  # tracebacks can quote ids from exception messages
                record.exc_text = redact_text(logging.Formatter().formatException(record.exc_info))
        except Exception:  # noqa: BLE001 - a bad record must not break logging, but must not leak either
            record.msg, record.args = "[unformattable log record redacted]", ()
        record._agora_redacted = True
        return True


_REDACTOR = RedactingLogFilter()
_REDACTED_LOGGERS = ("agora", "uvicorn", "uvicorn.access", "uvicorn.error", "fastapi")


def install_log_redaction() -> None:
    """Idempotent. Logger-level filters catch records logged on those loggers; handler-level filters (root and
    uvicorn handlers) catch records propagated from any child logger, including other modules' loggers."""
    targets = [logging.getLogger(n) for n in _REDACTED_LOGGERS] + [logging.getLogger()]
    last = logging.lastResort  # used when the root logger has no handler (the default under uvicorn)
    if last is not None and _REDACTOR not in last.filters:
        last.addFilter(_REDACTOR)
    for lg in targets:
        if _REDACTOR not in lg.filters:
            lg.addFilter(_REDACTOR)
        for h in lg.handlers:
            if _REDACTOR not in h.filters:
                h.addFilter(_REDACTOR)


class AnonRateLimiter:
    """Sliding one-minute window per client key."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        if self.per_minute <= 0:
            return True
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


def install_middleware(app: FastAPI, settings: Settings) -> None:
    limiter = AnonRateLimiter(settings.anon_rate_limit_per_minute)
    app.state.anon_limiter = limiter
    install_log_redaction()

    @app.middleware("http")
    async def _hardening(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        if len(rid) > 64 or not rid.replace("-", "").isalnum():
            rid = uuid.uuid4().hex
        start = time.perf_counter()
        if not request.headers.get("authorization") and request.method != "OPTIONS":
            client = request.client.host if request.client else "unknown"
            if not limiter.allow(client):
                resp = JSONResponse(status_code=429, content={"detail": "too many requests"}, headers={"Retry-After": "60"})
                _decorate(resp, rid, request.url.path)
                return resp
        response = await call_next(request)
        _decorate(response, rid, request.url.path)
        # Path only, ids replaced: no query string (may carry tokens), no member ids, no client IP, never bodies.
        log.info("rid=%s %s %s %s %.1fms", rid, request.method, redact_path(request.url.path), response.status_code,
                 (time.perf_counter() - start) * 1000, extra={"_agora_redacted": True})  # keep rid intact
        return response

    app.add_middleware(BodySizeLimitMiddleware, limit=settings.max_body_bytes, upload_limit=settings.upload_max_body_bytes)

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                           allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                           allow_headers=["Authorization", "Content-Type", "X-Request-Id"], expose_headers=["X-Request-Id"])


def _decorate(response, rid: str, path: str) -> None:
    response.headers["X-Request-Id"] = rid
    if not path.startswith(_EXEMPT):
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)


class BodySizeLimitMiddleware:
    """Pure ASGI middleware: 413 when a request body exceeds the limit, by Content-Length up front and by counting
    bytes for chunked/streamed bodies. Upload routes in UPLOAD_PATH_PATTERNS get `upload_limit`."""

    def __init__(self, app, limit: int, upload_limit: int) -> None:
        self.app, self.limit, self.upload_limit = app, limit, upload_limit

    def _limit_for(self, scope) -> int:
        path = scope.get("path", "")
        if scope.get("method") in ("POST", "PUT") and any(p.match(path) for p in UPLOAD_PATH_PATTERNS):
            return max(self.limit, self.upload_limit)
        return self.limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.limit <= 0:
            return await self.app(scope, receive, send)
        limit = self._limit_for(scope)
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    return await self._reject(send)
            except ValueError:
                return await self._reject(send, 400)
        seen = 0
        started = rejected = False

        async def counting_receive():
            nonlocal seen, rejected
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit and not rejected:
                    rejected = True
                    if not started:
                        await self._reject(send)
                    return {"type": "http.disconnect"}  # the app stops reading; its late output is dropped
            return msg

        async def tracking_send(msg):
            nonlocal started
            if rejected:
                return
            if msg["type"] == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except Exception:
            if not rejected:
                raise

    @staticmethod
    async def _reject(send, status: int = 413) -> None:
        body = b'{"detail":"request body too large"}' if status == 413 else b'{"detail":"bad content-length"}'
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})
