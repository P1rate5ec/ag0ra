"""Idempotent chat-engine (Zulip) branding through its own REST admin API, as an organization owner.
Env: ZULIP_URL, ZULIP_HOST (Host header), ZULIP_EMAIL, ZULIP_API_KEY, ASSETS (folder with wordmark-{day,night}.png).
Sets: organization logo (day + night) to the plain-text "Agora" wordmark, organization settings that stop engine mail
members do not need, new-member defaults (no login/digest/marketing mails), and renames channels/topics that carry the
engine's name (the engine creates a channel and topics named after itself with every new organization).
Nothing here edits the engine; every call is a documented endpoint (https://zulip.com/api/)."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import uuid

URL = os.environ.get("ZULIP_URL", "http://localhost:58100").rstrip("/")
HOST = os.environ.get("ZULIP_HOST", "")
AUTH = base64.b64encode(f"{os.environ['ZULIP_EMAIL']}:{os.environ['ZULIP_API_KEY']}".encode()).decode()
ASSETS = os.environ.get("ASSETS", os.path.join(os.path.dirname(__file__), "..", "assets"))
NAME = re.compile(r"\bZulip\b", re.I)


def call(method: str, path: str, data: dict | None = None, files: dict | None = None) -> dict:
    headers = {"Authorization": f"Basic {AUTH}"}
    if HOST:
        headers["Host"] = HOST
    body = None
    if files:
        boundary = uuid.uuid4().hex
        parts = []
        for k, (fname, blob) in files.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                         f"Content-Type: image/png\r\n\r\n".encode() + blob + b"\r\n")
        for k, v in (data or {}).items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif data is not None and method == "GET":
        path += "?" + urllib.parse.urlencode(data)
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(URL + path, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        out = json.loads(e.read() or b"{}")
        out.setdefault("result", "error")
        return out


def ok(label: str, r: dict) -> None:
    # "nothing to do" answers (same value already set) count as success: the script is idempotent.
    good = r.get("result") == "success" or "no changes" in r.get("msg", "").lower()
    print(f"  {'ok ' if good else 'ERR'} {label}" + ("" if good else f": {r.get('msg')}"))


def main() -> int:
    print("chat engine (Zulip) branding:")
    for night in ("false", "true"):
        f = os.path.join(ASSETS, f"wordmark-{'night' if night == 'true' else 'day'}.png")
        with open(f, "rb") as fh:
            ok(f"organization logo ({'night' if night == 'true' else 'day'}): plain-text Agora wordmark",
               call("POST", "/api/v1/realm/logo", {"night": night}, files={"file": (os.path.basename(f), fh.read())}))
    # Engine e-mails members do not need: welcome/onboarding series, digests; e-mail addresses come from Agora's
    # sign-in, so members do not change them in the chat engine (no "confirm new e-mail" mails).
    for k, v in {"send_welcome_emails": "false", "digest_emails_enabled": "false",
                 "email_changes_disabled": "true", "want_advertise_in_communities_directory": "false",
                 # OPSEC: notification e-mails carry no message content, topics, channel or user names (Zulip help:
                 # "Hide message content in emails"). API name per Zulip's realm property; verify on first run.
                 "message_content_allowed_in_email_notifications": "false"}.items():
        ok(f"organization setting {k}={v}", call("PATCH", "/api/v1/realm", {k: v}))
    for k, v in {"enable_login_emails": "false", "enable_marketing_emails": "false",
                 "enable_digest_emails": "false",
                 "message_content_in_email_notifications": "false",
                 # Third-pass audit B7: members' e-mail addresses visible to administrators only (the bridge bot is
                 # one). Zulip: 1 everyone, 2 members, 3 admins, 4 nobody, 5 moderators. Same as the engine default
                 # today, pinned so an upgrade or an admin click cannot widen it for new members.
                 "email_address_visibility": "3"}.items():
        ok(f"new-member default {k}={v}", call("PATCH", "/api/v1/realm/user_settings_defaults", {k: v}))

    streams = call("GET", "/api/v1/streams", {"include_all": "true"}).get("streams", [])
    names = {s["name"] for s in streams}
    for s in streams:
        if NAME.search(s["name"]):
            new = NAME.sub("Agora", s["name"])
            if new in names:
                new = f"{new} welcome"
            ok(f"rename channel '{s['name']}' -> '{new}'", call("PATCH", f"/api/v1/streams/{s['stream_id']}", {"new_name": new}))
            names.add(new)
        if NAME.search(s.get("description") or ""):
            ok(f"channel {s['stream_id']} description", call("PATCH", f"/api/v1/streams/{s['stream_id']}",
                                                            {"description": NAME.sub("Agora", s["description"])}))
        topics = call("GET", f"/api/v1/users/me/{s['stream_id']}/topics").get("topics", [])
        for t in topics:
            if not NAME.search(t["name"]):
                continue
            new_topic = NAME.sub("Agora", t["name"])
            ok(f"rename topic '{t['name']}' -> '{new_topic}' in channel {s['stream_id']}",
               call("PATCH", f"/api/v1/messages/{t['max_id']}", {
                   "topic": new_topic, "propagate_mode": "change_all",
                   "send_notification_to_old_thread": "false", "send_notification_to_new_thread": "false"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
