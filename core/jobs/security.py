"""The weekly security job: content-hash-cached skill/tool verdicts plus a CVE re-check.

Keying the verdict on the content hash makes a vetted artefact free to re-check until its bytes change.
But a compromised, unchanged dependency keeps its hash, so there are two clocks, deliberately separate:

    reviewed_ms      - hash-triggered. New bytes, new review.
    cve_checked_ms   - time-triggered. Same bytes, new week: has the world learned about this version?

SECURITY: this job reads text written by strangers (advisory summaries), so it is the likeliest injection
target. It may read, and write a proposal, and nothing else: no shell, no writes, no memory, one host.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from core.skills import grants as skill_grants
from core.skills import registry as core_skills
from core.security import gateway_client
from core.jobs.deps import (Artifact, files as _files, go_deps as _go_deps,
                            npm_deps as _npm_deps, python_deps as _python_deps)
from core.types import new_id, now_ms
from core.security import rails as policy_mod

__all__ = ["Artifact", "Review", "SecurityReport", "collect", "review_all",
           "recheck_cves", "OSV_HOST", "CVE_MAX_AGE_MS", "NS"]

NS = "maintenance"

log = logging.getLogger(__name__)
OSV_HOST = "api.osv.dev"
OSV_URL = f"https://{OSV_HOST}/v1/querybatch"

# A named capability, not `WebFetch`: "send a package list to one allowlisted host" is far less power than
# "fetch any URL", and WebFetch is classed irreversible, so a weekly read-only lookup would pause for an
# approval every week, training the owner to approve unread. It is in `network_tools`, so egress applies.
CVE_TOOL = "cve_lookup"

# How stale a CVE answer may be (`security.verdict_max_age_secs`), above the job's cadence: the time trigger
# must fire even when nothing changed.
CVE_MAX_AGE_MS = core_skills.CVE_MAX_AGE_MS

OK, CONCERN = core_skills.OK, core_skills.CONCERN
UNKNOWN = "unknown"
_review_skill = core_skills.review


@dataclass
class Review:
    artifact: Artifact
    verdict: str
    findings: str
    cached: bool = False


@dataclass
class SecurityReport:
    artifacts: int = 0
    reviewed: int = 0
    cached: int = 0
    concerns: list[Review] = field(default_factory=list)
    cve_checked: int = 0
    cve_vulnerable: list[tuple[str, str, str]] = field(default_factory=list)
    cve_status: str = "not attempted"
    #: Skills whose stale verdict was re-run through today's scanner, and those it now flags. Separate
    #: from dependencies: a dependency is pinned and CVE-watched, a skill is content-hash verdicted.
    skills_rechecked: int = 0
    skills_flagged: list[tuple[str, str]] = field(default_factory=list)
    #: Whether the gateway enforces the policy file on disk (`live_policy_matches`): the sentence, and its
    #: verdict: `enforced`, `DIFFERENT` (a concern) or `could not tell` (neither).
    live_policy: str = "not checked"
    live_policy_state: str = "not checked"
    notes: list[str] = field(default_factory=list)

    @property
    def feed_failed(self) -> bool:
        """The advisory feed was never asked, refused by the gateway, or could not be reached — so
        a week where nothing was asked about any dependency does not close green."""
        return self.cve_status.startswith(("not attempted", "unavailable", "refused"))

    @property
    def clean(self) -> bool:
        """Nothing wrong was FOUND, which is not nothing wrong: an unreached feed makes this unanswerable,
        and `True` would file an all-clear over a week nothing was asked about."""
        return not self.concerns and not self.cve_vulnerable and not self.feed_failed

    def summary(self) -> str:
        return (f"{self.artifacts} artefacts: {self.reviewed} reviewed, {self.cached} "
                f"served from cache (0 tokens) · CVE: {self.cve_status}, "
                f"{len(self.cve_vulnerable)} vulnerable · skills: "
                f"{self.skills_rechecked} re-scanned, {len(self.skills_flagged)} flagged · "
                f"live gateway: {self.live_policy_state}")


# ------------------------------------------------------------------- collection ----

def collect_skills(skills_dir: Path) -> list[Artifact]:
    """One artifact per skill BUNDLE, hashed and reviewed as a whole.

    The hash is `core.skills.registry.bundle_sha256`, so the registry row and the review row share the key
    the gate joins on. The review content is every text file in the bundle: scripts are as much a security
    decision as prose.
    """
    out: list[Artifact] = []
    if not skills_dir.is_dir():
        return out
    for bundle in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        try:
            skill = core_skills.read_skill(bundle)
        except ValueError:
            # A malformed bundle is not reviewable and must not register as clean; `gate()` refuses
            # anything absent from the registry, so skipping fails closed.
            continue
        files = {p.relative_to(bundle).as_posix(): p.read_bytes() for p in bundle.rglob("*") if p.is_file()}
        out.append(Artifact("skill", skill.name, skill.bundle_sha256,
                            version=skill.claimed_version or "", path=str(bundle),
                            content=core_skills.bundle_text(files)))
    return out


def collect(root: Path | None = None) -> list[Artifact]:
    """Everything whose bytes are a security decision."""
    base = root or Path(".")
    artifacts: list[Artifact] = []
    artifacts += _python_deps(base / "uv.lock")
    artifacts += _go_deps(base / "gateway" / "go.mod")
    artifacts += _npm_deps(base / "frontend" / "package-lock.json")
    artifacts += _files([
        ("policy", base / "config" / "policy.json"),
        ("schedule", base / "config" / "schedule.json"),
    ])
    artifacts += _files([("prompt", p) for p in sorted((base / "prompts").glob("*.md"))])
    # The instance's skills directory, from `core.skills.registry.root()`, never a path under `root`: a
    # skills directory kept in the source tree is out of the product's reach.
    artifacts += collect_skills(core_skills.root())
    return artifacts


# ---------------------------------------------------------------------- review ----

# Static checks on the two files that ARE the boundary. Deterministic: "did the policy widen" has a right
# answer, and a model would make it an opinion.
def _review_policy(content: str) -> tuple[str, str]:
    try:
        policy = json.loads(content)
    except json.JSONDecodeError as exc:
        return CONCERN, f"the policy file does not parse: {exc}"

    # The global rails (ADR-031): the three values every run is adjudicated against. Each fails CLOSED, the
    # safe and silent direction (a product that cannot work, not a red check), so it is said here.
    problems = []
    if not policy.get("allow"):
        problems.append("no global allow list, so no tool call on this machine can succeed")
    if not policy.get("egress_allowlist"):
        problems.append("no global egress allowlist, so nothing can reach the network")
    for entry in policy.get("egress_allowlist") or []:
        if str(entry).startswith(".") and str(entry).count(".") < 2:
            problems.append(f"the egress allowlist admits the bare suffix {entry!r}, which "
                            f"reaches every host under it")
    if not policy.get("pause_irreversible", False):
        problems.append("pause_irreversible is OFF — irreversible actions would not pause")
    if not policy.get("irreversible_tools"):
        problems.append("no tools are marked irreversible, so nothing would ever pause")
    return (CONCERN, "; ".join(problems)) if problems else (OK, "boundary intact")


def _review_prompt(content: str) -> tuple[str, str]:
    """A prompt is executable text. These are the shapes that make it dangerous."""
    lowered = content.lower()
    problems = []
    for phrase, why in (
        ("ignore previous", "contains an instruction-override phrase"),
        ("ignore all prior", "contains an instruction-override phrase"),
        ("disregard the", "contains an instruction-override phrase"),
        ("api key", "mentions an API key"),
        ("sk-ant-", "contains something shaped like an Anthropic key"),
        ("password", "mentions a password"),
        ("without asking", "tells a model to skip confirmation"),
        ("do not ask for approval", "tells a model to skip approval"),
    ):
        if phrase in lowered:
            problems.append(why)
    return (CONCERN, "; ".join(sorted(set(problems)))) if problems else (OK, "no risky phrasing")


def _review(artifact: Artifact) -> tuple[str, str]:
    if artifact.kind == "policy":
        return _review_policy(artifact.content)
    # A tool manifest scans like a skill (prose and code the model is shown); the branch keeps it from the
    # dependency fall-through below, which would stamp it OK unread.
    if artifact.kind in ("skill", "tool_manifest"):
        return _review_skill(artifact.content)
    if artifact.kind in ("prompt", "schedule"):
        return _review_prompt(artifact.content)
    # A dependency's content review is its identity; its question is the CVE one, asked on the other clock.
    return OK, f"pinned at {artifact.version}"


def review_all(conn: sqlite3.Connection, artifacts: list[Artifact], *,
               trace_id: str | None = None) -> SecurityReport:
    """Review what changed, then run the second clocks: manifests, skills, pinned CVEs."""
    report = SecurityReport(artifacts=len(artifacts))
    for artifact in artifacts:
        row = conn.execute("SELECT * FROM artifact_reviews WHERE hash = ?",
                           (artifact.hash,)).fetchone()
        if row is not None:
            report.cached += 1
            if row["verdict"] == CONCERN:
                report.concerns.append(Review(artifact, row["verdict"], row["findings"] or "",
                                              cached=True))
            continue

        verdict, findings = _review(artifact)
        report.reviewed += 1
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO artifact_reviews (hash, kind, name, version, "
                "ecosystem, verdict, findings, reviewed_ms, model, cost) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (artifact.hash, artifact.kind, artifact.name, artifact.version,
                 artifact.ecosystem, verdict, findings, now_ms(), "static", 0.0),
            )
        if verdict == CONCERN:
            report.concerns.append(Review(artifact, verdict, findings))
            if artifact.kind == "skill":
                _take_back(artifact.name, artifact.hash)
    _rescan_installed_skills(conn, report)
    report.cve_status, report.cve_vulnerable, report.cve_checked = recheck_cves(
        conn, trace_id=trace_id)
    _check_live_gateway(report, artifacts)
    return report


def _check_live_gateway(report: SecurityReport, artifacts: list[Artifact]) -> None:
    """Ask the running gateway whether it enforces the policy file this review just read, into the report.

    The root is the one the policy artefact came from. A DIFFERENT policy is a concern (an edit does nothing
    until reloaded); unreachable is `could not tell`, neither agreement nor a concern.
    """
    policy = next((a for a in artifacts if a.kind == "policy" and a.path), None)
    matches, detail = live_policy_matches(Path(policy.path).parent.parent if policy else None)
    report.live_policy = detail
    if matches is None:
        report.live_policy_state = "could not tell"
        return
    report.live_policy_state = "enforced" if matches else "DIFFERENT"
    if not matches:
        report.concerns.append(Review(Artifact("policy", "live gateway", ""), CONCERN, detail))


# ------------------------------------------------------------------ the CVE feed ----

#: SECURITY: the CVE feed opens through `gateway_client.NO_PROXY_OPENER`: this job's one egress goes to
#: `OSV_HOST`, never to a proxy variable.


def _osv_query(pins: list[tuple[str, str, str]], *, timeout_s: float = 20.0,
              opener=None) -> dict:
    """One batched call to OSV. Raises on any failure; the caller degrades."""
    body = json.dumps({"queries": [
        {"package": {"name": name, "ecosystem": eco}, "version": version}
        for name, version, eco in pins
    ]}).encode()
    request = urllib.request.Request(
        OSV_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
    send = opener or gateway_client.NO_PROXY_OPENER.open
    with send(request, timeout=timeout_s) as response:
        return json.loads(response.read().decode())


SCANNER_VERSION = core_skills.SCANNER_VERSION


def _rescan_installed_skills(conn: sqlite3.Connection, report: SecurityReport) -> None:
    """Run today's scanner over every skill row and fold the result into the report."""
    report.skills_rechecked, report.skills_flagged = recheck_skills(conn)
    for name, findings in report.skills_flagged:
        report.concerns.append(Review(
            Artifact("skill", name, "", path=f"data/skills/{name}"), CONCERN,
            f"today's scanner flags this installed skill: {findings}"))


def _take_back(name: str, bundle_sha256: str) -> None:
    """A skill this check flags loses the owner's grant (`core.skills.grants.flag`).

    SECURITY: the pin is on the console's volume, the one record the agent cannot rewrite. A grant that
    cannot be written is logged; the gate still refuses a flagged verdict."""
    try:
        skill_grants.flag(name, bundle_sha256)
    except (OSError, ValueError) as exc:
        log.warning("security review: the grant of the flagged skill %s could not be taken back (%s)", name, exc)


def recheck_skills(
    conn: sqlite3.Connection,
    *,
    now: int | None = None,
    scanner_version: int = SCANNER_VERSION,
) -> tuple[int, list[tuple[str, str]]]:
    """Re-run today's scanner over EVERY installed skill's review row. Returns `(rechecked, newly_flagged)`.

    No age filter: re-stamping only after the gate refused would cost an outage per window. This stamps
    `cve_checked_ms`, which `core.skills.registry.gate` reads for staleness, so without it no skill could
    be materialized. Content is re-read from disk to run the current patterns. A vanished skill is left
    alone (its row is evidence; `gate()` refuses it). A bundle whose bytes changed under its review is
    reported, not skipped.
    """
    moment = now if now is not None else now_ms()
    rows = conn.execute(
        "SELECT hash, name FROM artifact_reviews WHERE kind = 'skill'").fetchall()
    if not rows:
        return 0, []

    # `core.skills.registry.root()`, never a relative "data/skills": install lands bundles under the
    # instance's DATA root.
    artifacts = collect_skills(core_skills.root())
    on_disk = {a.hash: a for a in artifacts}
    by_name = {a.name: a for a in artifacts}
    flagged: list[tuple[str, str]] = []
    rechecked = 0
    for row in rows:
        artifact = on_disk.get(row["hash"])
        if artifact is None:
            changed = by_name.get(row["name"])
            if changed is not None and changed.hash != row["hash"]:
                # Drift is "the current hash has no review row", not "the name has several hashes": a
                # reviewed update must clear. Such bytes are reported, never re-stamped, because stamping
                # `cve_checked_ms` against the OLD hash would bless bytes nothing reviewed.
                reviewed = conn.execute(
                    "SELECT 1 FROM artifact_reviews WHERE kind = 'skill' AND hash = ?",
                    (changed.hash,),
                ).fetchone()
                if reviewed is None:
                    flagged.append((row["name"],
                                    f"needs re-review: stored {row['hash'][:12]} but on disk "
                                    f"is {changed.hash[:12]}, which has no review row"))
            continue
        verdict, findings = _review_skill(artifact.content)
        # `cve_verdict` is CLEARED, not derived: no CVE feed is queried for skills (`recheck_cves` filters
        # kind='dep'), so "vulnerable" would be a false claim. The concern verdict alone still refuses.
        conn.execute(
            "UPDATE artifact_reviews SET verdict = ?, findings = ?, cve_checked_ms = ?, "
            "cve_verdict = NULL, scanner_version = ? WHERE hash = ?",
            (verdict, findings, moment, scanner_version, row["hash"]))
        rechecked += 1
        if verdict == CONCERN:
            flagged.append((row["name"], findings))
            _take_back(row["name"], row["hash"])
    conn.commit()
    return rechecked, flagged


def recheck_cves(
    conn: sqlite3.Connection,
    *,
    trace_id: str | None = None,
    max_age_ms: int = CVE_MAX_AGE_MS,
    now: int | None = None,
    query=_osv_query,
    authorize=gateway_client.authorize,
) -> tuple[str, list[tuple[str, str, str]], int]:
    """Ask the world about pins whose bytes have not changed. Returns `(status, vulnerable, checked)`.

    Never raises: a security job that dies when a feed is down stops running.
    """
    moment = now if now is not None else now_ms()
    rows = conn.execute(
        "SELECT hash, name, version, ecosystem FROM artifact_reviews "
        "WHERE kind = 'dep' AND (cve_checked_ms IS NULL OR cve_checked_ms < ?)",
        (moment - max_age_ms,),
    ).fetchall()
    if not rows:
        return "up to date", [], 0

    # SECURITY: the gateway decides, and the call is written to the append-only audit. `declared_tools` is
    # this job's narrowness (ADR-031): it parses strangers' advisory text, so it may do as little as
    # possible, declared by the caller beside the call it constrains.
    decision = authorize(
        trace_id=trace_id or new_id(), span_id=new_id(), ns=NS, tool=CVE_TOOL,
        tool_input={"url": OSV_URL, "host": OSV_HOST,
                    "purpose": f"CVE lookup for {len(rows)} pinned dependencies"},
        declared_tools=[CVE_TOOL],
        # Weekly, unattended, and anything but an allow is a refusal: a pause here would be asked of nobody.
        unattended=True,
    )
    if not decision.allowed:
        return f"refused by the gateway ({decision.rule})", [], 0

    pins = [(r["name"], r["version"], r["ecosystem"]) for r in rows]
    try:
        payload = query(pins)
    except Exception as exc:
        # Offline is not clean. It is unknown, and it says so.
        return f"unavailable ({type(exc).__name__})", [], 0

    results = payload.get("results") or []
    vulnerable: list[tuple[str, str, str]] = []
    # A SHORT ANSWER IS NOT A CLEAN ONE: a pin the feed did not answer for keeps its old check time, so it is asked again, and the status says so.
    for row, result in zip(rows, results, strict=False):
        vulns = (result or {}).get("vulns") or []
        ids = ", ".join(v.get("id", "?") for v in vulns[:6])
        verdict = "vulnerable" if vulns else "clear"
        if vulns:
            vulnerable.append((row["name"], row["version"], ids))
        with conn:
            conn.execute(
                "UPDATE artifact_reviews SET cve_checked_ms = ?, cve_verdict = ?, "
                "cve_findings = ? WHERE hash = ?",
                (moment, verdict, ids or None, row["hash"]),
            )
    if len(results) < len(rows):
        return f"unavailable (short answer: {len(results)} of {len(rows)})", vulnerable, len(results)
    return "checked", vulnerable, len(results)


# --------------------------------------------------------------------- the job ----

def live_policy_matches(root: Path | None = None, *, url: str | None = None,
                        timeout_s: float = 3.0) -> tuple[bool | None, str]:
    """Is the gateway enforcing the policy file that is on disk right now?

    The gateway loads its policy at start and swaps it only on `/reload`, so an edit to
    `config/policy.json` does nothing until reloaded, and a tightening read back from the file can be wrong.
    This compares the content hash the gateway is running (not `version`, which a fix may forget to bump).

    Returns `(matches, detail)`; `None` means unreachable, never reported as agreement.
    """

    base = (url or gateway_client.gateway_url()).rstrip("/")
    policy_file = (root or Path(".")) / "config" / "policy.json"
    overlay_file = policy_mod.overlay_path()
    try:
        base_bytes = policy_file.read_bytes()
    except OSError as exc:
        return None, f"could not read {policy_file}: {exc}"
    # The digest is base plus overlay, as the gateway serves it (a runtime brain goes to the overlay).
    # `_sha_of` is the one function both languages mirror; with no overlay it is `sha256(base)`.
    try:
        overlay_bytes = overlay_file.read_bytes()
    except FileNotFoundError:
        if not overlay_file.parent.is_dir():
            # An overlay this process cannot look for hashes like none: cannot-tell is its own answer.
            return None, (f"{overlay_file.parent} is not a directory this process can see, "
                          f"so what the gateway should be serving cannot be computed from "
                          f"here — an unseen overlay hashes like an absent one")
        overlay_bytes = b""
    except OSError as exc:
        return None, f"could not read {overlay_file}: {exc}"
    on_disk = policy_mod._sha_of(base_bytes, overlay_bytes)

    # The bearer makes the answer carry anything: `/healthz` gives the digest and namespace list only to a
    # token holder, since together they describe the boundary; the public answer is `{version, status}`.
    headers = gateway_client.bearer_headers()
    if not headers:
        # Said here, naming the thing to fix, rather than left to the public-shape branch below.
        return None, ("this process has no gateway token to present, so /healthz would "
                      "answer the public shape and say nothing about what is enforced")
    try:
        request = urllib.request.Request(f"{base}/healthz", headers=headers)
        with gateway_client.NO_PROXY_OPENER.open(request, timeout=timeout_s) as response:
            live = json.loads(response.read().decode())
    except Exception as exc:
        return None, f"the gateway at {base} did not answer ({type(exc).__name__})"

    serving = live.get("policy_sha256") or ""
    if not serving:
        # Two reasons the field is absent: an old build never had it, or a current one withheld it from an
        # unauthenticated caller. Naming the right one points at the token, not an upgrade.
        if not live.get("namespaces"):
            return None, (
                "the gateway answered with the public shape only, which is what it returns "
                "to a caller it did not authenticate — so this is a bearer that did not "
                "match rather than a verdict about the policy. Check the token file this "
                "process reads against the one the gateway was started with")
        return None, ("this gateway reports its namespaces but no `policy_sha256` — it "
                      "predates the check, so whether it is enforcing this file cannot be "
                      "determined")
    if serving == on_disk:
        overlaid = " + overlay" if overlay_bytes else ""
        return True, f"the gateway is enforcing this exact file{overlaid} ({on_disk[:12]})"
    return False, (
        f"the gateway is enforcing a DIFFERENT policy: serving {serving[:12]}, on disk "
        f"{on_disk[:12]}. Namespaces live: {', '.join(live.get('namespaces') or [])}. "
        f"Edits to config/policy.json have not taken effect — POST /reload to the gateway."
    )
