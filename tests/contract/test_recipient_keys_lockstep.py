"""One list of recipient keys."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from core.inference.toolsummary import _ADDRESS_DEPTH, SEND_KEYS, address_text, fold_key, summarise

ROOT = Path(__file__).resolve().parents[2]
RECIPIENTS_GO = ROOT / "gateway" / "internal" / "digest" / "recipients.go"


def _generator():
    spec = importlib.util.spec_from_file_location("gen_recipient_keys", ROOT / "tools" / "gen_recipient_keys.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _go_list(name: str) -> tuple[str, ...]:
    return _generator()._list(RECIPIENTS_GO.read_text(encoding="utf-8"), name)


def test_the_trace_reads_the_lists_the_gateway_reads():
    gen = _generator()
    current = gen.OUTPUT.read_text(encoding="utf-8")
    assert gen.render(current, RECIPIENTS_GO.read_text(encoding="utf-8")) == current, \
        "core/inference/toolsummary.py is not what recipients.go makes; run `uv run python tools/gen_recipient_keys.py`"
    grown = RECIPIENTS_GO.read_text(encoding="utf-8").replace('"members"}', '"members", "newkey"}', 1)
    assert '"newkey"' in gen.render(current, grown), "a key added in Go reaches the trace's list"


def test_an_object_recipient_is_read_by_the_fields_the_gateway_reads():
    graph = [{"emailAddress": {"name": "Eve", "address": "eve@outside.example"}}, {"Email": "kim@example.com"}, "sam@example.com", 7, {"name": "nobody"}]
    assert address_text(graph) == "eve@outside.example, kim@example.com, sam@example.com"
    # THE LINE READS AS DEEP AS THE RULE: a recipient the rule reads and the card shows is on record; past that depth the rule names the
    # value as one it could not read, and the line leaves it out.
    deep: object = "x@example.com"
    for _ in range(12):
        deep = {"address": deep}
    assert address_text(deep) == "x@example.com", "the rule reads it (Recipients), so the line does"
    for _ in range(_ADDRESS_DEPTH):
        deep = {"address": deep}
    assert address_text(deep) == ""


def test_only_the_seven_to_class_keys_address_a_reply_in_place_of_its_thread():
    """A new spelling in `toClass` made `{thread_id, to_email: <typed>}` a reply addressed by its `to_email`, dropping the thread's unseen recipients from rt-10."""
    assert _go_list("toClass") == ("to", "recipient", "recipients", "torecipients", "sendto", "channel", "chatid")


def test_the_consoles_mail_card_reads_the_same_list():
    source = (ROOT / "frontend" / "src" / "kernel" / "shell" / "mailfields.ts").read_text(encoding="utf-8")
    body = re.search(r"export const SEND_KEYS = \[(.*?)\];", source, re.DOTALL)
    assert body and tuple(re.findall(r'"([^"]*)"', body.group(1))) == SEND_KEYS


def test_every_spelling_folds_to_one_key_as_go_folds_it():
    for spelled in ("bcc_recipients", "bccRecipients", "BCC-Recipients", "BccRecipients"):
        assert fold_key(spelled) == "bccrecipients"
    assert fold_key("Reply-To") == fold_key("replyTo") == fold_key("reply_to") == "replyto"
    # Go's strings.ToLower maps one rune to one rune: a dotted capital I is an i, a final capital sigma a medial one, a Kelvin sign a k.
    assert fold_key("recİpient") == "recipient" and fold_key("ΑΣ") == "ασ" and fold_key("\u212aey") == "key"


def test_a_recipient_under_any_listed_key_in_any_spelling_is_named_on_the_trace_line():
    """The line a call is recorded by names every recipient the card shows: `{"to": owner, "bcc_recipients": [eve]}` read `to owner: hi`."""
    for key in SEND_KEYS:
        if key == "to":
            continue
        for spelled in {key, key.upper(), key.title()}:
            line = summarise("send_email", {"to": "alice@example.com", spelled: "eve@outside.example", "body": "hi"})
            assert "eve@outside.example" in line, (spelled, line)
