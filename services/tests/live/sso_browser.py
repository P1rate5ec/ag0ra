"""A tiny scripted browser for the live-local harness: follows redirects across Keycloak and the feed engine,
keeps cookies per host the way a browser on localhost does, and maps the feed engine's public https host names
to the harness edge (plain http on 127.0.0.1). Test-only; never used by the app."""
from __future__ import annotations

import html
import re
from urllib.parse import urljoin, urlparse

import httpx


class HarnessBrowser:
    def __init__(self, edge: str, mapped_hosts: tuple[str, ...] = ("localhost", "social.localhost")):
        self.edge = httpx.URL(edge)
        self.mapped = set(mapped_hosts)
        self.jars: dict[str, dict[str, str]] = {}
        self.client = httpx.Client(follow_redirects=False, timeout=30.0)
        self.history: list[str] = []

    def close(self) -> None:
        self.client.close()

    def _real(self, url: str) -> tuple[httpx.URL, dict[str, str]]:
        """The URL actually fetched, plus a Host header when an https name is mapped to the edge."""
        u = httpx.URL(url)
        if u.scheme == "https" and u.host in self.mapped:
            return u.copy_with(scheme=self.edge.scheme, host=self.edge.host, port=self.edge.port), {}
        return u, {}

    def _key(self, url: str) -> str:
        host = urlparse(url).hostname or ""
        return "edge" if host in self.mapped else host  # mapped names are one server: one cookie jar

    def _cookie_header(self, url: str) -> dict[str, str]:
        jar = self.jars.get(self._key(url), {})
        return {"Cookie": "; ".join(f"{k}={v}" for k, v in jar.items())} if jar else {}

    def _keep(self, url: str, resp: httpx.Response) -> None:
        jar = self.jars.setdefault(self._key(url), {})
        for raw in resp.headers.get_list("set-cookie"):
            name, _, rest = raw.partition("=")
            value = rest.split(";", 1)[0]
            if value == "" or "max-age=0" in raw.lower() or "expires=thu, 01 jan 1970" in raw.lower():
                jar.pop(name.strip(), None)
            else:
                jar[name.strip()] = value

    def request(self, method: str, url: str, *, data: dict | None = None, stop_at: str | None = None,
                max_hops: int = 15) -> tuple[str, httpx.Response]:
        """Send, then follow redirects (as GET) until a non-redirect, or until a Location starts with `stop_at`
        (that URL is returned unfetched, with the redirect response). Returns (final url, response)."""
        for _ in range(max_hops):
            real, extra = self._real(url)
            self.history.append(f"{method} {url}")
            resp = self.client.request(method, real, data=data, headers={**self._cookie_header(url), **extra})
            self._keep(url, resp)
            if resp.status_code not in (301, 302, 303, 307, 308):
                return url, resp
            nxt = urljoin(url, resp.headers["location"])
            if stop_at and nxt.startswith(stop_at):
                self.history.append(f"STOP {nxt}")
                return nxt, resp
            url, method, data = nxt, "GET", None
        raise AssertionError("too many redirects: " + " -> ".join(self.history[-max_hops:]))

    def get(self, url: str, **kw) -> tuple[str, httpx.Response]:
        return self.request("GET", url, **kw)

    def post(self, url: str, data: dict, **kw) -> tuple[str, httpx.Response]:
        return self.request("POST", url, data=data, **kw)


def csrf_token(page: str) -> str:
    m = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
    assert m, "no csrf-token meta on the page"
    return html.unescape(m.group(1))


def form(page: str, form_id: str | None = None, action_contains: str | None = None) -> tuple[str, dict[str, str]]:
    """Return (action, hidden fields) of a form found by id or by a substring of its action."""
    for m in re.finditer(r"<form\b([^>]*)>(.*?)</form>", page, re.DOTALL | re.IGNORECASE):
        attrs, body = m.group(1), m.group(2)
        action = html.unescape((re.search(r'action="([^"]*)"', attrs) or [None, ""])[1])
        if form_id and f'id="{form_id}"' not in attrs:
            continue
        if action_contains and action_contains not in action:
            continue
        fields: dict[str, str] = {}
        for inp in re.finditer(r"<input\b([^>]*)>", body, re.IGNORECASE):
            a = inp.group(1)
            name = re.search(r'name="([^"]+)"', a)
            if not name:
                continue
            if 'type="checkbox"' in a and "checked" not in a:
                continue
            val = re.search(r'value="([^"]*)"', a)
            fields[html.unescape(name.group(1))] = html.unescape(val.group(1)) if val else ""
        return action, fields
    raise AssertionError(f"form not found (id={form_id}, action~={action_contains})")
