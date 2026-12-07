"""Reads every message in the harness mailpit and fails on any engine name a member could see: From display name,
subject, text part, the text and image alt/src of the HTML part. Prints one line per message. Exit code = failures."""
from __future__ import annotations

import html
import json
import os
import re
import sys
import urllib.request

MP = os.environ.get("MP", "http://localhost:58025")
NAME = re.compile(r"zulip|mastodon", re.I)
# Known and accepted, each with the reason (also in README.md / docs/DEFECTS.md). Matched on (part, subject).
KNOWN = [
    ("from", re.compile(r"^Notification of account deactivation"),
     "chat engine hard-codes the sender name 'Zulip' when no sender is passed; only sent when an admin deactivates a "
     "user WITH a notice, which Agora's bridge never does"),
]


def get(path: str) -> dict:
    with urllib.request.urlopen(MP + path, timeout=30) as r:
        return json.loads(r.read())


def visible_html(h: str) -> tuple[str, list[str]]:
    imgs = re.findall(r"<img\b[^>]*>", h, re.I)
    attrs = [m for i in imgs for m in re.findall(r'(?:alt|src)="([^"]*)"', i)]
    body = re.sub(r"(?is)<(style|script|head)\b.*?</\1>", " ", h)
    title = re.findall(r"(?is)<title>(.*?)</title>", h)
    body = html.unescape(re.sub(r"<[^>]+>", " ", body))
    return " ".join([*title, body]), attrs


failed = 0
msgs = get("/api/v1/messages?limit=500")["messages"]
for m in sorted(msgs, key=lambda x: x["Created"]):
    if m["From"]["Address"] == "admin@localhost":  # the chat engine's error reports to its server admin, not members
        print(f"skip (server-admin report) {m['Subject']}")
        continue
    full = get(f"/api/v1/message/{m['ID']}")
    text_html, img_attrs = visible_html(full.get("HTML") or "")
    parts = {"from": full["From"]["Name"], "subject": full["Subject"], "text": full.get("Text") or "",
             "html": text_html, "img": " ".join(img_attrs)}
    hits, known = [], []
    for where, val in parts.items():
        for mm in NAME.finditer(val):
            why = next((w for part, subj, w in KNOWN if part == where and subj.search(full["Subject"])), None)
            (known if why else hits).append(f"{where}: ...{val[max(0, mm.start() - 50):mm.end() + 30]!r}..."
                                            + (f" (known: {why})" if why else ""))
    to = ",".join(t["Address"] for t in full["To"])
    print(f"{'FAIL' if hits else 'KNOWN' if known else 'PASS'} [{full['From']['Name']} <{full['From']['Address']}>] -> {to}: {full['Subject']}")
    for h in (hits + known)[:8]:
        print(f"     {h}")
    failed += bool(hits)
print(f"{len(msgs)} messages captured, {failed} name an engine")
sys.exit(failed)
