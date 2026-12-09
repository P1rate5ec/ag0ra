from agora.modules.chat import links


def test_hash_encoding_matches_the_engine():
    # encodeURIComponent, then % -> ".", ( -> .28, ) -> .29, . -> .2E (the engine's encodeHashComponent)
    assert links.encode_hash_component("Soil lab (v2.0)") == "Soil.20lab.20.28v2.2E0.29"
    assert links.encode_hash_component("naïve/topic") == "na.C3.AFve.2Ftopic"


def test_channel_and_dm_narrows():
    assert links.channel_narrow("42") == "#narrow/channel/42"
    assert links.channel_narrow("42", "soil lab", "drafts & notes", "900") == \
        "#narrow/channel/42-soil-lab/topic/drafts.20.26.20notes/near/900"
    assert links.dm_narrow(["1", "10", "11"], "10") == "#narrow/dm/1,11-group"
    assert links.dm_narrow(["1", "10"], "10") == "#narrow/dm/1-dm"
    assert links.dm_narrow(["9", "10"], "10", near="5") == "#narrow/dm/9-dm/near/5"


def test_absolute(monkeypatch):
    monkeypatch.delenv("AGORA_CHAT_PUBLIC_URL", raising=False)
    assert links.absolute("#narrow/channel/1") is None
    monkeypatch.setenv("AGORA_CHAT_PUBLIC_URL", "https://chat.example.org/")
    assert links.absolute("#narrow/channel/1") == "https://chat.example.org/#narrow/channel/1"
