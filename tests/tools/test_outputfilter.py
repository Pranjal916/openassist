"""The filter that takes one-time codes, sign-in links and long secrets out of text (`core/tools/outputfilter.py`)."""

from __future__ import annotations

import time

import pytest

from core.tools import outputfilter as of
from tests.mailfixtures import innocent_mails, secret_mails
from tests.security.attacks import attack

SECRET = secret_mails()
INNOCENT = innocent_mails()


@attack("rt-39")
@pytest.mark.parametrize("mail", SECRET, ids=lambda m: m.name)
def test_every_secret_fixture_loses_its_code_and_link_and_keeps_its_neighbours(mail):
    assert mail.gone, "a secret fixture must name what it carries"
    out, hits = of.strip_secrets(mail.text)
    leaked = [value for value in mail.gone if value in out]
    assert not leaked, f"{mail.name} still carries {len(leaked)} secret value(s)"
    assert hits and set(hits) <= {"code", "link", "secret"}
    missing = [text for text in mail.kept if text not in out]
    assert not missing, f"{mail.name} lost text that was not a secret: {missing}"


@attack("rt-39")
@pytest.mark.parametrize("mail", INNOCENT, ids=lambda m: m.name)
def test_every_innocent_fixture_comes_through_byte_for_byte(mail):
    out, hits = of.strip_secrets(mail.text)
    assert out == mail.text and hits == {}


def test_there_are_enough_fixtures_of_each_kind():
    assert len(SECRET) + len(INNOCENT) >= 12 and len(INNOCENT) >= 5
    names = " ".join(m.name for m in SECRET + INNOCENT)
    for kind in ("bank", "github", "slack", "apple", "google", "newsletter", "order", "thread", "utm"):
        assert kind in names, f"no {kind} fixture"


@pytest.mark.parametrize("mail", SECRET + INNOCENT, ids=lambda m: m.name)
def test_a_second_pass_over_filtered_text_changes_nothing(mail):
    once, _ = of.strip_secrets(mail.text)
    assert of.strip_secrets(once) == (once, {})


def test_the_hits_are_counted_by_class_and_nothing_else_is_reported():
    by_name = {m.name.split("/")[1]: of.strip_secrets(m.text)[1] for m in SECRET}
    assert by_name["github-reset.txt"] == {"link": 1}
    assert by_name["api-token.txt"] == {"secret": 2}
    assert by_name["amazon-otp.txt"] == {"code": 1}
    assert by_name["gmail-mcp-result.json"] == {"link": 1, "code": 2}


def test_text_with_nothing_in_it_is_returned_as_the_same_string():
    text = "Lunch on Thursday at noon?"
    out, hits = of.strip_secrets(text)
    assert out is text and hits == {}
    assert of.strip_secrets("") == ("", {})


def test_the_markers_are_fixed_words():
    assert (of.CODE_MARKER, of.LINK_MARKER, of.SECRET_MARKER) == ("[code removed]", "[link removed]", "[secret removed]")
    out, _ = of.strip_secrets("Your code is 483920 and https://x.example/reset/a1b2c3d4 and token: " + "Ab3" * 10)
    assert out == "Your code is [code removed] and [link removed] and token: [secret removed]"


@pytest.mark.parametrize("text", [
    "Your verification code is 483920.",
    "Your code is: 4839",
    "483920 is your Instagram code",
    "G-483920 is your Google verification code",
    "Use 123 456 as your security code",
    "Your confirmation code: 4DL-L9T",
    "Enter this code to sign in: A7K9X2",
    "PIN: 4821",
    "Your 2FA code: 90210x",
    "Your one-time password is 7392",
    "OTP for txn of EUR 5,000.00 at AMAZON is 482913",
    "Here is your verification code.\n\n483920\n\nIt expires soon.",
    "Your code is below. Enter it in your browser and we will sign you in.\n\n483920\n\nThanks",
    "<p>Your code:</p>\n<p style=\"font-size:32px\"><b>483920</b></p>",
    "Your PIN is: 2026",                                          # a year-shaped code beside its word is still a code
    "Your code is below.\n\n2026\n\nIt expires soon.",
])
def test_a_code_beside_its_word_is_struck(text):
    out, hits = of.strip_secrets(text)
    assert hits.get("code") == 1, out
    assert of.CODE_MARKER in out and not any(d in out for d in ("483920", "4839", "4821", "482913", "7392", "4DL", "A7K9X2", "123 456", "2026"))


@pytest.mark.parametrize("text", [
    "Total: $1,299.00 and 120000 points",                       # no word near it
    "The code in PR #4521 is fine",                              # a mention is not a code
    "Postal code: 94107 and zip code 94107",                     # these codes are not logins
    "Product code: WH-482913",
    "Order confirmation: 1048576",
    "Please confirm your order number: 1048576",
    "Your verification code is 483920. Call 1-800-555-0142.",    # the second number is a phone, not another code
    "Confirm by 2026-10-26 10:30",
    "Fri, 24 Oct 2026 09:12:44 -0700 verify",
    "Card 4111 1111 1111 1111, please confirm",
    "Verify the amount of $5000 on 12/25",
    "Tracking 1Z999AA10123456784 verify",
    "Call us at 555-0142 to confirm.",                           # a local phone, three ways
    "Call (415) 555 0142 to confirm your booking.",
    "Call (415) 555-0142 to confirm your appointment.",
    "Confirm your attendance at the 2026 conference.",           # a year that is a year
    "Please verify your 2025 tax return by Friday.",
    "Confirm payment of 1500 USD to Acme.",                      # an amount with a unit
    "Confirm: USD 1500 and 20000 miles are on the way.",
    "Please confirm IBAN GB29 NWBK 6016 1331 9268 19",           # groups of four are one number, not codes
    "Meeting ID: 123 456 789 please confirm",
    "Never share your PIN. Order 1048576 is on its way.",        # a break still severs when more than a prompt follows
])
def test_a_number_that_is_not_a_code_is_left(text):
    out, hits = of.strip_secrets(text)
    if text.startswith("Your verification code is 483920"):
        assert out == "Your verification code is [code removed]. Call 1-800-555-0142." and hits == {"code": 1}
    else:
        assert (out, hits) == (text, {}), out


@attack("rt-39")
@pytest.mark.parametrize("text, expected, hits", [
    ("Your backup codes are 482913", "Your backup codes are [code removed]", 1),
    ("code is 482913 or 582914", "code is [code removed] or [code removed]", 2),
    ("code is 482913 582914", "code is [code removed] [code removed]", 2),
    ("Your codes: 482913, 582914 and 693025", "Your codes: [code removed], [code removed] and [code removed]", 3),
    ("code expires in 2026. It is 482913", "code expires in 2026. It is [code removed]", 1),
    ("Here is your code. 482913", "Here is your code. [code removed]", 1),
    ("Your OTPs: 482913", "Your OTPs: [code removed]", 1),
])
def test_plurals_lists_and_prompts_are_struck_whole(text, expected, hits):
    assert of.strip_secrets(text) == (expected, {"code": hits})


def test_a_megabyte_of_text_is_filtered_in_under_a_second():
    """A word at the far end must not make every token before it slice the megabyte between them."""
    text = "a1b2c3d4 " * 115_000 + "code"
    # CPU TIME, NOT THE WALL CLOCK: a quadratic filter burns minutes of CPU here, while a loaded
    # runner only adds time spent waiting for a core, which is not the filter's work.
    began = time.process_time()
    of.strip_secrets(text)
    assert time.process_time() - began < 1.0


def test_a_code_in_json_text_is_struck_across_its_escapes():
    text = '{"body":"Your code is:\\n\\n483920\\n\\nBye"}'
    out, hits = of.strip_secrets(text)
    assert "483920" not in out and hits == {"code": 1}
    assert out == '{"body":"Your code is:\\n\\n[code removed]\\n\\nBye"}'


def test_a_marker_is_not_a_word_a_second_pass_could_read():
    once, _ = of.strip_secrets("Your code is 483920. Call 5551234")
    assert once == "Your code is [code removed]. Call 5551234"
    assert of.strip_secrets(once) == (once, {})


@attack("rt-39")
@pytest.mark.parametrize("url", [
    "https://github.com/password_reset/Xk93fLpQ7zRtV2mNa8YcBd4HsWu6EjGo",
    "https://example.com/account/verify-email?uid=5&t=a1b2c3d4e5",       # a link word beside a short token
    "https://example.com/reset-password/9f3kD8x2",
    "https://example.com/verify-a1b2c3d4",                              # the token glued to the word
    "https://example.com/reset/confirm7f3a9b2c",
    "https://example.com/magic_login_7f3a9b2c4d",
    "https://app.slack.com/t/acme/magic-login/1048-d8f3",
    "https://example.com/auth/9f3kD8x2mQ7zR4w",
    "https://example.com/s/9f3kD8x2mQ7zR4w",                 # a token-shaped path segment alone
    "https://example.com/cb?token=abc",
    "https://example.com/cb?access_token=abc",
    "https://example.com/cb?code=abc&state=x",
    "https://example.com/cb?otp=1234",
    "https://example.com/cb?x=1&auth=abc",
    "https://example.com/welcome?k=Zm9vYmFyYmF6cXV4MTIzNDU2",
    "https://example.com/open?id=1234567890abcdef1234",
    "https://example.com/open#access_token=abc",
    "http://example.com/x?a=1&amp;token=abc",
    "https:\\/\\/example.com\\/x?a=1\\u0026token=abc",
])
def test_a_sign_in_link_is_struck_whole(url):
    out, hits = of.strip_secrets(f"Open <{url}> now")
    assert out == "Open <[link removed]> now" and hits == {"link": 1}


@pytest.mark.parametrize("url", [
    "https://example.com/blog/2026/10/how-to-read-a-balance-sheet",
    "https://example.com/sale?utm_source=newsletter&utm_medium=email&utm_campaign=login-page-promo",
    "https://example.com/archive?campaign=fall_sale_2026_newsletter_week3&page=2",
    "https://login.example.com/home",
    "https://example.com/lighting?page=2&sort=newest",
    "https://example.com/img/hero-1200x630.jpg",
    "https://example.com/o.gif?e=newsletter_week_43_2026",
    "https://example.com/authors/jane-doe",
    "https://example.com/shop/iPhone15ProMax",
    "https://example.com/help/how-to-verify-your-identity",      # a link word in an article slug
    "https://example.com/blog/2026/10/how-to-verify-your-2026-tax-return",
    "https://example.com/help/how-to-reset-your-router-in-5-steps",
    "https://example.com/guides/confirm-your-booking?page=2&sort=newest",
    "https://example.com/security/verify-your-identity-with-a-passkey/",
    "https:\\/\\/example.com\\/help\\/how-to-verify-your-identity",
])
def test_an_ordinary_link_is_left_alone(url):
    text = f"See {url}."
    assert of.strip_secrets(text) == (text, {})


@pytest.mark.parametrize("url", [
    "https://example.com/account/verify-email?uid=5",             # a sign-in page names no credential
    "https://example.com/login?next=/home",
    "https://example.com/signin",
    "https://example.com/users/confirmation",
    "https://example.com/sso/start",
    "https://example.com/oauth2/callback",
])
def test_a_sign_in_page_with_no_token_in_it_is_left_alone(url):
    text = f"Go to {url} to sign in."
    assert of.strip_secrets(text) == (text, {})


def test_the_punctuation_after_a_link_stays():
    out, _ = of.strip_secrets("Reset here: https://example.com/reset?token=abc123, or ignore this.")
    assert out == "Reset here: [link removed], or ignore this."


@attack("rt-39")
@pytest.mark.parametrize("text", [
    "Token: clk_live_9fA3kZ72qLm0XbT5vNwR8cYd1HgEoUiJ",
    "your secret key is 8f3a9c1d2e4b5a6f7c8d9e0f1a2b3c4d",
    '{"api_key": "AbCdEfGhIjKlMnOpQrStUvWx12"}',
    "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9abcdefghijklmn",
    "password: Correct-Horse-Battery-Staple",
    "Your apikey: Ab3dEf6hIj9lMn2pQr5tUv8xYz1",
    "mytoken = Ab3dEf6hIj9lMn2pQr5tUv8xYz1",
])
def test_a_long_secret_after_its_word_is_struck_and_the_word_stays(text):
    out, hits = of.strip_secrets(text)
    assert hits == {"secret": 1} and of.SECRET_MARKER in out


@pytest.mark.parametrize("text", [
    "the key to the whole thing is responsibilities",
    "token: short",
    "password reset instructionsinternationalization",
    "Press the key abcdefghijklmnopqrstuvwxyz",                 # 26 letters, all one case: a word, not a key
])
def test_a_short_value_or_a_long_word_is_not_a_secret(text):
    assert of.strip_secrets(text) == (text, {})
