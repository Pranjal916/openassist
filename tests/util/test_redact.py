"""A provider's error body reaches the owner's transcript, so what is in it matters."""

import pytest

from core.util import redact as mod

#: Shapeless on purpose: bare hex, no vendor prefix, matches none of `SECRET_SHAPES`.
#: `test_the_shapeless_key_really_is_shapeless` is what keeps that true.
SHAPELESS = "9f2c4ab1d7e35068c4a1b3e7"


def test_the_shapeless_key_really_is_shapeless():
    """The negative control for every other test in this file."""
    assert mod.of_text(SHAPELESS) == SHAPELESS, 'SHAPELESS now matches a pattern'


def test_a_key_echoed_back_in_an_error_body_does_not_survive():
    body = f"401 unauthorized: presented key {SHAPELESS} is not valid"
    out = mod.redact(body, {"x-api-key": SHAPELESS})
    assert SHAPELESS not in out
    assert mod.PLACEHOLDER in out


def test_a_bearer_is_removed_whole_and_bare():
    """An endpoint may echo `Authorization` entire, or just the credential out of it."""
    out = mod.redact(f"sent Bearer {SHAPELESS}, token was {SHAPELESS}",
                     {"Authorization": f"Bearer {SHAPELESS}"})
    assert SHAPELESS not in out


def test_the_version_header_is_not_redacted_out_of_the_complaint():
    """`anthropic-version: 2023-06-01` is ten characters and is sent on every Messages call."""
    headers = {"anthropic-version": "2023-06-01", "Content-Type": "application/json"}
    out = mod.redact("400: anthropic-version 2023-06-01 is not supported", headers)
    assert "2023-06-01" in out
    assert mod.PLACEHOLDER not in out


def test_a_secret_this_process_never_sent_is_still_best_effort_removed():
    """Layer two, for a body naming somebody else's token."""
    out = mod.redact("upstream said ghp_aaaaaaaaaaaaaaaaaaaa was rejected", {})
    assert "ghp_aaaaaaaaaaaaaaaaaaaa" not in out


@pytest.mark.parametrize("headers", [None, {}, {"Accept": "*/*"}])
def test_no_credential_means_the_sentence_is_left_alone(headers):
    body = "503: the upstream is briefly unavailable, try again"
    assert mod.redact(body, headers) == body


def test_a_digit_in_a_bearer_name_does_not_hide_it_from_own_bearers(monkeypatch):
    monkeypatch.setenv("OPENASSIST_OAUTH2_TOKEN", SHAPELESS)
    assert mod.own_bearers()["OPENASSIST_OAUTH2_TOKEN"] == SHAPELESS


#: `maxSpooledInput`, the largest call the gateway spools whole and so the largest string `redact` is handed.
SPOOL_BOUND = 64 * 1024


def test_no_secret_shape_is_slow_on_a_call_at_the_spool_bound():
    """`redact` runs on every history read in the door, and `re` holds the GIL."""
    import subprocess
    import sys
    from pathlib import Path

    child = (
        "import time\n"
        "from core.util import redact as R\n"
        f"n = {SPOOL_BOUND}\n"
        "words = ('bearer', 'token', 'secret', 'password', 'api_key', 'sk', 'AKIA', 'eyJ', 'key')\n"
        "inputs = [c * n for c in 'a1-._ =:@/']\n"
        "inputs += ['://' * (n // 3), '://a:' * (n // 5), ('-u ' * (n // 3)), '-u' + ' ' * n, ('-u a ' * (n // 5)), '--user=' * (n // 7), '--user' + ' ' * n,\n"
        "           'a.' * (n // 2), '://' + 'a' * n, '://' + 'a:' * (n // 2), '://a:' + 'b' * n, ('authorization: ' * (n // 15)), 'authorization' + ' ' * n,\n"
        "           'authorization: a' + ' ' * n, ('authorization=\"' * (n // 15)), ('-u \"' * (n // 4)), '-u \"' + 'a' * n, \"-u '\" + 'a:' * (n // 2)]\n"
        "for w in words:\n"
        "    inputs += [w + ' ' * n, w * (n // len(w)), (w + '=') * (n // (len(w) + 1)), w + 'a' * n,\n"
        "               (w + ': ') * (n // (len(w) + 2)), w + '=' + ' ' * n]\n"
        "worst = 0.0\n"
        "for s in inputs:\n"
        "    for p in R.SECRET_SHAPES:\n"
        "        t = time.process_time(); p.sub('X', s); worst = max(worst, time.process_time() - t)\n"
        "t = time.process_time(); R.redact('a' * n, R.own_bearers()); worst = max(worst, time.process_time() - t)\n"
        "print(R.__file__)\n"
        "print(worst)\n")
    root = Path(__file__).resolve().parents[2]
    # No `-I`: it drops the working directory and ignores PYTHONPATH, so the child could import another checkout's `core`.
    done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60,
                          cwd=root, env={"PYTHONPATH": str(root)})
    assert done.returncode == 0, done.stderr[-500:]
    where, worst = done.stdout.split()
    assert Path(where).is_relative_to(root), f"the child imported {where}, not this tree's core"
    assert float(worst) < 1.0, f"a SECRET_SHAPES pattern took {worst} s on {SPOOL_BOUND} bytes"


@pytest.mark.parametrize("text", [
    "MY_TOKEN=abc", "a1apiToken=zzz", "access_key=AKIA1234", "OPENASSIST_API_TOKEN=deadbeef x",
    "x_token=1;y_key=2", "9token=bar", "foo-token=bar", "foo.key=bar", "Token=éé", "token==x",
])
def test_anchoring_the_name_shape_leaves_what_it_removes_unchanged(text):
    """The lookbehind that made the `NAME=` shape linear picks the same match."""
    import re

    unanchored = re.compile(r"(?i)[A-Za-z_]*(?:token|key|secret)=\S+")
    assert mod.SECRET_SHAPES[-1].sub(mod.PLACEHOLDER, text) == unanchored.sub(mod.PLACEHOLDER, text)
    assert mod.PLACEHOLDER in mod.SECRET_SHAPES[-1].sub(mod.PLACEHOLDER, text)


#: Text a tool's arguments or output can hold that names a secret by where it sits, not by a vendor shape: a `curl` login, a login in a URL and Basic auth.
#: Each value is shapeless on purpose, so only the pattern for where it sits can catch it.
PASSWORD = "Zq8rT2vLw5nXy"


@pytest.mark.parametrize("text", [
    f"curl -u alice:{PASSWORD} https://api.example.com/v1",
    f"curl --user alice:{PASSWORD} https://api.example.com/v1",
    f"curl --user=alice:{PASSWORD} https://api.example.com/v1",
    f"curl -ualice:{PASSWORD} https://api.example.com/v1",
    f"curl -u 'alice:{PASSWORD}' https://api.example.com/v1",
    f'curl -s -u "alice:{PASSWORD}" https://api.example.com/v1',
    f"curl -u 'alice:{PASSWORD} with a space' https://api.example.com/v1",
    f"https://alice:{PASSWORD}@example.com/repo.git",
    f"git clone https://alice:{PASSWORD}@example.com/repo.git /tmp/x",
    f"postgres://app:{PASSWORD}@db.internal:5432/app",
    f"https://{PASSWORD}{PASSWORD}@sentry.example.com/12",
    f"Authorization: Basic {PASSWORD}=",
    f"curl -H 'Authorization: Basic {PASSWORD}' https://api.example.com/",
    f'{{"Authorization": "Basic {PASSWORD}"}}',
    f"Proxy-Authorization: Basic {PASSWORD}",
    f"authorization: {PASSWORD}",
    f"passwords: {PASSWORD}",
    f"credentials={PASSWORD}",
    f"secrets: {PASSWORD}",
])
def test_a_login_by_where_it_sits_is_removed(text):
    assert PASSWORD not in mod.of_text(text)
    assert mod.PLACEHOLDER in mod.of_text(text)


@pytest.mark.parametrize("text", [
    "sort -u names.txt", "curl -u alice https://api.example.com/v1", "ls --user-dirs", "pip install -U requests",
    "see the basic information about the plan", "https://example.com/a@b", "https://example.com/?next=a@b", "git@git.example.com:org/repo.git",
    "ssh://git@git.example.com/org/repo.git", "mailto:alice@example.com", "an authorization header was sent",
])
def test_text_that_only_looks_like_a_login_is_left_alone(text):
    assert mod.of_text(text) == text


def test_a_url_login_leaves_the_host_so_the_line_still_says_where_it_went():
    assert mod.of_text(f"git clone https://alice:{PASSWORD}@example.com/repo.git") == "git clone https://[redacted]@example.com/repo.git"


BEARERS = {"OPENASSIST_API_TOKEN": SHAPELESS, "OPENASSIST_CELL_TOKEN": SHAPELESS[::-1]}


@pytest.mark.parametrize("text", [
    "", "plain words", f"sent {SHAPELESS} and {SHAPELESS[::-1]}", "ghp_aaaaaaaaaaaaaaaaaaaa", f"curl -u a:{PASSWORD} x", f"bearer {SHAPELESS}",
])
def test_a_scrubber_answers_what_redact_answers(text):
    assert mod.scrubber(BEARERS)(text) == mod.redact(text, BEARERS)
    assert mod.scrubber(None)(text) == mod.redact(text, None)


def test_a_scrubber_works_the_exact_values_out_once_and_a_repeated_string_costs_one_pass(monkeypatch):
    """`redact` on each of ten thousand small strings of one row took 0.4 s."""
    passes: list[str] = []
    real = mod.of_text
    monkeypatch.setattr(mod, "of_text", lambda text: passes.append(text) or real(text))
    worked: list[int] = []
    real_values = mod._exact_values
    monkeypatch.setattr(mod, "_exact_values", lambda headers: worked.append(1) or real_values(headers))
    scrub = mod.scrubber(BEARERS)
    out = [scrub(word) for word in ["a", "b", "a", "a", "b", f"x {SHAPELESS}"] * 1000]
    assert worked == [1], "the exact values were worked out again"
    assert sorted(passes) == sorted(["a", "b", f"x {mod.PLACEHOLDER}"]), "a string seen before went through the shapes again"
    assert out[:6] == ["a", "b", "a", "a", "b", f"x {mod.PLACEHOLDER}"]
