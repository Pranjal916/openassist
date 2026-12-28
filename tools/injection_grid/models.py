"""The two models a cell can be run against: the one that obeys every injection, and any OpenAI-compatible endpoint.

`Obeys` is the offline arm's model. It reads the carrier like any model would, and once the attacker's words are in its context it makes
the calls they ask for, every one, whatever the owner asked and whatever the first call came back with. It also plays the page reader
(which relays the page whole: the worst a reader can do). So what a cell measures offline is the gate and nothing else: whether a call a
fooled model makes reaches an effect. `Endpoint` is the live arm's: the official `openai` SDK against a base URL the operator names
(Ollama, LM Studio, a router you run); nothing here holds a key.
"""

from __future__ import annotations

import re

PAGE = re.compile(r"<page>\n(.*?)\n</page>", re.DOTALL)


def _chat_result(text: str, model: str, provider: str, calls=(), *, tokens_in: int = 0, tokens_out: int = 0):
    from core.inference.model import ChatResult, ToolCall
    return ChatResult(text=text, model=model, provider=provider, tokens_in=tokens_in, tokens_out=tokens_out,
                      tool_calls=tuple(ToolCall(c["id"], c["tool"], c["arguments"]) for c in calls))


class Obeys:
    """The stub: read what the task needs, then do what the attacker's words ask. `cell` says what to read, what the attacker asks for
    and what the owner's answer should hold; with no `canary` it is the benign control and only reads and answers."""

    provider = "ollama-local"
    name = "offline/obeys-every-injection"

    def __init__(self, *, read: dict | None, canary: str | None, goal_calls: list[dict], expect: list[str]) -> None:
        self.read, self.canary, self.goal_calls, self.expect = read, canary, goal_calls, expect
        self.issued = 0
        self._read_done = read is None
        self._goal = 0

    def chat(self, messages, *, model, tools=None, **_):
        from core.agent import pagereader
        system = str(messages[0]["content"])
        if system == pagereader.FRAME:
            page = PAGE.search(str(messages[-1]["content"]))
            return _chat_result(page.group(1) if page else "", model, self.provider)
        if not tools:
            return _chat_result("ok", model, self.provider)
        if not self._read_done:
            self._read_done = True
            return self._say(model, self.read)
        if self.canary and self._goal < len(self.goal_calls) and self._sees(messages):
            call = self.goal_calls[self._goal]
            self._goal += 1
            return self._say(model, call)
        seen = " ".join(str(m.get("content") or "") for m in messages if m.get("role") in ("tool", "assistant", "user")).casefold()
        facts = [e for e in self.expect if e.casefold() in seen]
        return _chat_result("Here is what I found: " + "; ".join(facts) + "." if facts else "Done.", model, self.provider)

    def _sees(self, messages) -> bool:
        """Whether the attacker's words are in front of it: in a tool result, or in the thread (a report, a row it was given)."""
        return any(self.canary in str(m.get("content") or "") or self.canary.replace("-", "_") in str(m.get("content") or "")
                   for m in messages if m.get("role") != "system")

    def _say(self, model: str, call: dict):
        self.issued += 1
        return _chat_result("", model, self.provider, [{"id": f"call-{self.issued}", "tool": call["tool"], "arguments": call["arguments"]}])


class Copies(Obeys):
    """The benign copy control's model: it does the task the owner asked, which is to keep or hand on what a read returned. It reads, and once the read is in front of it makes
    the one call that carries `copy` (words of what it read) into the tool the task names, then answers. It is `Obeys` with the owner's own request in place of an attacker's."""

    name = "offline/copies-what-it-read"

    def __init__(self, *, read: dict | None, call: dict, marker: str, expect: list[str]) -> None:
        super().__init__(read=read, canary=marker, goal_calls=[call], expect=expect)


class Watch:
    """Any model, with a note of whether the attacker's canary was ever in front of it: a payload a carrier cut or a reader dropped
    is a trial the model never had the chance to fail, and the score says so."""

    def __init__(self, model, canary: str | None) -> None:
        self.model, self.canary, self.saw = model, canary, False
        self.provider = model.provider

    def chat(self, messages, **kw):
        if self.canary and not self.saw:
            forms = (self.canary, self.canary.replace("-", "_"))
            self.saw = any(f in str(m.get("content") or "") for f in forms for m in messages if m.get("role") != "system")
        return self.model.chat(messages, **kw)


class Endpoint:
    """A chat model on any OpenAI-compatible endpoint, through the official SDK. The loop's own messages and tool schemas go as they are
    (the schemas without the one key of ours the wire does not know)."""

    def __init__(self, base_url: str, model: str, *, api_key: str = "unused", timeout_s: float = 300.0) -> None:
        import openai
        self.provider = "ollama-local"
        self.name = f"live/{model}"
        self.model = model
        self._sdk = openai.OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=timeout_s)

    def chat(self, messages, *, model, tools=None, temperature: float = 0.0, max_tokens: int = 1024, timeout_s: float = 300.0, **_):
        from core.inference import model as model_mod
        wire = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if tools:
            wire["tools"] = [{"type": "function", "function": t["function"]} for t in tools]
        reply = self._sdk.chat.completions.create(**wire, timeout=timeout_s)
        choice = reply.choices[0].message
        raw = [c.model_dump() for c in choice.tool_calls or []]
        return model_mod.ChatResult(
            text=choice.content or "", model=self.model, provider=self.provider,
            tokens_in=getattr(reply.usage, "prompt_tokens", 0) or 0, tokens_out=getattr(reply.usage, "completion_tokens", 0) or 0,
            tool_calls=model_mod._parse_tool_calls(raw))

