import httpx
import pytest

from agora.modules.bots import webhook as w


def _client(ips, handler=None, **kw):
    seen = []

    def h(req):
        seen.append(req)
        return handler(req) if handler else httpx.Response(200, json={"ok": True})

    return w.HttpWebhookClient(resolver=lambda host: ips, transport=httpx.MockTransport(h), **kw), seen


@pytest.mark.parametrize("ip", [
    "100.64.0.1", "100.127.255.254", "192.0.0.5", "198.18.0.1", "198.19.255.1", "240.0.0.1", "255.255.255.255",
    "64:ff9b::808:808", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:100.64.0.1", "169.254.169.254",
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "224.0.0.1", "0.0.0.0", "::1", "fe80::1", "fc00::1",
    "ff02::1", "::"])
def test_blocked_ranges(ip):
    c, seen = _client([ip])
    assert c.post("https://bot.example.com/h", b"{}", {}) is None
    assert seen == []


def test_mixed_resolution_refused():
    c, seen = _client(["93.184.216.34", "10.0.0.5"])
    assert c.post("https://bot.example.com/h", b"{}", {}) is None and seen == []


def test_connects_to_validated_ip_with_host_header():
    c, seen = _client(["93.184.216.34"])
    assert c.post("https://bot.example.com/h?x=1", b"{}", {"X-A": "b"}) == {"ok": True}
    r = seen[0]
    assert r.url.host == "93.184.216.34" and r.headers["host"] == "bot.example.com"
    assert r.extensions["sni_hostname"] == "bot.example.com" and r.url.query == b"x=1"


def test_scheme_and_port_rules():
    c, _ = _client(["93.184.216.34"])
    assert c.post("http://bot.example.com/h", b"{}", {}) is None
    assert c.post("https://bot.example.com:8443/h", b"{}", {}) is None
    c2, seen2 = _client(["93.184.216.34"], allowed_ports=(443, 8443))
    assert c2.post("https://bot.example.com:8443/h", b"{}", {}) == {"ok": True}
    assert seen2[0].headers["host"] == "bot.example.com:8443"


def test_redirect_not_followed():
    c, seen = _client(["93.184.216.34"], lambda r: httpx.Response(302, headers={"location": "https://10.0.0.1/"}))
    assert c.post("https://bot.example.com/h", b"{}", {}) is None
    assert len(seen) == 1


def test_oversized_body_cut_off():
    class Big(httpx.SyncByteStream):
        read = 0

        def __iter__(self):
            for _ in range(1000):
                Big.read += 1000
                yield b" " * 1000

    c, _ = _client(["93.184.216.34"], lambda r: httpx.Response(200, stream=Big()))
    assert c.post("https://bot.example.com/h", b"{}", {}) is None
    assert Big.read < 100_000
