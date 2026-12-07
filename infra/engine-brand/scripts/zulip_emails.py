"""Rewrite a copy of the chat engine's (Zulip) e-mail templates so that they name Agora and carry no engine artwork.
Usage: zulip_emails.py <dir>   (edits the copy in place; the engine image is untouched; the copy is mounted read-only
over templates/zerver/emails). Changes: the product name in visible text (never in host names such as zulip.com), and
the illustration / footer images (engine logo, "swimming fish") are removed."""
from __future__ import annotations

import pathlib
import re
import sys

NAME = re.compile(r"\bZulip(?: Cloud)?\b(?![.-]\w)")
IMAGES = re.compile(r'\s*<img\b[^>]*\{\{\s*email_images_base_url\s*\}\}/[^>]*>')
# Member-facing sentences that would read oddly or link to the engine's own site after the plain rename.
SPECIFIC = [
    (re.compile(r"\{\{ realm_name \}\} Zulip"), "{{ realm_name }}"),  # "view it in Acme Zulip"
    (re.compile(r"\{\{ realm_name \}\} on Zulip: "), "{{ realm_name }}: "),  # subjects: "Acme on Zulip: ..."
    (re.compile(r"\bthe Zulip organization\b"), "the organization"),  # "joined the Zulip organization Acme"
    # help-center links whose path names the engine (getting-started-with-zulip, moving-to-zulip): the edge sends
    # every /help/ path to Agora's help page, so link that page directly
    (re.compile(r"\{\{ getting_(?:user|organization)_started_link \}\}"), "{{ realm_url }}/help/"),
    (re.compile(r' \(<a href="\{\{ url \}\}">help</a>\)'), ""),  # missed_message.html: email-gateway docs link
    (re.compile(r" Help:\n(\{%-? endtrans %\})\nhttps://zulip\.readthedocs\.io/\S+\n"), r"\n\1\n"),  # .txt twin
    (re.compile(r'<a href="\{\{ apps_page_link \}\}">mobile and desktop</a> apps'), "mobile and desktop apps"),
    (re.compile(r" \(\{\{ apps_page_link\s*\}\}\)"), ""),
]
changed = 0
for f in sorted(pathlib.Path(sys.argv[1]).iterdir()):
    if not f.is_file() or f.suffix not in {".html", ".txt"}:
        continue
    old = f.read_text()
    new = old
    for pat, rep in SPECIFIC:
        new = pat.sub(rep, new)
    new = IMAGES.sub("", NAME.sub("Agora", new))
    if new != old:
        f.write_text(new)
        changed += 1
print(f"{changed} templates rebranded", file=sys.stderr)
