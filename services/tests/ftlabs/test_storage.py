import pytest

from agora.modules.ftlabs.storage import LocalArtifactStore


def test_local_store_roundtrip_and_traversal(tmp_path):
    s = LocalArtifactStore(tmp_path / "art")
    uri = s.put("job1/metrics.json", b"{}")
    assert uri.startswith("file://") and s.get("job1/metrics.json") == b"{}"
    assert s.list("job1") == ["job1/metrics.json"] and s.list("nothing") == []
    assert len(s.sha256("job1/metrics.json")) == 64
    for bad in ("../x", "/etc/passwd", "", "a/../../x"):
        with pytest.raises(ValueError):
            s.put(bad, b"x")
