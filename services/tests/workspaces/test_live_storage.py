"""LIVE: workspace storage and House Exam group-server storage against a real MinIO (S3-compatible) server.

Skipped unless `AGORA_LIVE_WS_S3_ENDPOINT` is set; `scripts/live_workspaces.sh` starts a throwaway MinIO
(infra/live-local/workspaces.yml) and sets AGORA_LIVE_WS_S3_ENDPOINT / _ACCESS_KEY / _SECRET_KEY.
"""
from __future__ import annotations

import os
import uuid

import httpx
import pytest

from agora.core.groups import create_group
from agora.modules.houseexam.store import GroupServerStore
from agora.modules.workspaces import storage as st
from agora.modules.workspaces.models import Workspace
from agora.modules.workspaces.s3 import S3Client, S3Error

ENDPOINT = os.environ.get("AGORA_LIVE_WS_S3_ENDPOINT", "")
pytestmark = pytest.mark.skipif(not ENDPOINT, reason="live MinIO not configured (scripts/live_workspaces.sh)")


def _client(secret: str | None = None) -> S3Client:
    return S3Client(ENDPOINT, os.environ["AGORA_LIVE_WS_S3_ACCESS_KEY"],
                    secret or os.environ["AGORA_LIVE_WS_S3_SECRET_KEY"])


@pytest.fixture
def live():
    s = st.WorkspaceStorage(_client(), quota_bytes=64 * 1024, max_object_bytes=32 * 1024)
    st.set_storage(s)
    ids: list[str] = []
    yield s, ids
    for wid in ids:
        s.destroy(wid)
    st.set_storage(None)


def test_live_bucket_per_workspace_quota_and_presign(live):
    s, ids = live
    w1, w2 = f"live{uuid.uuid4().hex[:10]}", f"live{uuid.uuid4().hex[:10]}"
    ids += [w1, w2]
    s.put(w1, "files/dir with space/é.txt", b"hello minio", "text/plain")
    assert s.get(w1, "files/dir with space/é.txt") == b"hello minio"
    assert s.list(w1) == [{"key": "files/dir with space/é.txt", "size": 11}]
    with pytest.raises(st.NotFoundInStorage):
        s.get(w2, "files/dir with space/é.txt")  # separate bucket
    assert _client().bucket_exists(st.bucket_name(w1)) and not _client().bucket_exists(st.bucket_name(w2))

    # a handful of objects proves ListObjectsV2 XML parsing against the real server (paging: mock test)
    for i in range(5):
        s.put(w1, f"files/p/{i}", b"x" * 100)
    assert len(s.list(w1, "files/p/")) == 5 and s.usage(w1).used_bytes == 511

    # quota: proxied puts and presigned puts are refused once the bucket would exceed it
    s.put(w1, "files/big1", b"x" * 32 * 1024)
    with pytest.raises(st.QuotaExceeded):
        s.put(w1, "files/big2", b"x" * 32 * 1024)
    with pytest.raises(st.QuotaExceeded):
        s.presign_put(w1, "files/big3", 40 * 1024)

    # presigned GET straight from MinIO (no Agora in the path)
    url = s.presign_get(w1, "files/dir with space/é.txt", 60)
    r = httpx.get(url)
    assert r.status_code == 200 and r.content == b"hello minio"
    # presigned PUT: exact size works, any other size is refused by MinIO (content-length is signed)
    url = s.presign_put(w1, "files/up.bin", 5, 60)
    assert httpx.put(url, content=b"12345").status_code == 200
    assert httpx.put(url, content=b"123456").status_code == 403
    assert s.get(w1, "files/up.bin") == b"12345"
    # a tampered URL (other key, same signature) is refused
    get_url = s.presign_get(w1, "files/up.bin", 60)
    assert httpx.get(get_url.replace("files/up.bin", "files/big1")).status_code == 403
    assert httpx.put(get_url, content=b"x").status_code == 403  # a GET URL cannot upload

    assert s.destroy(w1) == 8
    assert not _client().bucket_exists(st.bucket_name(w1))


def test_live_wrong_credentials_fail_cleanly():
    with pytest.raises(S3Error) as e:
        _client(secret="definitely-wrong").bucket_exists("agora-ws-anything")
    assert e.value.status == 403 and "definitely-wrong" not in str(e.value)


def test_live_houseexam_group_server_store(db, make_user, live):
    _s, ids = live
    a = make_user("A")
    g = create_group(db, "Lab", a.id, [])
    ws = Workspace(group_id=g.id, created_by=a.id, region="ams", plan="p", template="base",
                   monthly_price_minor=500, state="active")
    db.add(ws)
    db.flush()
    ids.append(ws.id)
    store = GroupServerStore()
    ref = store.put(db, g.id, {"question": "Boiling point of water at sea level in C?", "reference": "100"})
    key = ref.split(":", 2)[2]
    raw = _client().get_object(st.bucket_name(ws.id), key)  # what the storage server holds
    assert raw.startswith(b"AGX1") and b"Boiling" not in raw and b"reference" not in raw
    assert store.get(db, g.id, ref)["reference"] == "100"
    store.delete(db, g.id, ref)
    with pytest.raises(LookupError):
        store.get(db, g.id, ref)
