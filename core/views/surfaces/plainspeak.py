"""Failures said in this product's own voice, not in somebody else's.

**The complaint.** A user opened the control centre and read `the engine reported:
Claude usage limit reached. Your limit will reset at 9:10pm.` The sentence is true, and it
is not ours: it has another product's name in it, no subject, and no next step, on the one
surface whose entire job is telling them what needs them. That is what a raw stderr looks like
when it reaches a screen — `core.agent.loop.run.explain_note` recognises the caps this project sets and
falls through to `the engine reported: {note}` for everything else, which is every failure
that came from outside.

**What this is and is not.** It classifies the shapes that ACTUALLY OCCUR — taken from
recorded failures, not imagined — and says each one in a
sentence with a subject and a consequence. It is not a general error translator, and it does
not try: an unrecognised note passes through untouched and unclaimed, because inventing a
friendly sentence for a failure nobody has classified is how a screen ends up confidently
wrong about what went wrong.

**The READ path only, and that is a decision rather than an omission.** The obvious move was
to call this from `core.agent.loop.run.explain_note` as well, so future rows are written in words. It is
the wrong end of the wire: what that function returns is STORED, and a translation written to
disk destroys the exception class, the provider's own code and the stack it arrived with,
permanently. The read path can always translate; the write path can never un-translate. So
the record stays faithful and `core.views.surfaces.activity` does the speaking — where the audience is the
owner rather than whoever is diagnosing it, and where the original is kept beside the
sentence anyway. It also means rows ALREADY on disk read correctly, with no migration.

**The raw text is kept, never deleted.** Every caller is expected to carry the original
somewhere a reader can open — the operations detail keeps it, the card folds it away. A
classifier that swallows what it did not understand is a classifier nobody can debug.
"""
from __future__ import annotations

import re

__all__ = ["failure_sentence", "SHAPES"]

#: `(pattern, sentence)`, first match wins. Ordered most specific first, because a
#: rate-limit note and a session-limit note both mention limits and only one of them is
#: about the plan window.
#:
#: Each sentence NAMES A SUBJECT AND A CONSEQUENCE. "Claude usage limit reached" says what
#: happened to a system the reader does not operate; "the plan's usage window is
#: full — work resumes when it resets" says what happened to the reader's work and what follows. A
#: `{when}` group is filled from the match where the raw text carried a time.
SHAPES: tuple[tuple[re.Pattern[str], str], ...] = (
    # NO SENTENCE HERE MAY PROMISE AN ACT. Three of these did — a retry, a resume, and a
    # "nothing was written" safety claim — and all three were false, because the only retry
    # in the product is the scheduler's and the window guard exists to STOP the resume.
    # Raw stderr was at least true; speaking in our own voice was meant to stop showing
    # another product's sentence, not to start inventing reassurance. Say what happened and
    # what it means; say what to DO only where a person is the one who does it.
    (re.compile(r"usage limit reached.*?reset(?:s)?\s+at\s+([0-9][^.\n]*)", re.I),
     "The plan's usage window is full. It reopens at {0}; this run stopped where it "
     "was and was not restarted."),
    (re.compile(r"usage limit reached", re.I),
     "The plan's usage window is full. This run stopped where it was and was not "
     "restarted."),
    (re.compile(r"\b429\b|rate[_ ]?limit", re.I),
     "The model provider asked us to slow down. If it keeps happening, something is running "
     "more often than intended."),
    (re.compile(r"stream ended with no result event", re.I),
     "The model's connection ended before it answered. What it had already done is in the "
     "run's own record."),
    (re.compile(r"\[Errno 2\]|No such file or directory", re.I),
     "Something this run needed is no longer on disk — a directory moved or was deleted "
     "after the work was scheduled."),
    # A CONNECTION THAT TIMED OUT IS NOT OUR CAP, and must be caught above the general
    # timeout or it reads as one — pointing the reader at a setting to raise when the real
    # answer is that a service was not there.
    (re.compile(r"(?:connect(?:ion)?|read|socket|handshake)\s+timed?\s?out"
                r"|timed out (?:connecting|while connecting|waiting for (?:a )?"
                r"(?:connection|response))", re.I),
     "A service this run depends on stopped answering. That is the service, not a limit "
     "set here."),
    (re.compile(r"\b(?:timed out|timeout)\b", re.I),
     "This took longer than its time limit and was stopped. The limit is a setting, not a "
     "fault."),
    (re.compile(r"connection refused|failed to connect|ECONNREFUSED", re.I),
     "A service this run depends on was not answering. Check it is running before asking "
     "again."),
    (re.compile(r"\b(?:401|403|unauthorized|forbidden)\b", re.I),
     "A credential was refused. Nothing was spent and nothing was changed."),
)


def failure_sentence(note: str) -> tuple[str, bool]:
    """`(sentence, recognised)` for a runner's failure note.

    Returns the note UNCHANGED with `recognised=False` when nothing matches, and the flag is
    the point rather than a nicety: a caller that cannot tell a translation from a
    passthrough will present raw stderr as though the product had chosen those words. The
    two want different treatment on screen — one is an explanation, the other is evidence.
    """
    text = (note or "").strip()
    if not text:
        return "", False
    for pattern, sentence in SHAPES:
        found = pattern.search(text)
        if found:
            return (sentence.format(*found.groups()) if found.groups() else sentence), True
    return text, False
