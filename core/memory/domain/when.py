"""When a question asks about: the days it names (`Window`) or the time before a change (`Before`). Rules only; `today` is passed in.

`parse` reads "last week", "in March", "two days ago" as a `Window` of whole days, and "before X",
"originally", "her old job" as a `Before`. An unknown phrase is `None`: the window is a lens on ranking,
never a wall. A month, season or weekday named alone is the last one on or before `today`. Ends are
inclusive ISO dates; `tests/memory/test_when.py` is the table of phrasings.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from types import MappingProxyType

__all__ = ["Window", "Before", "Asked", "parse", "asked"]


@dataclass(frozen=True)
class Window:
    """The days `since` to `until`, both inclusive (ISO dates); `None` is an open end. `said` is the phrase of the question that named them."""

    since: str | None
    until: str | None
    said: str = ""

    def holds(self, day: str | None) -> bool:
        """Whether `day` (an ISO date, or a stamp that opens with one) falls inside; an undated claim never does."""
        if not day or len(day) < 10:
            return False
        day = day[:10]
        return (self.since is None or self.since <= day) and (self.until is None or day <= self.until)

    def named_in(self, text: str) -> bool:
        """Whether `text` names this window in the question's own words: a claim says when its event was."""
        core = _PREPOSITIONS.sub("", self.said).strip()
        return bool(core) and re.search(rf"(?<!\w){re.escape(core)}(?!\w)", text or "", re.IGNORECASE) is not None


@dataclass(frozen=True)
class Before:
    """A question about what held before a change: `anchor` is the words after "before" (none for "originally").

    `within` is the window an anchor that is a time names ("before October"), else `None`."""

    anchor: tuple[str, ...]
    said: str = ""
    within: Window | None = None


@dataclass(frozen=True)
class Asked:
    """What a search reads of a question's time: the `window` the lens favours, and whether superseded claims are eligible (`history`)."""

    window: Window | None = None
    history: bool = False


_MONTHS: Mapping[str, int] = MappingProxyType({name.lower(): i for i, name in enumerate(calendar.month_name) if name} | {"sept": 9})
_MONTH = r"(?P<month>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")"
_WEEKDAYS: Mapping[str, int] = MappingProxyType({name.lower(): i for i, name in enumerate(calendar.day_name)})
_WEEKDAY = r"(?P<weekday>" + "|".join(_WEEKDAYS) + r")"
_NUMBERS: Mapping[str, int] = MappingProxyType({"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12, "a couple of": 2, "couple of": 2, "a few": 3, "few": 3})
_N = r"(?P<n>\d{1,3}|" + "|".join(sorted(map(re.escape, _NUMBERS), key=len, reverse=True)) + r")"
_UNIT = r"(?P<unit>day|week|month|year)s?"
_YEAR = r"(?P<year>(?:19|20)\d\d)"
_ISO = r"(?P<iso>\d{4}-\d{2}-\d{2})"
#: The northern seasons, by month: spring is March to May.
_SEASONS: Mapping[str, tuple[int, int]] = MappingProxyType({"spring": (3, 5), "summer": (6, 8), "autumn": (9, 11), "fall": (9, 11), "winter": (12, 2)})
_SEASON = r"(?P<season>spring|summer|autumn|fall|winter)"
#: A time a phrase can name as its object: "since <it>", "before <it>", "in <it>".
_NAMED = (rf"(?:{_ISO}|(?:the\s+)?{_MONTH}(?:\s+(?:of\s+)?{_YEAR})?|(?P<whole>(?:19|20)\d\d)|(?:the\s+|last\s+|this\s+)?{_SEASON}"
          r"|(?P<rel>(?:this|last|next) (?:week|month|year)))")
_A_UNIT_FOLLOWS = r"(?! (?:\d+ |few |a few |couple of |a couple of )?(?:day|week|month|year))"

#: Patterns with the days they name, first match wins, longer phrases first. `_LEADING` are read before
#: a `Before` is looked for, since they hold "before" but name days.
_LEADING = ((r"\bthe day before yesterday\b", "day-2"), (r"\bthe (?P<unit>week|month|year) before last\b", "before-last"),
            (r"\bearlier (?:this|today)(?: (?P<unit>week|month|year))?\b", "to-date"))
_WINDOWS = (
    (r"\b(?:yesterday|last night)\b", "day-1"),
    (r"\b(?:today|this (?:morning|afternoon|evening)|tonight)\b", "day-0"),
    (rf"\b{_N} {_UNIT} (?:ago|back)\b", "ago"),
    (rf"\b(?:in |over |during |within )?the (?:past|last) (?:{_N} )?{_UNIT}\b", "past"),
    (r"\b(?:over|at|on|during) the weekend\b|\b(?:last|this past|past) weekend\b", "weekend"),
    (r"\bthis weekend\b", "weekend-coming"),
    (rf"\b(?:last|on) {_WEEKDAY}\b", "weekday"),
    (rf"\b(?:since|from) {_NAMED}", "since"),
    (rf"\b(?:until|till|through|up to) {_NAMED}", "until"),
    (rf"\bafter {_NAMED}", "after"),
    (rf"\b(?:back in|in|during|over|on) {_NAMED}", "in"),
    (r"\b(?P<rel>(?:this|last|next) (?:week|month|year))\b", "in"),
    (rf"\b(?:this|last) {_SEASON}\b", "in"),
    (rf"\b{_MONTH} {_YEAR}\b", "in"),
)
_LEADING_RE = tuple((re.compile(p, re.IGNORECASE), kind) for p, kind in _LEADING)
_WINDOWS_RE = tuple((re.compile(p, re.IGNORECASE), kind) for p, kind in _WINDOWS)

#: "before <anchor>": the anchor runs to the end of the clause.
_BEFORE_ANCHOR = re.compile(r"\bbefore\b(?P<anchor>[^?.!,;:]*)", re.IGNORECASE)
#: Other words asking what held before a change. "old", "previous", "former" count only between a
#: determiner and a noun; "in the past" and "earlier" not before a span ("in the past week").
_BEFORE_CUES = re.compile(
    rf"\b(?:used to|originally|initially|at first|previously|formerly|in the past{_A_UNIT_FOLLOWS}|earlier"
    r"|(?:first|once)(?= (?:planned|booked|set|scheduled|agreed))"
    r"|(?:(?<=\bmy )|(?<=\bher )|(?<=\bhis )|(?<=\bour )|(?<=\btheir )|(?<=\byour )|(?<=\bthe ))(?:old|previous|former|prior)(?= \w)"
    r"|at the (?:start|beginning) of the (?:year|month)|the (?:year|month|week) before)\b", re.IGNORECASE)
#: Words that ask about now: "what does the old landlord do now" asks about the landlord today, whatever "old" says.
_NOW = re.compile(r"\b(?:now|currently|these days|nowadays|at the moment|at present|anymore|any more)\b", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z0-9']+")
#: The words before a time that are not the time: "in March" is named by a claim that says "March".
_PREPOSITIONS = re.compile(r"^(?:(?:back in|in|during|over|on|at|within|since|from|until|till|through|up to|after|the)\s+)+", re.IGNORECASE)

_ARTICLES = frozenset({"the", "a", "an"})


def _n(text: str | None) -> int:
    if not text:
        return 1
    return int(text) if text.isdigit() else _NUMBERS[text.lower()]


def _month(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _shift_month(year: int, month: int, by: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + by
    return index // 12, index % 12 + 1


def _season(name: str, today: date) -> tuple[date, date]:
    """The last `name` season that began on or before `today`."""
    first, last = _SEASONS[name]
    if first > last:                    # winter runs over the new year
        year = today.year if today.month >= first else today.year - 1
        return date(year, first, 1), _month(year + 1, last)[1]
    year = today.year if today.month >= first else today.year - 1
    return date(year, first, 1), _month(year, last)[1]


def _week(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def _unit_span(unit: str, day: date) -> tuple[date, date]:
    """The calendar week, month or year that holds `day`."""
    if unit == "week":
        return _week(day)
    if unit == "month":
        return _month(day.year, day.month)
    return date(day.year, 1, 1), date(day.year, 12, 31)


def _units_ago(n: int, unit: str, today: date) -> tuple[date, date]:
    """The day, calendar week, month or year `n` of them before today's."""
    if unit == "day":
        day = today - timedelta(days=n)
        return day, day
    if unit == "week":
        return _week(today - timedelta(weeks=n))
    if unit == "month":
        return _month(*_shift_month(today.year, today.month, -n))
    return date(today.year - n, 1, 1), date(today.year - n, 12, 31)


def _relative(rel: str, today: date) -> tuple[date, date]:
    which, _, unit = rel.lower().partition(" ")
    by = {"this": 0, "last": -1, "next": 1}[which]
    if unit == "week":
        return _week(today + timedelta(weeks=by))
    if unit == "month":
        return _month(*_shift_month(today.year, today.month, by))
    return date(today.year + by, 1, 1), date(today.year + by, 12, 31)


def _named(match: re.Match[str], today: date) -> tuple[date, date] | None:
    """The days a `_NAMED` time covers: an ISO day, a month (the last one so named when no year is given), a year, a season, this or last week, month or year."""
    found = match.groupdict()
    if found.get("iso"):
        try:
            day = date.fromisoformat(found["iso"])
        except ValueError:
            return None
        return day, day
    if found.get("month"):
        month = _MONTHS[found["month"].lower()]
        if found.get("year"):
            return _month(int(found["year"]), month)
        return _month(today.year if month <= today.month else today.year - 1, month)
    if found.get("season"):
        return _season(found["season"].lower(), today)
    if found.get("whole"):
        return date(int(found["whole"]), 1, 1), date(int(found["whole"]), 12, 31)
    if found.get("rel"):
        return _relative(found["rel"], today)
    return None


def _to_date(match: re.Match[str], today: date) -> tuple[date, date]:
    unit = (match.group("unit") or "day").lower()
    return (today if unit == "day" else _unit_span(unit, today)[0]), today


def _past(match: re.Match[str], today: date) -> tuple[date, date]:
    days = {"day": 1, "week": 7, "month": 30, "year": 365}[match.group("unit").lower()] * _n(match.group("n"))
    return today - timedelta(days=days), today


def _weekend(saturday: date) -> tuple[date, date]:
    return saturday, saturday + timedelta(days=1)


def _weekday(match: re.Match[str], today: date) -> tuple[date, date]:
    day = today - timedelta(days=(today.weekday() - _WEEKDAYS[match.group("weekday").lower()]) % 7 or 7)
    return day, day


Days = Callable[[re.Match[str], date], tuple[date, date]]

#: The days each kind of phrase that counts from today names.
_FROM_TODAY: Mapping[str, Days] = MappingProxyType({
    "day-0": lambda m, today: (today, today),
    "day-1": lambda m, today: (today - timedelta(days=1),) * 2,
    "day-2": lambda m, today: (today - timedelta(days=2),) * 2,
    "before-last": lambda m, today: _units_ago(2, m.group("unit").lower(), today),
    "to-date": _to_date,
    "ago": lambda m, today: _units_ago(_n(m.group("n")), m.group("unit").lower(), today),
    "past": _past,
    "weekend": lambda m, today: _weekend(today - timedelta(days=(today.weekday() - 5) % 7)),
    "weekend-coming": lambda m, today: _weekend(today + timedelta(days=(5 - today.weekday()) % 7) if today.weekday() < 5 else today - timedelta(days=today.weekday() - 5)),
    "weekday": _weekday,
})


def _days(match: re.Match[str], kind: str, today: date) -> tuple[date | None, date | None] | None:
    """The first and last day a matched phrase of `kind` names; `None` at an open end, or no days at all for a name that is no date ("2026-02-30")."""
    if kind in _FROM_TODAY:
        return _FROM_TODAY[kind](match, today)
    span = _named(match, today)
    if span is None:
        return None
    first, last = span
    if kind == "since":
        return first, today
    if kind == "until":
        return None, last
    if kind == "after":
        return last + timedelta(days=1), None
    return first, last


def _window(text: str, patterns: tuple[tuple[re.Pattern[str], str], ...], today: date) -> Window | None:
    for pattern, kind in patterns:
        for match in pattern.finditer(text):
            days = _days(match, kind, today)
            if days is not None:
                first, last = days
                return Window(first.isoformat() if first else None, last.isoformat() if last else None, match.group(0).strip())
    return None


def _before(text: str, today: date) -> Before | None:
    if _NOW.search(text):
        return None
    anchored = _BEFORE_ANCHOR.search(text)
    if anchored:
        rest = anchored.group("anchor").strip()
        named = re.fullmatch(_NAMED, rest, re.IGNORECASE)
        span = _named(named, today) if named else None
        if span is not None:
            return Before((), "before", Window(None, (span[0] - timedelta(days=1)).isoformat()))
        return Before(tuple(w for w in (w.lower() for w in _WORD.findall(rest)) if w not in _ARTICLES), "before")
    cue = _BEFORE_CUES.search(text)
    return Before((), cue.group(0).strip()) if cue else None


def parse(text: str, today: str | date) -> Window | Before | None:
    """The time `text` asks about, read against `today` (an ISO date): a `Before` when it asks what held before a change, a `Window` when it names days, `None` when it names no time."""
    now = today if isinstance(today, date) else date.fromisoformat(today[:10])
    text = " ".join((text or "").split())
    return _window(text, _LEADING_RE, now) or _before(text, now) or _window(text, _WINDOWS_RE, now)


def asked(text: str, today: str | date, *, since: str | None = None, until: str | None = None, history: bool = False) -> Asked:
    """The time a search reads: `since`/`until` when given, else the question's window; `history` when asked or implied."""
    found = parse(text, today)
    window = found.within if isinstance(found, Before) else found
    if since or until:
        window = Window(since or None, until or None)
    return Asked(window, history or isinstance(found, Before))
