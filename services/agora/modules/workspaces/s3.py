"""Minimal S3-compatible client (AWS Signature Version 4 over httpx). No boto3 dependency.

Covers what workspace storage needs: create/delete/head bucket, put/get/head/delete object, list objects (v2, paged),
and presigned GET/PUT URLs. Path-style addressing (`<endpoint>/<bucket>/<key>`), which MinIO and most self-hosted
S3 servers use. Verified live against MinIO (RELEASE 2025-05-24) by `tests/workspaces/test_live_storage.py`.
Errors never include credentials, signatures or bodies.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_NS = re.compile(r"^\{[^}]*\}")
BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


class S3Error(RuntimeError):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status, self.code = status, code


@dataclass
class S3Object:
    key: str
    size: int
    etag: str = ""


def _uri_encode(s: str, keep_slash: bool) -> str:
    return quote(s, safe="-_.~/" if keep_slash else "-_.~")


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


class S3Client:
    def __init__(self, endpoint: str, access_key: str, secret_key: str, region: str = "us-east-1",
                 transport: httpx.BaseTransport | None = None, timeout: float = 30.0):
        self.endpoint = endpoint.rstrip("/")
        self.host = httpx.URL(self.endpoint).netloc.decode()
        self._ak, self._sk, self.region = access_key, secret_key, region
        self.client = httpx.Client(transport=transport, timeout=timeout)

    # ---- signing -------------------------------------------------------------------------------------------

    def _scope(self, now: datetime) -> tuple[str, str, str]:
        date = now.strftime("%Y%m%d")
        return date, now.strftime("%Y%m%dT%H%M%SZ"), f"{date}/{self.region}/s3/aws4_request"

    def _signature(self, date: str, string_to_sign: str) -> str:
        k = _hmac(_hmac(_hmac(_hmac(("AWS4" + self._sk).encode(), date), self.region), "s3"), "aws4_request")
        return hmac.new(k, string_to_sign.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _canonical_query(params: dict[str, str]) -> str:
        return "&".join(f"{_uri_encode(k, False)}={_uri_encode(str(v), False)}" for k, v in sorted(params.items()))

    def _path(self, bucket: str, key: str = "") -> str:
        return "/" + bucket + ("/" + _uri_encode(key, True) if key else "")

    def _signed_request(self, method: str, bucket: str, key: str = "", params: dict[str, str] | None = None,
                        body: bytes = b"", headers: dict[str, str] | None = None) -> httpx.Response:
        params = params or {}
        now = datetime.now(UTC)
        date, amz_date, scope = self._scope(now)
        payload_hash = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
        hdrs = {"host": self.host, "x-amz-date": amz_date, "x-amz-content-sha256": payload_hash,
                **{k.lower(): v for k, v in (headers or {}).items()}}
        signed = sorted(hdrs)
        path = self._path(bucket, key)
        query = self._canonical_query(params)
        canonical = "\n".join([method, path, query, "".join(f"{h}:{str(hdrs[h]).strip()}\n" for h in signed),
                               ";".join(signed), payload_hash])
        sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        hdrs["authorization"] = (f"AWS4-HMAC-SHA256 Credential={self._ak}/{scope}, SignedHeaders={';'.join(signed)}, "
                                 f"Signature={self._signature(date, sts)}")
        url = self.endpoint + path + (f"?{query}" if query else "")
        try:
            return self.client.request(method, url, content=body or None, headers=hdrs)
        except httpx.HTTPError as exc:
            raise S3Error(f"s3 {method} unreachable: {type(exc).__name__}") from None

    def _check(self, r: httpx.Response, what: str, ok: tuple[int, ...] = (200,)) -> httpx.Response:
        if r.status_code in ok:
            return r
        code = ""
        if r.content and r.content.lstrip().startswith(b"<"):
            try:
                el = ET.fromstring(r.content).find("Code")
                code = el.text or "" if el is not None else ""
            except ET.ParseError:
                pass
        raise S3Error(f"s3 {what} -> {r.status_code} {code}".strip(), r.status_code, code)

    def presign(self, method: str, bucket: str, key: str, expires: int = 900,
                headers: dict[str, str] | None = None) -> str:
        """Presigned URL (query-string SigV4). Extra `headers` (e.g. content-length) are signed and must be sent as is."""
        if not 1 <= expires <= 604800:
            raise ValueError("expires must be 1..604800 seconds")
        now = datetime.now(UTC)
        date, amz_date, scope = self._scope(now)
        hdrs = {"host": self.host, **{k.lower(): str(v) for k, v in (headers or {}).items()}}
        signed = sorted(hdrs)
        params = {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{self._ak}/{scope}",
                  "X-Amz-Date": amz_date, "X-Amz-Expires": str(expires), "X-Amz-SignedHeaders": ";".join(signed)}
        path = self._path(bucket, key)
        query = self._canonical_query(params)
        canonical = "\n".join([method, path, query, "".join(f"{h}:{hdrs[h].strip()}\n" for h in signed),
                               ";".join(signed), "UNSIGNED-PAYLOAD"])
        sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        return f"{self.endpoint}{path}?{query}&X-Amz-Signature={self._signature(date, sts)}"

    # ---- buckets -------------------------------------------------------------------------------------------

    def bucket_exists(self, bucket: str) -> bool:
        r = self._signed_request("HEAD", bucket)
        if r.status_code == 404:
            return False
        self._check(r, "head bucket")
        return True

    def create_bucket(self, bucket: str) -> None:
        if not BUCKET_RE.match(bucket):
            raise S3Error("bad bucket name")
        r = self._signed_request("PUT", bucket)
        if r.status_code == 409:  # BucketAlreadyOwnedByYou / BucketAlreadyExists
            self._check(r, "create bucket", ok=(409,))
            return
        self._check(r, "create bucket")

    def delete_bucket(self, bucket: str) -> None:
        self._check(self._signed_request("DELETE", bucket), "delete bucket", ok=(204, 404))

    # ---- objects -------------------------------------------------------------------------------------------

    def put_object(self, bucket: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        r = self._check(self._signed_request("PUT", bucket, key, body=data, headers={"content-type": content_type}),
                        "put object")
        return r.headers.get("etag", "").strip('"')

    def get_object(self, bucket: str, key: str) -> bytes:
        r = self._signed_request("GET", bucket, key)
        if r.status_code == 404:
            raise S3Error("s3 get object -> 404", 404, "NoSuchKey")
        return self._check(r, "get object").content

    def head_object(self, bucket: str, key: str) -> S3Object | None:
        r = self._signed_request("HEAD", bucket, key)
        if r.status_code == 404:
            return None
        self._check(r, "head object")
        return S3Object(key, int(r.headers.get("content-length", "0")), r.headers.get("etag", "").strip('"'))

    def delete_object(self, bucket: str, key: str) -> None:
        self._check(self._signed_request("DELETE", bucket, key), "delete object", ok=(200, 204, 404))

    def list_objects(self, bucket: str, prefix: str = "", max_pages: int = 1000) -> list[S3Object]:
        out: list[S3Object] = []
        token = ""
        for _ in range(max_pages):
            params = {"list-type": "2", "prefix": prefix, **({"continuation-token": token} if token else {})}
            root = ET.fromstring(self._check(self._signed_request("GET", bucket, params=params), "list objects").content)
            for el in root:
                if _NS.sub("", el.tag) != "Contents":
                    continue
                f = {_NS.sub("", c.tag): (c.text or "") for c in el}
                out.append(S3Object(f.get("Key", ""), int(f.get("Size") or 0), f.get("ETag", "").strip('"')))
            fields = {_NS.sub("", c.tag): (c.text or "") for c in root if len(c) == 0}
            token = fields.get("NextContinuationToken", "")
            if fields.get("IsTruncated") != "true" or not token:
                break
        return out
