"""What a platform can do (`Limits`), who the bot is once connected (`Identity`), the token it connects with (`Secret`), the refusal an
optional method raises where the platform has no such thing (`NotSupported`), and a connect's refusal of the token itself (`BadToken`)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["BadToken", "Identity", "Limits", "NotSupported", "Secret"]


@dataclass(frozen=True)
class Limits:
    """`max_chars` per message; `min_edit_s` between edits of one message. A False flag means the method raises `NotSupported` and the app
    degrades: no edits is one final message, no buttons is deny-only text and the link, no threads is one session per chat. A platform with no
    typing indicator answers `typing` with `ok` and does nothing."""

    max_chars: int
    min_edit_s: float
    edits: bool = True
    buttons: bool = True
    threads: bool = True
    files: bool = True


@dataclass(frozen=True)
class Identity:
    """The bot as the platform names it after a connect. It carries no token."""

    bot_user_id: str
    application_id: str
    bot_name: str
    scopes_seen: tuple[str, ...] = ()
    intents: tuple[str, ...] = ()
    #: The owner's 1:1 DM with the bot, when `connect` was asked for it (`owner_id`) and the platform names one.
    owner_dm: str = ""


class Secret:
    """A token on its way from the vault into one adapter's connect. Its value is read by `reveal()` alone and never printed."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(***)"

    __str__ = __repr__


class NotSupported(Exception):  # noqa: N818 - the name is the sentence an adapter raises
    """The platform has no such thing (see `Limits`)."""


class BadToken(Exception):  # noqa: N818 - the name is what the platform said
    """The platform refused the token at login: the owner copies it again. Never carries the token or the SDK's text."""
