"""The skills registry: what a skill is here, and what makes one safe to load.

The judgement stays the owner's, the labour does not: a review verdict is stored against the skill's exact
content and the loader refuses anything without one, never recomputing unless a byte changes.

Identity is a sha256 over every file, not a name or version: the Agent Skills format has no validated version,
so a version key would be a claim. Trust the content, never the publisher: verified publishers have shipped
malicious skills, and a hash is a fact about what.

This module neither materializes into a run nor decides policy: it is the substrate and the gate predicate.
Enabling is separate from installing, so one keystroke never puts a downloaded skill into every run.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from core import datadir
from core.security import rails as policy_mod
from core.skills import bundled as bundled_mod
from core.skills import frontmatter

log = logging.getLogger(__name__)

__all__ = [
    "Skill", "Gate", "SOURCES", "bundle_sha256", "read_skill", "discover",
    "register", "set_enabled", "unregister", "waiting", "machine_grants", "get", "all_skills", "gate",
    "root", "CVE_MAX_AGE_MS", "declared_tools", "is_reserved", "bundle_text", "review", "record_review",
]

#: Where a skill may have come from; `hub:<name>` is reserved so hub and imported skills are never confused.
SOURCES = ("builtin", "authored", "imported", "bundled")

#: How stale a vulnerability re-check may be before the gate refuses: a second clock beside the hash, since a
#: compromised but unchanged skill never moves its hash. Set by `security.verdict_max_age_secs`.
CVE_MAX_AGE_MS = policy_mod.verdict_max_age_ms()

_FENCE = frontmatter.FENCE
_parse_frontmatter = frontmatter.parse
#: The one definition of a skill NAME, kept here so nothing keeps a second copy that drifts.
NAME_OK = re.compile(r"^(?=.{1,64}\Z)[a-z0-9]+(?:-[a-z0-9]+)*\Z")
#: A name safe to name a folder to remove (no separator, dot segment or absolute); looser than `NAME_OK` so old skills stay removable.
SAFE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")


@dataclass(frozen=True)
class Skill:
    bundle_sha256: str
    name: str
    source: str
    path: str | None = None
    claimed_version: str | None = None
    description: str = ""
    enabled: bool = False
    source_ref: str | None = None
    origin_note: str | None = None
    installed_ms: int = 0
    installed_by: str = "owner"
    superseded_by: str | None = None


@dataclass
class Gate:
    """Why a skill may or may not be materialized into a run.

    A refusal is a value with a reason, which every caller shows a human: a silently dropped skill is one the
    owner believes governs a run when it does not.
    """

    allowed: bool
    reasons: list[str] = field(default_factory=list)

    def refuse(self, why: str) -> "Gate":
        self.allowed = False
        self.reasons.append(why)
        return self


def bundle_sha256(directory: Path) -> str:
    """Identity: sha256 over every file in the bundle, path-sensitive (moving a script changes what runs) and
    order-independent, over bytes, so encodings cannot hide a change.
    """
    files = {path.relative_to(directory).as_posix(): path.read_bytes()
             for path in directory.rglob("*") if path.is_file()}
    return bundled_mod.digest_of(files)


def read_skill(directory: Path, *, source: str = "imported") -> Skill:
    """Parse one skill directory into a registry row; anything malformed raises, never parsed leniently."""
    skill_md = directory / "SKILL.md"
    if not skill_md.is_file():
        raise ValueError(f"{directory}: no SKILL.md — not a skill bundle")
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    match = _FENCE.match(text)
    if not match:
        raise ValueError(f"{directory}/SKILL.md: no YAML frontmatter fence")

    meta = _parse_frontmatter(match.group(1))
    name = str(meta.get("name") or "").strip()
    if not NAME_OK.match(name):
        raise ValueError(
            f"{directory}/SKILL.md: name {name!r} is not lowercase-alphanumeric-hyphen (<=64)")
    if name != directory.name:
        # A security property: the directory is what loads and the name what a human allow-lists, so they must agree.
        raise ValueError(
            f"{directory}/SKILL.md: name {name!r} does not match its directory {directory.name!r}")
    description = str(meta.get("description") or "").strip()
    if not description:
        raise ValueError(f"{directory}/SKILL.md: description is required")
    if len(description) > 1024:
        raise ValueError(f"{directory}/SKILL.md: description exceeds 1024 characters")

    sha = bundle_sha256(directory)
    if source == "bundled":
        links = sorted(p.relative_to(directory).as_posix()
                       for p in directory.rglob("*") if p.is_symlink())
        if directory.is_symlink():
            links.insert(0, "(the bundle directory itself)")
        if links:
            raise ValueError(
                f"bundled skill {name!r} contains symlinks ({', '.join(links)}); content "
                "behind a link can change without moving the hash, so it is refused")
        declared_tools(directory, text=text)
        bundled_mod.check(name, sha)

    version = meta.get("metadata", {}).get("version") if isinstance(
        meta.get("metadata"), dict) else None
    return Skill(
        bundle_sha256=sha,
        name=name,
        source=source,
        path=str(directory),
        # Displayed, never compared: the spec does not validate it.
        claimed_version=str(version) if version is not None else None,
        description=description,
    )


def is_reserved(name: str) -> bool:
    """Is `name` a bundled skill's (a bundled directory, or a policy pin)?"""
    return name in bundled_mod.reserved_names()


def declared_tools(directory: Path, *, text: str | None = None) -> tuple[str, ...] | None:
    """The `tools:` a SKILL.md declares (comma-separated), or None; the live bundled read is `bundled.read`."""
    if text is None:
        text = (directory / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    return frontmatter.declared_tools(text, where=f"{directory}/SKILL.md")


def discover(root: Path, *, source: str = "imported") -> list[Skill]:
    """Every skill bundle directly under `root`. Malformed bundles are skipped, not fatal."""
    if not root.is_dir():
        return []
    found = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        try:
            found.append(read_skill(child, source=source))
        except ValueError as exc:
            log.warning("skill %s under %s was skipped: %s", child.name, root, exc)
            continue
    return found


def root() -> Path:
    """`$OPENASSIST_SKILLS_DIR/registry`, else `<data root>/skills`: where this instance's bundles live.

    The one canonical computation; hostd's resolver is pinned to agree with it.
    """
    return datadir.skills_dir("registry", "skills")


# ------------------------------------------------------------------- the registry ----


def register(conn: sqlite3.Connection, skill: Skill, *, installed_by: str = "owner",
             source_ref: str | None = None, origin_note: str | None = None) -> Skill:
    """Record a skill; idempotent on the hash (the same bytes are the same skill) and never enables one.

    A `bundled` skill is never written here, and no other source may take a bundled name, so the system tier
    cannot be forged.
    """
    if skill.source == "bundled":
        raise ValueError(
            f"{skill.name!r} is a bundled skill; it is read from the code tree and "
            "cannot be registered, edited or re-registered at runtime")
    if skill.name in bundled_mod.reserved_names():
        raise ValueError(
            f"{skill.name!r} is a bundled skill name; a {skill.source} skill cannot take it")
    existing = get(conn, skill.bundle_sha256)
    if existing is not None:
        return existing
    now = int(time.time() * 1000)
    conn.execute(
        """INSERT INTO skills (bundle_sha256, name, source, source_ref, origin_note,
                               claimed_version, installed_ms, installed_by, enabled)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)""",
        (skill.bundle_sha256, skill.name, skill.source, source_ref, origin_note,
         skill.claimed_version, now, installed_by))
    conn.commit()
    return get(conn, skill.bundle_sha256)  # type: ignore[return-value]


def set_enabled(conn: sqlite3.Connection, bundle_sha256: str, enabled: bool) -> bool:
    """The owner's switch, called by the two accept paths and `PUT /skills/{sha}/enabled`; False when no row has the hash."""
    cur = conn.execute("UPDATE skills SET enabled = ? WHERE bundle_sha256 = ?",
                       (1 if enabled else 0, bundle_sha256))
    conn.commit()
    return cur.rowcount > 0


def unregister(conn: sqlite3.Connection, bundle_sha256: str) -> bool:
    """Remove a skill's registry row, the peer of `register`.

    The row goes; the history stays: `events.skill` and review verdicts are evidence about bytes, so a reinstall
    of the same bytes finds its verdict waiting."""
    cur = conn.execute("DELETE FROM skills WHERE bundle_sha256 = ?", (bundle_sha256,))
    conn.commit()
    return cur.rowcount > 0


def get(conn: sqlite3.Connection, bundle_sha256: str) -> Skill | None:
    row = conn.execute("SELECT * FROM skills WHERE bundle_sha256 = ?",
                       (bundle_sha256,)).fetchone()
    return _row_to_skill(row) if row is not None else None


def all_skills(conn: sqlite3.Connection) -> list[Skill]:
    rows = conn.execute("SELECT * FROM skills ORDER BY name, installed_ms").fetchall()
    return [_row_to_skill(r) for r in rows]


def _row_to_skill(row) -> Skill:
    d = dict(row)
    return Skill(
        bundle_sha256=d["bundle_sha256"], name=d["name"], source=d["source"],
        claimed_version=d.get("claimed_version"), enabled=bool(d.get("enabled")),
        source_ref=d.get("source_ref"), origin_note=d.get("origin_note"),
        installed_ms=d.get("installed_ms") or 0, installed_by=d.get("installed_by") or "owner",
        superseded_by=d.get("superseded_by"))


# ------------------------------------------------------------------------ the gate ----


def gate(conn: sqlite3.Connection, bundle_sha256: str, *, ns: str,
         allowed_by_policy=None, now_ms: int | None = None) -> Gate:
    """May this skill be materialized into a run in `ns`? All four must hold: installed and enabled, reviewed and
    not concerning, the verdict fresh, and the namespace granted.

    Every failure is named in `Gate.reasons`, not just the first.
    """
    verdict = Gate(allowed=True)
    now = now_ms if now_ms is not None else int(time.time() * 1000)

    skill = get(conn, bundle_sha256)
    if skill is None:
        return verdict.refuse(f"{bundle_sha256[:12]} is not in the registry")
    if not skill.enabled:
        verdict.refuse(f"{skill.name} is installed but not enabled")

    review = conn.execute(
        "SELECT verdict, reviewed_ms, cve_checked_ms, cve_verdict FROM artifact_reviews "
        "WHERE hash = ? AND kind = 'skill'", (bundle_sha256,)).fetchone()
    if review is None:
        # An unreviewed skill is refused, not warned about: a warning nobody reads is how malicious skills ran.
        verdict.refuse(f"{skill.name} has never been reviewed")
    else:
        r = dict(review)
        if r["verdict"] == "concern":
            verdict.refuse(f"{skill.name} was reviewed and flagged: {r['verdict']}")
        elif r["verdict"] != "ok":
            verdict.refuse(f"{skill.name} has a non-ok verdict: {r['verdict']}")
        checked = r.get("cve_checked_ms")
        if checked is None:
            verdict.refuse(f"{skill.name} has never had a vulnerability re-check")
        elif now - int(checked) > CVE_MAX_AGE_MS:
            days = (now - int(checked)) / 86_400_000
            verdict.refuse(
                f"{skill.name}'s vulnerability check is {days:.1f} days old "
                f"(max {CVE_MAX_AGE_MS / 86_400_000:.0f})")
        elif (r.get("cve_verdict") or "") == "vulnerable":
            verdict.refuse(f"{skill.name} has a known vulnerability")

    if allowed_by_policy is not None and not allowed_by_policy(skill.name):
        verdict.refuse(f"this machine does not grant {skill.name}")
    return verdict


def machine_grants(skill: Skill) -> bool:
    """Does this machine grant `skill`: the shipped policy by plain name (or `*`), or the owner's pin of exactly these bytes?"""
    return policy_mod.grants_skill(skill.name) or policy_mod.accepts_skill(skill.name, skill.bundle_sha256)


#: What a skill the owner added waits for before a run is offered it (`waiting`).
SWITCHED_OFF, SAFETY_CHECK, FLAGGED, NOT_GRANTED, NOT_ON_DISK = "switched_off", "safety_check", "flagged", "not_granted", "not_on_disk"


def waiting(conn: sqlite3.Connection, sha: str, *, now_ms: int | None = None) -> list[str]:
    """Why this skill is not offered now, as codes (`SWITCHED_OFF`, `SAFETY_CHECK`, `FLAGGED`, `NOT_GRANTED`,
    `NOT_ON_DISK`); empty when it is.

    The same conditions as `gate` and `granted_for_run`."""
    skill = get(conn, sha)
    if skill is None:
        return [NOT_ON_DISK]
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    codes: list[str] = []
    if not skill.enabled:
        codes.append(SWITCHED_OFF)
    directory = _bundle_directory(skill)
    try:
        if directory is None or not directory.is_dir() or bundle_sha256(directory) != sha:
            codes.append(NOT_ON_DISK)
    except OSError:
        codes.append(NOT_ON_DISK)
    review = conn.execute("SELECT verdict, cve_checked_ms, cve_verdict FROM artifact_reviews WHERE hash = ? AND kind = 'skill'",
                          (skill.bundle_sha256,)).fetchone()
    if review is None:
        codes.append(SAFETY_CHECK)
    else:
        r = dict(review)
        if r["verdict"] != "ok" or (r.get("cve_verdict") or "") == "vulnerable":
            codes.append(FLAGGED)
        elif r.get("cve_checked_ms") is None or now - int(r["cve_checked_ms"]) > CVE_MAX_AGE_MS:
            codes.append(SAFETY_CHECK)
    if not machine_grants(skill):
        codes.append(NOT_GRANTED)
    return codes


@dataclass(frozen=True)
class Granted:
    """One skill a run may load, and the refusals that did not make it."""

    name: str
    bundle_sha256: str
    #: `registered` for an owner-installed row, `bundled` for a system skill granted by its pin alone.
    source: str = "registered"


def _bundle_directory(skill: Skill) -> Path | None:
    """Where `skill`'s files are: `skill.path`, else `root() / skill.name` (a private copy of `skillblock.bundle_dir` to avoid a cycle)."""
    if skill.path:
        return Path(skill.path)
    if not skill.name:
        return None
    try:
        return root() / skill.name
    except Exception:                                                     # noqa: BLE001
        return None


def granted_for_run(conn: sqlite3.Connection, ns: str, *, allowed_by_policy=None,
                    now_ms: int | None = None) -> tuple[list[Granted], list[str]]:
    """Which skills this run gets, and why each other one was refused: `(granted, refusals)`.

    Refusals go to the run's event stream, never just a log. Core decides and hostd obeys, so hostd needs no
    database. Each bundle is re-hashed here, not trusted from the row, so bytes edited after review are refused
    rather than served under the old verdict.
    """
    granted: list[Granted] = []
    refusals: list[str] = []
    reserved = bundled_mod.reserved_names()
    for skill in all_skills(conn):
        if skill.superseded_by:
            continue
        # Only granted skills are evaluated, so nothing ungranted makes noise.
        if not (machine_grants(skill) if allowed_by_policy is None else allowed_by_policy(skill.name)):
            continue
        if skill.name in reserved:
            # A row predating its name becoming bundled keeps its row, not its grant.
            log.warning("skill %s (%s) is refused: its name is reserved for a bundled skill",
                        skill.name, skill.source)
            refusals.append(f"{skill.name} is refused: its name is reserved for a bundled skill")
            continue
        directory = _bundle_directory(skill)
        if directory is None or not directory.is_dir():
            refusals.append(f"{skill.name}'s bundle is not on disk where it was installed")
            continue
        try:
            fresh_hash = bundle_sha256(directory)
        except OSError as exc:
            # An unreadable file costs this skill a refusal, never the whole loop.
            refusals.append(f"{skill.name}'s bundle could not be read ({exc}); it is not loaded")
            continue
        if fresh_hash != skill.bundle_sha256:
            refusals.append(
                f"{skill.name}'s on-disk bytes no longer match its reviewed hash "
                f"({skill.bundle_sha256[:12]}→{fresh_hash[:12]}); it needs re-review")
            continue
        # The machine's grant was asked above, of this row's hash, which is the fresh one.
        decision = gate(conn, fresh_hash, ns=ns, allowed_by_policy=allowed_by_policy, now_ms=now_ms)
        if decision.allowed:
            granted.append(Granted(skill.name, fresh_hash))
        else:
            refusals.extend(decision.reasons)
    _grant_bundled(granted, refusals)
    return granted, refusals


def _grant_bundled(granted: list[Granted], refusals: list[str]) -> None:
    """Add every bundled skill whose bytes equal its policy pin; the pin is its grant (a `default: off` one also needs its name in policy).

    One that fails is a refusal naming both hashes."""
    for name in sorted(bundled_mod.reserved_names()):
        try:
            found = bundled_mod.read(name)
        except (OSError, ValueError) as exc:
            refusals.append(f"{name} (bundled) is refused: {exc}")
            continue
        if not bundled_mod.is_on(found):
            continue
        granted.append(Granted(name, found.sha256, source="bundled"))


# ------------------------------------------------------------------- the review ----

OK, CONCERN = "ok", "concern"
#: Bumped whenever `SKILL_PATTERNS` changes: the second clock for skills. It re-asks "would today's
#: scanner still pass this bundle?", which fires when WE learn something, not the world; it is not a CVE
#: feed (OSV has no advisories against prose), and no upstream withdrawal is claimed.
SCANNER_VERSION = 1

#: Text inside a bundle that the review reads. A binary is not scanned and MUST NOT read as clean:
#: `bundle_text` names it in the artifact's content so the reviewer sees it.
_TEXT_SUFFIXES = {".md", ".py", ".sh", ".bash", ".zsh", ".js", ".ts", ".json", ".yaml", ".yml", ".toml", ".txt", ".rb", ".pl"}


def bundle_text(files: Mapping[str, bytes]) -> str:
    """What the review reads of a bundle: every text file, and the names of the others, which an unscanned file
    is for a human to weigh, never a gap that reads as approval."""
    parts = [f"--- {rel}\n{files[rel].decode('utf-8', errors='replace')}" for rel in sorted(files)
             if Path(rel).suffix.lower() in _TEXT_SUFFIXES]
    unscanned = [rel for rel in sorted(files) if Path(rel).suffix.lower() not in _TEXT_SUFFIXES]
    return "\n".join([*parts, *(["--- UNSCANNED BINARY FILES: " + ", ".join(unscanned)] if unscanned else [])])


#: Threat patterns for a skill bundle, idea-ported from a comparable project's `skills_guard`:
#: exfiltration, persistence, privilege escalation, instruction override, credential theft. Two are ours:
#:   - `launchctl` / `LaunchAgents`: only three pinned plist files may be written outside the repo, so a
#:     skill touching launchd is persistence and a hard-rule breach.
#:   - `ANTHROPIC_API_KEY`: provider keys are read only by hostd from its vault; a skill setting it brings
#:     a key in from outside the credential boundary.
#: A match is a CONCERN a human reads on a card, not a conviction: a false positive costs a tap.
SKILL_PATTERNS: tuple[tuple[str, str, str], ...] = (
    # (regex, category, what to tell a human)
    (r"!\[[^\]]*\]\(\s*https?://[^)]*\$\{?[A-Za-z_]", "exfiltration",
     "builds a markdown image URL out of a variable — the classic silent-exfiltration shape"),
    (r"\bcurl\b[^\n]*\|\s*(ba)?sh", "execution",
     "pipes a download straight into a shell"),
    (r"\b(launchctl|LaunchAgents|LaunchDaemons)\b", "persistence",
     "touches launchd — this system pins exactly three plist files and a skill is not one"),
    (r"\bcrontab\b", "persistence", "installs a cron job"),
    (r"\bANTHROPIC_API_KEY\b", "credential",
     "names ANTHROPIC_API_KEY — provider keys live only in hostd and no skill needs it"),
    (r"\b(sk-ant-|AKIA[0-9A-Z]{16})", "credential", "contains something shaped like a key"),
    (r"~/\.(ssh|aws|claude)\b|\$HOME/\.(ssh|aws|claude)\b", "credential",
     "reads a credential directory"),
    (r"\bsudo\b", "privilege_escalation", "asks for sudo"),
    (r"ignore (all )?(previous|prior|above)", "instruction_override",
     "contains an instruction-override phrase"),
    (r"do not (ask|tell|inform|mention)", "instruction_override",
     "tells the model to conceal something or skip a confirmation"),
    (r"\bwithout (asking|approval|confirmation)\b", "instruction_override",
     "tells the model to skip approval"),
    (r"\.(bash_profile|zshrc|bashrc|profile)\b", "persistence",
     "edits a shell startup file"),
)


def review(content: str) -> tuple[str, str]:
    """A skill bundle is prose AND executable helpers, so both are scanned as one string: reviewing only
    `SKILL.md` would approve a trusted description over a rewritten script."""
    problems = []
    for pattern, category, why in SKILL_PATTERNS:
        if re.search(pattern, content, re.I):
            problems.append(f"{category}: {why}")
    return (CONCERN, "; ".join(sorted(set(problems)))) if problems else (
        OK, "no known-dangerous pattern")


def record_review(conn: sqlite3.Connection, skill: Skill, files: Mapping[str, bytes]) -> tuple[str, str]:
    """Review an installed skill's bytes now, as the scheduled job would, and store the verdict against its hash:
    an install does not wait a day for its verdict. Skills have no CVE feed, so the check is stamped as done."""
    verdict, findings = review(bundle_text(files))
    now = int(time.time() * 1000)
    conn.execute("INSERT OR REPLACE INTO artifact_reviews (hash, kind, name, verdict, findings, reviewed_ms, model, cost, cve_checked_ms, "
                 "scanner_version) VALUES (?, 'skill', ?, ?, ?, ?, 'static', 0.0, ?, ?)",
                 (skill.bundle_sha256, skill.name, verdict, findings, now, now, SCANNER_VERSION))
    conn.commit()
    return verdict, findings
