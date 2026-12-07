"""CIMD fetch SSRF guard: resolve once and pin the validated IP (no DNS rebinding), block private forms of addresses
(including IPv4-mapped/6to4/NAT64 IPv6), never follow redirects, cap size. Fake resolver + httpx.MockTransport only."""
from __future__ import annotations

import json

import httpx
import pytest

from agora.modules.byoagent import cimd

URL = "https://app.example/oauth/client.json"
DOC = {"client_id": URL, "redirect_uris": ["https://app.example/cb"], "token_endpoint_auth_method": "none"}


@pytest.fixture
def net(monkeypatch):
    """Records what the HTTP layer was asked to connect to; serves DOC unless a test overrides `reply`."""
    monkeypatch.delenv("AGORA_EGRESS_PROXY", raising=False)
    state: dict = {"seen": [], "reply": lambda req: httpx.Response(200, json=DOC), "answers": [["93.184.216.34"]]}

    def resolver(host: str, port: int) -> list[str]:
        state.setdefault("resolved", []).append(host)
        answers = state["answers"]
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def handler(req: httpx.Request) -> httpx.Response:
        state["seen"].append(req)
        return state["reply"](req)

    cimd.set_resolver(resolver)
    cimd.set_transport(httpx.MockTransport(handler))
    yield state
    cimd.set_resolver(None)
    cimd.set_transport(None)


def test_connects_to_the_validated_ip_with_original_host_for_tls(net):
    assert cimd.fetch(URL) == DOC
    req = net["seen"][0]
    assert req.url.host == "93.184.216.34" and req.url.path == "/oauth/client.json"
    assert req.headers["host"] == "app.example" and req.extensions["sni_hostname"] == "app.example"
    assert net["resolved"] == ["app.example"]  # resolved exactly once


def test_dns_rebinding_cannot_reach_private(net):
    net["answers"] = [["93.184.216.34"], ["127.0.0.1"]]  # first public, then private
    assert cimd.fetch(URL) == DOC
    # the HTTP layer only ever saw the validated public IP; the second (private) answer is never used for this fetch
    assert [r.url.host for r in net["seen"]] == ["93.184.216.34"]
    assert cimd.fetch(URL) is None  # next fetch resolves to private: refused before any connection
    assert len(net["seen"]) == 1


@pytest.mark.parametrize("addr", ["127.0.0.1", "10.0.0.5", "172.16.1.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
                                  "0.0.0.0", "224.0.0.1", "240.0.0.1", "::1", "::", "fe80::1", "fc00::1", "fd12::1",
                                  "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254",
                                  "2002:7f00:1::1", "2002:a9fe:a9fe::1", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe",
                                  "2001:0:4136:e378:8000:63bf:3fff:fdd2", "2001:db8::1"])
def test_blocked_addresses(addr):
    assert cimd.ip_allowed(addr) is False


@pytest.mark.parametrize("addr", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8", "2002:808:808::1"])
def test_public_addresses_allowed(addr):
    assert cimd.ip_allowed(addr) is True


def test_mixed_answer_with_one_private_address_is_refused(net):
    net["answers"] = [["93.184.216.34", "::ffff:127.0.0.1"]]
    assert cimd.fetch(URL) is None and net["seen"] == []


def test_ip_literal_hosts(net):
    url = "https://[::ffff:127.0.0.1]/client.json"
    assert cimd._default_fetch(url) is None and net["seen"] == []
    assert cimd._default_fetch("https://10.1.2.3/client.json") is None


def test_redirect_to_private_is_not_followed(net):
    net["reply"] = lambda req: httpx.Response(302, headers={"location": "https://127.0.0.1/meta"})
    assert cimd.fetch(URL) is None
    assert len(net["seen"]) == 1  # no second hop


def test_oversize_body_rejected(net):
    big = json.dumps({**DOC, "pad": "x" * (cimd.MAX_BYTES + 10)}).encode()
    net["reply"] = lambda req: httpx.Response(200, content=big)
    assert cimd.fetch(URL) is None

    def streamed(req: httpx.Request) -> httpx.Response:  # no content-length: cap enforced while reading
        return httpx.Response(200, stream=httpx.ByteStream(big), headers={"transfer-encoding": "chunked"})

    net["reply"] = streamed
    assert cimd.fetch(URL) is None


def test_compressed_body_refused(net):
    net["reply"] = lambda req: httpx.Response(200, content=b"\x1f\x8b", headers={"content-encoding": "gzip"})
    assert cimd.fetch(URL) is None


def test_non_https_port_and_credentials_refused(net):
    for url in ("http://app.example/c.json", "https://app.example:8443/c.json", "https://u:p@app.example/c.json"):
        assert cimd._default_fetch(url) is None
    assert net["seen"] == []


def test_egress_proxy_mode_skips_local_resolution(net, monkeypatch):
    monkeypatch.setenv("AGORA_EGRESS_PROXY", "http://egress.internal:3128")
    assert cimd.fetch(URL) == DOC
    assert net["seen"][0].url.host == "app.example" and "resolved" not in net
    assert cimd._default_fetch("https://127.0.0.1/c.json") is None  # literal private IPs still refused
