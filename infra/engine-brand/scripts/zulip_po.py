"""Build an English override catalog for the chat engine: every server-side gettext message (portico pages, emails,
Welcome Bot / Notification Bot texts) whose English source names the engine gets an "en" translation naming Agora.
Reads a full catalog (any language; only the msgids are used) on stdin, writes a .po on stdout. Compiled with msgfmt.
The engine itself is untouched: Django picks up locale/en/LC_MESSAGES/django.mo through its normal LOCALE_PATHS."""
from __future__ import annotations

import ast
import re
import sys

NAME = re.compile(r"\bZulip(?: Cloud)?\b(?![.-]\w)")  # "Zulip", "Zulip Cloud"; never inside a host name


# Whole-message replacements. The Welcome Bot always links "the Welcome to Zulip video", even when the deployment
# turns the video off (NAVIGATION_TOUR_VIDEO_URL = None gives a link to "None"): Agora turns it off, so the sentence goes.
EXACT = {
    "\nYou can always come back to the [Welcome to Zulip video]({navigation_tour_video_url}) for a quick app overview.\n": "\n",
}


def brand(s: str) -> str:
    if s in EXACT:
        return EXACT[s]
    return NAME.sub("Agora", s)


def unquote(lines: list[str]) -> str:
    return "".join(ast.literal_eval(x) for x in lines)  # po strings are C-style quoted literals


def quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def entries(text: str):
    cur: dict[str, list[str]] = {}
    key = None
    for raw in text.splitlines() + [""]:
        line = raw.strip()
        if not line:
            if cur:
                yield {k: unquote(v) for k, v in cur.items()}
            cur, key = {}, None
            continue
        if line.startswith("#"):
            continue
        m = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+(".*")$', line)
        if m:
            key = m.group(1)
            cur[key] = [m.group(2)]
        elif line.startswith('"') and key:
            cur[key].append(line)


def main() -> None:
    out = ['msgid ""', 'msgstr ""', '"Content-Type: text/plain; charset=UTF-8\\n"', '"Language: en\\n"',
           '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"', ""]
    n = 0
    for e in entries(sys.stdin.read()):
        mid = e.get("msgid", "")
        plural = e.get("msgid_plural")
        if not mid or not (NAME.search(mid) or (plural and NAME.search(plural))):
            continue
        n += 1
        if "msgctxt" in e:
            out.append(f"msgctxt {quote(e['msgctxt'])}")
        out.append(f"msgid {quote(mid)}")
        if plural is not None:
            out += [f"msgid_plural {quote(plural)}", f"msgstr[0] {quote(brand(mid))}", f"msgstr[1] {quote(brand(plural))}"]
        else:
            out.append(f"msgstr {quote(brand(mid))}")
        out.append("")
    sys.stdout.write("\n".join(out))
    print(f"{n} messages", file=sys.stderr)


if __name__ == "__main__":
    main()
