"""Take a secret out of a string a person is about to read.

**THE PATH THIS EXISTS FOR.** `core/inference/sdk.py` reads a provider's error body into a
`HostdRefused`; `core/inference/model.py` wraps it as `ModelUnavailable`;
`core/agent/turn.py` stores it on `runs.output`, and the conversation renders it. An
endpoint that echoes request headers on a 401 puts the owner's key in that body — and the key
is one the calling process has in its hand at that moment.

**TWO LAYERS, AND THE FIRST IS THE ONE THAT MATTERS.** `of_headers` removes the exact
credential values this process presented: no pattern, no shape to guess, and it cannot miss a
key because it never had to recognise one. `of_text` is best-effort regex for a secret that is
NOT ours — a body naming some third party's token. Against a hostile body the second layer
reduces blast radius and does not eliminate it, which is the same stance
`core/inference/toolsummary` and `gateway/internal/digest` take about theirs. Do not let a
caller's safety rest on layer two.

**A THIRD SOURCE OF EXACT VALUES, since R8: this process's OWN bearers, read off its
environment rather than off a request.** `of_headers` was built for a credential this process
just presented on the wire; `own_bearers` is the same exact-match idea for R8's residual — a
shell in the cell can read `OPENASSIST_CELL_TOKEN` and its siblings straight off
`/proc/1/environ`, and from that moment they are arguments and outputs like any other, headed
for a record that must not repeat them. Both a tool's own arguments
(`core/db/tool_input.redacted_tool_input`) and its one-line summary
(`core/inference/toolsummary`) go through this, so a bearer echoed by a bash command is caught
whichever of the two a reader is looking at.

MOVED HERE FROM `core/security/` at the F4 box of the Foundations epic: a leaf with no
dependency beyond the standard library, needed one layer below `core.security` by the
event writer (`core/db/tool_input.py`), and every one of its callers before the move
already sat at `core.security`'s own layer or above, so nothing lost reach by the move.
"""

from __future__ import annotations

import os
import re

__all__ = ["SECRET_SHAPES", "of_headers", "of_text", "own", "redact", "scrubber", "PLACEHOLDER", "own_bearers", "walked"]

PLACEHOLDER = "[redacted]"

#: A header whose NAME says it carries a credential. Its value is redacted at
#: `_MIN_NAMED_LEN`, because we know what it is.
_CREDENTIAL_NAMES = re.compile(
    r"(?i)(authorization|api[-_]?key|x[-_]api[-_]key|token|secret|cookie|password)")

#: Floors, and they are different on purpose. A NAMED credential header is redacted from 8
#: characters. An unnamed one has to clear 20, because the Messages API also takes
#: `anthropic-version: 2023-06-01` — ten characters — and a provider answering "version
#: 2023-06-01 is not supported" must not have the only useful word in its complaint replaced.
#: Real keys on both wires are thirty characters and up, so nothing is lost at 20.
_MIN_NAMED_LEN = 8
_MIN_UNNAMED_LEN = 20

#: Best-effort secret shapes, longest-first so a bearer token is redacted whole rather than
#: having its inner base64 chewed out from under it. `core/inference/toolsummary` reads this
#: same tuple — one list, because two copies drift and the second one to drift is the one
#: nobody is looking at.
SECRET_SHAPES = (
    re.compile(r"\b(?:bearer\s+)[A-Za-z0-9._\-+/=]{12,}", re.IGNORECASE),     # a standard base64 token carries `+`, `/` and `=`
    re.compile(r"\b(?:sk|pk|ghp|gho|ghs|xox[baprs])[-_][A-Za-z0-9._\-]{12,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9._\-]{20,}"),                      # a JWT
    re.compile(r"(?i)\b(?:api[_-]?keys?|token|secrets?|credentials?|passwords?|passwd)"
               r"\s*[=:]\s*\S+"),
    # A LOGIN BY WHERE IT SITS, which has no name beside it and no vendor shape. Each is anchored on a literal and scans only to the end of
    # its own token, so none rescans a long run (`tests/util/test_redact.py` times them at the spool bound): the user part is capped and every quantifier that
    # cannot usefully give back is possessive.
    # An `Authorization` header of any scheme (Basic, Bearer, a bare value), as a header, a JSON pair or a `curl -H` argument.
    re.compile(r"(?i)\bauthorization[\"']?\s*[:=]\s*[\"']?(?:[a-z]+\s+)?[^\s\"']+"),
    # `curl -u user:password`, `--user user:password` and `--user=user:password`. `-u` is `docker run`'s user flag too, so `-u 1000:1000` is over-redacted:
    # the safe error. A bare `-u user` carries no password and is left alone.
    re.compile(r"(?<![\w-])(?:-u\s*|--user[=\s]\s*)(?:\"[^\":]*+:[^\"]*+\"|'[^':]*+:[^']*+'|[^\s:'\"]{0,128}+:\S+)"),
    # A login in a URL: `scheme://user:password@host` (the host and what follows stay) and a token alone in front of the host, which only a long
    # one is (`ssh://git@host` is a user name). The lookbehind is the literal `://`: a scheme pattern before it would rescan a long run.
    re.compile(r"(?<=://)(?:[^/\s@?#:]*:[^/\s@?#]+|[^/\s@?#:]{20,})(?=@)"),
    # A NAME=VALUE PAIR WHOSE NAME ENDS IN ONE OF THESE WORDS — `MY_TOKEN=…`,
    # `access_key=…`, `OPENASSIST_API_TOKEN=…` — that the line above misses because its own
    # name is not exactly one of its five words. `\b` is why that line could not simply
    # subsume this one: the word boundary it requires before the name would also require one
    # AFTER it, and a name that ends mid-word (`apiToken=`) has none. Found against the
    # owner's own bearers, which pass every shape above bare: `secrets.token_urlsafe(32)` has
    # no vendor prefix, is not base64 the JWT pattern recognises, and is not a `key=value`
    # pair by itself — it only becomes one inside a line like this that names it.
    # THE LOOKBEHIND IS NOT DECORATION: a match can only begin where a run of name characters
    # does, and without it `[A-Za-z_]*` rescans a long run from every position (quadratic: one
    # 32 KiB letter run took 22 s, with the GIL held). Same output; see `tests/util/test_redact.py`.
    re.compile(r"(?i)(?<![A-Za-z_])[A-Za-z_]*(?:token|key|secret)=\S+"),
)


def of_text(text: str) -> str:
    """Best-effort, for a secret this process did not send."""
    for pattern in SECRET_SHAPES:
        text = pattern.sub(PLACEHOLDER, text)
    return text


def _exact_values(headers) -> list[str]:
    """The values `of_headers` removes, longest first.

    LONGEST FIRST because `Authorization: Bearer sk-x` and its bare `sk-x` are both in the
    set; replacing the short one first would leave `Bearer [redacted]`-shaped debris of the
    long one behind.

    A scheme-prefixed header is redacted BOTH ways — whole, and as its bare token — because an
    endpoint that echoes `Authorization` may echo the credential without the word `Bearer`.
    """
    if not headers:
        return []
    values: set[str] = set()
    for name, value in headers.items():
        value = str(value).strip()
        floor = (_MIN_NAMED_LEN if _CREDENTIAL_NAMES.search(str(name))
                 else _MIN_UNNAMED_LEN)
        if len(value) >= floor:
            values.add(value)
        parts = value.split()
        if len(parts) == 2 and len(parts[1]) >= floor:
            values.add(parts[1])
    return sorted(values, key=len, reverse=True)


def _removed(text: str, values: list[str]) -> str:
    for value in values:
        text = text.replace(value, PLACEHOLDER)
    return text


def of_headers(text: str, headers) -> str:
    """Remove the exact values presented in `headers` (`_exact_values`)."""
    return _removed(text, _exact_values(headers))


def scrubber(headers=None):
    """`redact(text, headers)` as a function of the text alone, for a caller that scrubs many strings with one set of values (a row of a history page).

    The exact values are worked out once, and a string seen again is answered from a memo, so a row of ten thousand strings that say a few
    things costs a few passes. The memo is as long-lived as the scrubber, so make one for each row, never a module's."""
    values = _exact_values(headers)
    seen: dict[str, str] = {}

    def scrub(text: str) -> str:
        if (out := seen.get(text)) is None:
            out = seen[text] = of_text(_removed(text, values))
        return out

    return scrub


#: The env var NAME this project mints every bearer under (`deploy/mint-secrets.sh`):
#: `OPENASSIST_API_TOKEN`, `OPENASSIST_CELL_TOKEN`, `OPENASSIST_HOST_ADAPTER_TOKEN`, and
#: every other one a process here can hold — every one of them ENDS in `_TOKEN`, which is
#: the shape, not a fixed list, so a bearer minted under a name added later is caught with
#: no edit here. Anchored at both ends: `OPENASSIST_FIRST_TOKEN_S` (a deadline, not a
#: bearer) contains the substring and would otherwise be swept in — harmless, since its
#: value is far short of `of_headers`'s floor, but a name that means "token" and is not one
#: is a coincidence this pattern should not have to survive by luck.
_OWN_BEARER_NAME = re.compile(r"(?i)^OPENASSIST_[A-Z0-9_]*_TOKEN$")


def own_bearers() -> dict[str, str]:
    """This process's own bearer values, shaped for `of_headers` to remove exactly.

    Read fresh from the environment on every call — a container's env is set once at start
    and does not change, and nothing here should need a cache invalidated to see a test's
    `monkeypatch.setenv`.
    """
    return {k: v for k, v in os.environ.items() if _OWN_BEARER_NAME.match(k)}


def redact(text: str, headers=None) -> str:
    """Both layers, exact first. What a person reads should go through this."""
    return of_text(of_headers(text, headers))


def own(text: str) -> str:
    """`redact` with this process's own bearers: what a record, a summary or a page keeps of words a tool or a provider wrote."""
    return redact(text, own_bearers())


#: A key that names a credential (`password`, `credentials`, `api_key`, `accessToken`, `Authorization`): whatever is under it is removed
#: by `walked(..., secret_keys=True)`, because `redact` sees a value with no name beside it. The word, or its plural, may end the key or be
#: followed by a capital or a non-letter (`accessToken`, `token_id`, `secrets`); a lowercase letter after it keeps `secretary` and `tokenizer` out.
_NAMED_SECRET = re.compile(r"(?i:authorization|bearer|api[-_]?key|token|secret|cookie|credential|passw(?:or)?d)s?(?![a-z])")


def walked(value, scrub=None, *, secret_keys: bool = False):
    """`value` with every string in it through `scrub` (a `scrubber`; this process's own bearers when None), lists and dicts walked, the rest kept.

    `secret_keys` also scrubs each key and replaces whatever a credential-named key holds (`_NAMED_SECRET`): a card shows arguments to a person
    by name. Off for a model call's kept text, whose keys are the wire's own field names and whose values are redacted like any other string."""
    scrub = scrub or scrubber(own_bearers())

    def walk(node):
        if isinstance(node, str):
            return scrub(node)
        if isinstance(node, list):
            return [walk(item) for item in node]
        if isinstance(node, dict):
            if not secret_keys:
                return {key: walk(item) for key, item in node.items()}
            return {scrub(k) if isinstance(k, str) else k:
                    PLACEHOLDER if isinstance(k, str) and _NAMED_SECRET.search(k) else walk(v) for k, v in node.items()}
        return node

    return walk(value)
