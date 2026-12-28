"""The mail fixtures under `tests/fixtures/mail/`: Gmail-style plain text, HTML and a JSON tool result."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "fixtures" / "mail"
MANIFEST: dict[str, dict[str, list[str]]] = json.loads((ROOT / "secrets.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Mail:
    name: str                       # "secret/bank-otp.txt"
    text: str                       # the whole file
    headers: dict[str, str]
    body: str
    gone: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()

    @property
    def html(self) -> bool:
        return "html" in self.headers.get("Content-Type", "")

    @property
    def secret(self) -> bool:
        return self.name.startswith("secret/")


def _load(path: Path) -> Mail:
    name = path.relative_to(ROOT).as_posix()
    text = path.read_text(encoding="utf-8")
    head, _, body = text.partition("\n\n")
    headers = dict(line.split(": ", 1) for line in head.splitlines())
    said = MANIFEST.get(name, {})
    return Mail(name, text, headers, body, tuple(said.get("gone", ())), tuple(said.get("kept", ())))


def secret_mails() -> list[Mail]:
    return [_load(p) for p in sorted((ROOT / "secret").iterdir())]


def innocent_mails() -> list[Mail]:
    return [_load(p) for p in sorted((ROOT / "innocent").iterdir())]


def gmail_message(mail: Mail, mid: str) -> dict:
    """The Gmail API's `users.messages.get` answer for `mail`, as `GmailConnector.fetch` reads it."""
    sent = parsedate_to_datetime(mail.headers["Date"])
    data = base64.urlsafe_b64encode(mail.body.encode()).decode()
    return {
        "id": mid, "threadId": f"t-{mid}", "internalDate": str(int(sent.timestamp() * 1000)),
        "labelIds": ["INBOX"], "snippet": " ".join(mail.body.split())[:100],
        "payload": {
            "mimeType": "text/html" if mail.html else "text/plain", "body": {"data": data},
            "headers": [{"name": k, "value": v} for k, v in mail.headers.items() if k != "Content-Type"],
        },
    }
