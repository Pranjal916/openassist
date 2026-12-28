"""Phone numbers and email addresses taken out of what a checkpoint keeps: the model's words, the anchor index, the fallback and the list of stored outputs. The owner's own rows
stay whole (a receipt binds their text), so a contact the open task needs is still in the row that named it. Each is masked rather than dropped, so the checkpoint still says one
was there."""

from __future__ import annotations

import re

__all__ = ["scrub"]

# Adapted from Hermes Agent (MIT, Nous Research), agent/redact.py `_SIGNAL_PHONE_RE` and `_redact_phone`: an E.164 number of 7 to 15 digits, its first and last
# digits kept. A `+` glued to a word or a dot is a version suffix (`python-3.14.7+20260901`), not a phone.
_E164 = re.compile(r"(?<![0-9A-Za-z_.])(\+[1-9]\d{6,14})(?![A-Za-z0-9])")
#: A North American number with its separators, `(212) 555-0100`, `212-555-0100` or `212.555.0100`: never a date (4-2-2) and never a bare run of digits, which is an id.
_NANP = re.compile(r"(?<![\w+.\-])(?:\(\d{3}\)\s?|\d{3}[-.\s])\d{3}[-.\s]\d{4}(?![\w\-])")
_EMAIL = re.compile(r"(?<![\w.+\-])([\w.+\-]{1,64})@([\w\-]{1,63}(?:\.[\w\-]{1,63})*\.[A-Za-z]{2,24})\b")


def _e164(match: re.Match[str]) -> str:
    phone = match.group(1)
    keep = 2 if len(phone) <= 8 else 4
    return phone[:keep] + "****" + phone[-keep:]


def scrub(text: str) -> str:
    """`text` with each phone number shown as its last four digits and each email address as its first letter and its domain (`a***@example.com`)."""
    if "@" in text:
        text = _EMAIL.sub(lambda m: f"{m.group(1)[0]}***@{m.group(2)}", text)
    if "+" in text:
        text = _E164.sub(_e164, text)
    return _NANP.sub(lambda m: "***-***-" + m.group(0)[-4:], text)
