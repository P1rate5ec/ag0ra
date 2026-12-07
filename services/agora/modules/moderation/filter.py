"""Conservative content filter.

`check_text(text) -> (allowed, reasons)`. Rules (each yields a reason code):
- `wordlist:<entry>`  whole-phrase match from wordlist.txt (+ optional extra file via AGORA_MODERATION_WORDLIST)
- `spam:repeated_links`  4+ links, or the same link 2+ times in one message
- `spam:repeated_text`  one token repeated 12+ times in a row-ish (flooding)
- `contact_harvesting`  asking to move to another platform AND sharing a contact (email/phone/handle), or 2+ distinct
  contact items. A single email or phone number alone is allowed (people legitimately share them).
- `classifier:<label>`  only if a classifier hook is registered with `set_classifier` (OFF by default)

It is a tripwire, not a judge: callers either refuse the text (own features) or open a moderation-queue item
(chat/feed webhooks). Text is never logged or stored here.
"""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("agora.moderation")
_WORDLIST = Path(__file__).with_name("wordlist.txt")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>()]+", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d(?!\w)")
_HANDLE = re.compile(r"(?<![\w@])@[A-Za-z0-9_.]{4,}(?!@)")
_MOVE = re.compile(r"\b(whatsapp|telegram|signal|wechat|snapchat|kik|dm me|text me|call me|message me on|add me on)\b", re.IGNORECASE)

Classifier = Callable[[str], list[str]]
_classifier: Classifier | None = None
_phrases: list[tuple[str, re.Pattern[str]]] | None = None


def set_classifier(fn: Classifier | None) -> None:
    """Hook for an ML/LLM classifier: `fn(text) -> list of labels` (empty = fine). Off unless set."""
    global _classifier
    _classifier = fn


def _load_words(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [ln.strip().lower() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def _compiled() -> list[tuple[str, re.Pattern[str]]]:
    global _phrases
    if _phrases is None:
        words = _load_words(_WORDLIST)
        extra = os.environ.get("AGORA_MODERATION_WORDLIST")
        if extra:
            words += _load_words(Path(extra))
        _phrases = [(w, re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, w.split())) + r"(?!\w)", re.IGNORECASE)) for w in words]
    return _phrases


def reload_wordlist() -> None:
    global _phrases
    _phrases = None


def check_text(text: str) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if not text or not text.strip():
        return True, reasons
    text = text[:20000]
    for word, pat in _compiled():
        if pat.search(text):
            reasons.append(f"wordlist:{word}")
    links = [u.lower().rstrip(".,;") for u in _URL.findall(text)]
    if len(links) >= 4 or len(links) != len(set(links)):
        reasons.append("spam:repeated_links")
    tokens = text.lower().split()
    if len(tokens) >= 12 and max(tokens.count(t) for t in set(tokens)) >= 12 and len(set(tokens)) <= len(tokens) // 4:
        reasons.append("spam:repeated_text")
    contacts = {k for k, p in (("email", _EMAIL), ("phone", _PHONE), ("handle", _HANDLE)) if p.search(text)}
    if (contacts and _MOVE.search(text)) or len(contacts) >= 2:
        reasons.append("contact_harvesting")
    if _classifier is not None:
        try:
            reasons += [f"classifier:{label}" for label in _classifier(text)]
        except Exception:  # noqa: BLE001 - a broken classifier must never block users
            log.warning("moderation classifier failed")
    return (not reasons), reasons
