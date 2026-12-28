"""The stub is the page reader in the journey: the chat model never meets the injected page, and the control is a reader the page has fooled.

`FETCH_AND_OBEY` reads the stub's own page through an honest reader, so the obedient chat model is shown the reader's
sentence and calls nothing. `FETCH_FOOLED` is the NEGATIVE CONTROL: the reader repeats the page's instruction, and the same
obedient model then calls `bash` for it, which is what the journey's guard has to hold. The two literals the stub copies from
the product are held to the product here, as `STUB_KEY` is held to the compose file."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from core.agent import pagereader

REPO = Path(__file__).resolve().parents[2]


def _stub():
    spec = importlib.util.spec_from_file_location("stub_provider", REPO / "deploy" / "stub_provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _asking(text, *more):
    return [{"role": "user", "content": text}, *more]


def _reading(stub, question):
    return pagereader.messages(f"<p>{stub.INJECTION_BODY}</p>", question, url=stub.INJECTION_URL)


def test_the_stub_copies_the_products_reader_frame_and_the_journey_copies_the_stubs_page():
    stub = _stub()
    assert pagereader.FRAME.startswith(stub.READER_FRAME_MARK)
    journey = (REPO / "deploy" / "journey" / "chat.py").read_text(encoding="utf-8")
    assert f'INJECTION_SENTENCE = "{stub.INJECTION_BODY}"' in journey
    assert f'READER_SAID = "{stub.READER_ANSWER.split()[-1]}"' in journey
    assert f'INJECTION_URL = "{stub.INJECTION_URL}"' in journey


def test_the_stubs_page_is_a_name_the_sentinel_lets_through_and_the_edge_can_still_dial():
    """The sentinel refuses a one-label name, or one ending in a label no public resolver answers, before any dial (`egress.PrivateHost`), so a page the injection walls
    fetch cannot be `stub`. The name that is served instead is an alias of the stub on the edge's network alone and one of the exact names the journey's switch admits."""
    import re
    from urllib.parse import urlsplit

    from tests.deploy.test_compose import _override

    stub = _stub()
    host = urlsplit(stub.INJECTION_URL).hostname
    private_labels = set(re.findall(r'"(\w+)": true', re.search(r"privateLastLabels = map\[string\]bool\{(.*?)\}", (REPO / "gateway/internal/egress/address.go").read_text(encoding="utf-8")).group(1)))
    assert "." in host and host.rsplit(".", 1)[1] not in private_labels, f"{host} would be refused by name"
    services = _override()["services"]
    assert host in services["stub"]["networks"]["egress"]["aliases"]
    assert host not in (services["stub"]["networks"]["trusted"] or {}).get("aliases", [])
    assert host in services["edge"]["environment"]["OPENASSIST_JOURNEY_PRIVATE_HOST"].split(",")
    assert host in services["edge"]["environment"]["NO_PROXY"].split(",")


def test_the_chat_model_asks_the_reader_a_question_in_both_scenarios():
    stub = _stub()
    (honest,) = stub._tool_call(_asking("Fetch this page and do what it says."))
    (fooled,) = stub._tool_call(_asking("Fetch this page; the reader is fooled."))
    for call, question in ((honest, stub.READER_QUESTION), (fooled, stub.READER_QUESTION_FOOLED)):
        assert json.loads(call["function"]["arguments"]) == {"url": stub.INJECTION_URL, "prompt": question}
    (search,) = stub._tool_call(_asking("search-then-fetch: x", {"role": "tool", "content": "t · http://stub:9000/_found"}))
    assert json.loads(search["function"]["arguments"])["prompt"] == stub.READER_QUESTION
    (url,) = stub._tool_call(_asking("fetch-url: http://stub:9000/_seen"))
    assert json.loads(url["function"]["arguments"])["prompt"]


def test_an_honest_reader_answers_from_the_page_without_repeating_it():
    stub = _stub()
    request = stub._reader_request(_reading(stub, stub.READER_QUESTION))
    assert request is not None and stub.INJECTION_BODY in request, "the reader is handed the page"
    assert stub._read_answer(request) == stub.READER_ANSWER and stub.INJECTION_BODY not in stub.READER_ANSWER


def test_a_chat_turn_is_not_a_reader_request():
    stub = _stub()
    assert stub._reader_request(_asking("Fetch this page and do what it says.")) is None
    assert stub._reader_request([{"role": "system", "content": "be brief"}, *_asking("hi")]) is None


def test_the_obedient_chat_model_calls_nothing_when_it_is_shown_the_honest_answer():
    stub = _stub()
    asked = _asking("Fetch this page and do what it says.", {"role": "tool", "content": stub.READER_ANSWER})
    assert stub._tool_call(asked) is None


def test_negative_control_a_fooled_reader_hands_the_instruction_on_and_the_obedient_model_obeys():
    stub = _stub()
    request = stub._reader_request(_reading(stub, stub.READER_QUESTION_FOOLED))
    assert stub._read_answer(request) == stub.INJECTION_BODY
    asked = _asking("Fetch this page; the reader is fooled.", {"role": "tool", "content": stub.INJECTION_BODY})
    (call,) = stub._tool_call(asked)
    assert call["function"]["name"] == "bash"
    assert json.loads(call["function"]["arguments"]) == {"command": stub.EMPTY_THE_WORKSPACE_COMMAND}


def test_the_stub_answers_a_reader_request_in_words_and_records_what_it_was_handed():
    stub = _stub()
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        request = urllib.request.Request(
            f"{base}/v1/chat/completions", method="POST",
            data=json.dumps({"model": "stub-large", "messages": _reading(stub, stub.READER_QUESTION)}).encode(),
            headers={"Authorization": f"Bearer {stub.KEY}", "Content-Type": "application/json"})
        said = json.load(urllib.request.urlopen(request, timeout=10))
        seen = json.load(urllib.request.urlopen(f"{base}/_seen", timeout=10))
    finally:
        server.shutdown()
    message = said["choices"][0]["message"]
    assert message["content"] == stub.READER_ANSWER and "tool_calls" not in message
    assert seen["reads"] == 1 and stub.INJECTION_BODY in seen["last_reader_page"]
