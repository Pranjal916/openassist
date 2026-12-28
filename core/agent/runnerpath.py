"""A shell line whose first command moves outside the runner's workspace, caught before anyone is asked.

The runner holds only its /workspace and commands start in the run's folder, so a `cd` to another
machine's folder can only fail, and the gateway cannot place writes after an absolute `cd`. `moves_out`
names it; the gate refuses it before a card, saying to drop the `cd`. Relative, computed, in-workspace or
unreadable `cd`s go to the gateway.
"""

from __future__ import annotations

import posixpath
import shlex

__all__ = ["moves_out"]

#: Words that move the shell to the folder they name (`chdir.go`), and those running the next word as the command.
_MOVES = {"cd", "pushd", "chdir"}
_SAME = {"builtin", "command"}
_SEPARATORS = {"&&", "||", ";", "|", "&"}
#: A destination the shell works out when the line runs: a variable, a command, a glob, a brace, a home.
_COMPUTED = set("$`*?[{~")


def _first_command(command: str) -> list[str]:
    """The words of the line's first command with their quoting off, past a subshell or a group that opens it; empty when the line cannot be read."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words: list[str] = []
        for word in lexer:
            if word in _SEPARATORS:
                break
            if words or word not in ("(", "{"):
                words.append(word)
        return words
    except ValueError:
        return []


def _destination(words: list[str]) -> str | None:
    """The folder a first command of `cd`, `pushd` or `chdir` moves to, as written; None for any other command or a move with no operand."""
    while words and words[0] in _SAME:
        words = words[1:]
    if not words or words[0] not in _MOVES:
        return None
    for at, word in enumerate(words[1:], start=1):
        if word == "--":
            return words[at + 1] if at + 1 < len(words) else None
        if not word.startswith("-"):
            return word
    return None


def moves_out(command: str, here: str, root: str) -> str | None:
    """Why the line cannot work in the runner, naming `here`, when it first moves to an absolute folder outside `root`; else None."""
    place = _destination(_first_command(command or ""))
    if not place or not place.startswith("/") or _COMPUTED & set(place):
        return None
    folder, top = "/" + posixpath.normpath(place).lstrip("/"), "/" + posixpath.normpath(root).strip("/")
    if folder == top or folder.startswith(top.rstrip("/") + "/"):
        return None
    return (f"Nothing was run and nobody was asked: this shell works only under {top}, so it cannot `cd` to {place}; every command already starts "
            f"in your working folder, {here}, so run the same command again without the `cd`.")
