"""Workspace storage: bucket per workspace, quotas, key checks, presigned URLs, routes (flag), wipe on end.
In-memory backend and mock transports only; the live MinIO run is test_live_storage.py."""
from __future__ import annotations

import httpx
import pytest

from agora.core.events import publish
from agora.core.groups import create_group
from agora.modules.workspaces import storage as st
from agora.modules.workspaces.models import Workspace
from agora.modules.workspaces.s3 import S3Client, S3Error
from tests.conftest import auth


@pytest.fixture
def mem():
    s = st.WorkspaceStorage(st.MemoryBackend(), quota_bytes=100, max_object_bytes=60)
    st.set_storage(s)
    yield s
    st.set_storage(None)


def live_ws(db, group_id: str, user_id: str, state: str = "active") -> Workspace:
    ws = Workspace(group_id=group_id, created_by=user_id, region="ams", plan="p", template="base",
                   monthly_price_minor=500, state=state)
    db.add(ws)
    db.flush()
    return ws


def test_bucket_names_and_keys():
    assert st.bucket_name("AbC-123_x") == "agora-ws-abc123x"
    with pytest.raises(st.StorageError):
        st.bucket_name("---")
    for bad in ("", "/abs", "a/../b", "a//b", "./a", "a\x00b", "a\\b", "x" * 513):
        with pytest.raises(st.StorageError):
            st.check_key(bad)
    assert st.check_key("files/a b/é.txt") == "files/a b/é.txt"


def test_put_get_list_delete_and_isolation(mem):
    mem.put("ws1", "files/a.txt", b"hello")
    assert mem.get("ws1", "files/a.txt") == b"hello"
    assert mem.list("ws1") == [{"key": "files/a.txt", "size": 5}]
    assert mem.list("ws2") == []
    with pytest.raises(st.NotFoundInStorage):
        mem.get("ws2", "files/a.txt")  # another workspace's bucket does not see it
    mem.delete("ws1", "files/a.txt")
    mem.delete("ws-none", "files/a.txt")  # no bucket: no error
    with pytest.raises(st.NotFoundInStorage):
        mem.get("ws1", "files/a.txt")


def test_quota_counts_overwrites_and_presigned_puts(mem):
    mem.put("ws1", "a", b"x" * 50)
    mem.put("ws1", "a", b"x" * 60)  # overwrite replaces, does not add
    assert mem.usage("ws1").used_bytes == 60
    with pytest.raises(st.QuotaExceeded):
        mem.put("ws1", "b", b"x" * 41)
    mem.put("ws1", "b", b"x" * 40)
    assert mem.usage("ws1").as_dict()["free_bytes"] == 0
    with pytest.raises(st.QuotaExceeded):
        mem.presign_put("ws1", "c", 1)
    assert mem.presign_put("ws1", "c", 1, quota_bytes=200).startswith("memory://agora-ws-ws1/c")
    with pytest.raises(st.QuotaExceeded):
        mem.put("ws2", "big", b"x" * 61)  # bigger than a proxied put may be


def test_presign_get_needs_object_and_destroy(mem):
    with pytest.raises(st.NotFoundInStorage):
        mem.presign_get("ws1", "nope")
    mem.put("ws1", "k1", b"1")
    mem.put("ws1", "k2", b"2")
    assert "method=GET" in mem.presign_get("ws1", "k1", 60)
    assert mem.destroy("ws1") == 2 and mem.destroy("ws1") == 0
    assert not mem.backend.bucket_exists("agora-ws-ws1")


def test_get_storage_picks_backend(monkeypatch):
    st.set_storage(None)
    monkeypatch.delenv("AGORA_WORKSPACE_S3_ENDPOINT", raising=False)
    assert st.get_storage().kind == "memory"
    monkeypatch.setenv("AGORA_WORKSPACE_S3_ENDPOINT", "http://s3.test")
    with pytest.raises(st.StorageError):
        st.get_storage()  # credentials required
    monkeypatch.setenv("AGORA_WORKSPACE_S3_ACCESS_KEY", "ak")
    monkeypatch.setenv("AGORA_WORKSPACE_S3_SECRET_KEY", "sk")
    monkeypatch.setenv("AGORA_WORKSPACE_S3_PUBLIC_ENDPOINT", "https://files.example.org")
    s = st.get_storage()
    assert s.kind == "s3" and s.public_backend.presign("GET", "b", "k").startswith("https://files.example.org/b/k?")


# ---- S3 client against a mock transport ---------------------------------------------------------------

def test_s3_client_signs_pages_and_hides_secrets():
    seen = []
    pages = [b"""<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<IsTruncated>true</IsTruncated><NextContinuationToken>t2</NextContinuationToken>
<Contents><Key>a</Key><Size>3</Size><ETag>"e1"</ETag></Contents></ListBucketResult>""",
             b"""<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>
<Contents><Key>b c</Key><Size>4</Size></Contents></ListBucketResult>"""]

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.method == "GET" and req.url.params.get("list-type") == "2":
            return httpx.Response(200, content=pages[1 if req.url.params.get("continuation-token") else 0])
        if req.method == "PUT" and req.url.path == "/bkt/x":
            return httpx.Response(403, content=b"<Error><Code>SignatureDoesNotMatch</Code><Message>m</Message></Error>")
        return httpx.Response(200, headers={"etag": '"abc"'})

    c = S3Client("http://s3.test:9000", "AKID", "TOPSECRET", transport=httpx.MockTransport(handler))
    objs = c.list_objects("bkt")
    assert [(o.key, o.size, o.etag) for o in objs] == [("a", 3, "e1"), ("b c", 4, "")]
    auth_h = seen[0].headers["authorization"]
    assert auth_h.startswith("AWS4-HMAC-SHA256 Credential=AKID/") and "/us-east-1/s3/aws4_request" in auth_h
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date" in auth_h and "TOPSECRET" not in auth_h
    assert c.put_object("bkt", "dir/file 1.txt", b"hi") == "abc"
    assert seen[-1].url.raw_path == b"/bkt/dir/file%201.txt"
    with pytest.raises(S3Error) as e:
        c.put_object("bkt", "x", b"1")
    assert e.value.code == "SignatureDoesNotMatch" and e.value.status == 403 and "TOPSECRET" not in str(e.value)
    url = c.presign("PUT", "bkt", "k", 60, headers={"content-length": "5"})
    assert "X-Amz-SignedHeaders=content-length%3Bhost" in url and "X-Amz-Expires=60" in url
    with pytest.raises(ValueError):
        c.presign("GET", "bkt", "k", 0)
    with pytest.raises(S3Error):
        c.create_bucket("Bad_Bucket")


# ---- routes ------------------------------------------------------------------------------------------

def test_routes_flag_off_by_default(db, make_user, client, mem, monkeypatch):
    monkeypatch.delenv("AGORA_FLAG_WORKSPACE_STORAGE", raising=False)
    a = make_user("A")
    g = create_group(db, "Lab", a.id, [])
    ws = live_ws(db, g.id, a.id)
    db.commit()
    assert client.get(f"/v1/workspaces/{ws.id}/storage", headers=auth(a)).status_code == 404


def test_routes_presign_quota_membership(db, make_user, client, mem, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_WORKSPACE_STORAGE", "1")
    a, b, out = make_user("A"), make_user("B"), make_user("Out")
    g = create_group(db, "Lab", a.id, [b.id])
    ws = live_ws(db, g.id, a.id)
    db.commit()
    base = f"/v1/workspaces/{ws.id}/storage"
    r = client.post(f"{base}/upload-url", json={"key": "notes/a.txt", "size": 10}, headers=auth(b))
    assert r.status_code == 200 and r.json()["headers"] == {"Content-Length": "10"}
    assert "/files/notes/a.txt" in r.json()["url"]  # member files live under files/
    assert client.post(f"{base}/upload-url", json={"key": "x", "size": 101}, headers=auth(b)).status_code == 413
    assert client.post(f"{base}/upload-url", json={"key": "../x", "size": 1}, headers=auth(b)).status_code == 400
    mem.put(ws.id, "files/notes/a.txt", b"0123456789")
    mem.put(ws.id, "houseexam/secret.bin", b"zz")
    listing = client.get(f"{base}/objects", headers=auth(b)).json()["objects"]
    assert listing == [{"key": "notes/a.txt", "size": 10}]  # Agora-internal prefixes are not listed
    assert client.get(base, headers=auth(b)).json()["used_bytes"] == 12
    assert client.post(f"{base}/download-url", json={"key": "notes/a.txt"}, headers=auth(b)).status_code == 200
    assert client.post(f"{base}/download-url", json={"key": "nope"}, headers=auth(b)).status_code == 404
    assert client.get(base, headers=auth(out)).status_code == 403
    assert client.delete(f"{base}/objects", params={"key": "notes/a.txt"}, headers=auth(b)).status_code == 403
    assert client.delete(f"{base}/objects", params={"key": "notes/a.txt"}, headers=auth(a)).status_code == 200
    assert mem.list(ws.id, "files/") == []


def test_ended_workspace_storage_is_wiped(db, make_user, mem):
    a = make_user("A")
    g = create_group(db, "Lab", a.id, [])
    ws = live_ws(db, g.id, a.id)
    mem.put(ws.id, "files/a", b"1")
    publish(db, "workspaces.state_changed", {"workspace_id": ws.id, "group_id": g.id, "from": "active", "to": "paused"})
    assert mem.list(ws.id) != []
    publish(db, "workspaces.state_changed", {"workspace_id": ws.id, "group_id": g.id, "from": "active", "to": "ended"})
    assert mem.list(ws.id) == []
