"""House Exam group-server storage on the workspace storage API (in-memory backend). Live MinIO run:
tests/workspaces/test_live_storage.py::test_live_houseexam_group_server_store."""
from __future__ import annotations

import pytest

from agora.core.groups import create_group
from agora.modules.houseexam import service
from agora.modules.houseexam.models import ExamItem
from agora.modules.houseexam.store import ExamStoreUnavailable, GroupServerStore, get_store
from agora.modules.workspaces import storage as st
from agora.modules.workspaces.models import Workspace
from tests.conftest import auth


@pytest.fixture
def mem():
    s = st.WorkspaceStorage(st.MemoryBackend(), quota_bytes=10_000)
    st.set_storage(s)
    yield s
    st.set_storage(None)


def _ws(db, group_id, user_id, state="active"):
    ws = Workspace(group_id=group_id, created_by=user_id, region="ams", plan="p", template="base",
                   monthly_price_minor=500, state=state)
    db.add(ws)
    db.flush()
    return ws


def test_roundtrip_is_ciphertext_on_the_group_server(db, make_user, mem):
    a = make_user("A")
    g = create_group(db, "Lab", a.id, [])
    ws = _ws(db, g.id, a.id)
    store = get_store("group_server")
    assert isinstance(store, GroupServerStore)
    ref = store.put(db, g.id, {"question": "Capital of France?", "reference": "Paris"})
    assert ref.startswith(f"ws:{ws.id}:houseexam/")
    key = ref.split(":", 2)[2]
    raw = mem.get(ws.id, key)
    assert raw.startswith(b"AGX1") and b"Paris" not in raw
    assert store.get(db, g.id, ref)["reference"] == "Paris"
    store.delete(db, g.id, ref)
    with pytest.raises(LookupError):
        store.get(db, g.id, ref)


def test_other_group_and_tampering_are_refused(db, make_user, mem):
    a, b = make_user("A"), make_user("B")
    g1, g2 = create_group(db, "One", a.id, []), create_group(db, "Two", b.id, [])
    ws1 = _ws(db, g1.id, a.id)
    _ws(db, g2.id, b.id)
    store = GroupServerStore()
    ref = store.put(db, g1.id, {"q": 1})
    with pytest.raises(LookupError):
        store.get(db, g2.id, ref)  # workspace belongs to another group
    key = ref.split(":", 2)[2]
    other_ref = store.put(db, g1.id, {"q": 2})
    mem.put(ws1.id, key, mem.get(ws1.id, other_ref.split(":", 2)[2]))  # swap blobs between items
    with pytest.raises(LookupError):
        store.get(db, g1.id, ref)  # AAD binds the object key
    for bad in ("local:x", "ws:abc:../etc", "ws::houseexam/x"):
        with pytest.raises(LookupError):
            store.get(db, g1.id, bad)


def test_errors_map_to_http(db, make_user, mem):
    from agora.core.errors import BadRequest

    a = make_user("A")
    g = create_group(db, "Lab", a.id, [])
    with pytest.raises(BadRequest):
        GroupServerStore().put(db, g.id, {"q": 1})  # no workspace
    _ws(db, g.id, a.id)
    mem.default_quota = 10
    with pytest.raises(BadRequest):
        GroupServerStore().put(db, g.id, {"q": "x" * 100})

    class Down(st.MemoryBackend):
        def bucket_exists(self, bucket):
            raise st.S3Error("s3 HEAD unreachable: ConnectError")

    st.set_storage(st.WorkspaceStorage(Down()))
    with pytest.raises(ExamStoreUnavailable) as e:
        GroupServerStore().put(db, g.id, {"q": 1})
    assert e.value.status_code == 503


def test_exam_flow_with_group_server_store(db, make_user, client, mem):
    a, b = make_user("A"), make_user("B")
    g = create_group(db, "Lab", a.id, [b.id])
    db.commit()
    body = {"group_id": g.id, "title": "Ours", "store": "group_server"}
    assert client.post("/v1/houseexam/exams", json=body, headers=auth(a)).status_code == 400  # no workspace yet
    ws = _ws(db, g.id, a.id)
    db.commit()
    r = client.post("/v1/houseexam/exams", json=body, headers=auth(a))
    assert r.status_code == 200 and r.json()["store_kind"] == "group_server"
    eid = r.json()["id"]
    r = client.post(f"/v1/houseexam/exams/{eid}/items", json={"question": "2+2?", "reference": "4", "kind": "exact"},
                    headers=auth(b))
    assert r.status_code == 200, r.text
    item = db.get(ExamItem, r.json()["id"])
    assert item.store_ref.startswith(f"ws:{ws.id}:")
    assert len(mem.list(ws.id, "houseexam/")) == 1
    exam = service.get_exam(db, eid, a.id)
    assert service.item_content(db, exam, item)["reference"] == "4"
