"""The model levers: the chat chain (scheduled jobs too), the background chain (light tasks and memory jobs),
the utility model, the page reader and the security reviewer's model. `core.inference.resolve` answers the
roles.

Its own leaf because building the rows reads the provider catalog, the listing cache and the overlay, and
`core/settings/store.py` keeps its imports flat. `models.background` is offered exactly like the chat chain
because `core.agent.subagents.route`, `core.agent.subagents.escalate` and `core.jobs.asker` read it. `Setting` arrives as
an argument: `settings` imports this module, so importing it back would be a cycle.
"""

from __future__ import annotations

from core.config import routing as dial_mod
from core.cost import metering as metering_mod
from core.inference import rows as modelrows_mod
from core.config import roles as roles_mod
from core.tools import overlay as overlay_mod
from core.inference import autos, resolve as resolve_mod
from core.security import reviewer as reviewer_mod
from core.inference import embeddings as embeddings_mod

__all__ = ["choices", "embedders", "levers", "ROLES", "MAX_CHAIN"]

#: The roles, from the module that resolves them, so a role `dial.model_chain` honours always has a screen.
ROLES = resolve_mod.ROLES


def _rows() -> dict[str, dict]:
    """Every row this install can name, read once per registry build (it is reached from the loop's context
    builder)."""
    try:
        return modelrows_mod.provider_rows(include_all_local=True)
    except Exception:                                                     # noqa: BLE001
        # `provider_rows` should not raise; an empty list must not take the settings screen down.
        return {}


def choices(rows: dict[str, dict] | None = None) -> tuple[str, ...]:
    """Every `<slug>/<model>` a person may be offered: the same rows the chat picker shows.

    Being listed does not make a model callable (admission, endpoint and pricebook still apply). A model that
    is not chat-capable (an embedder) is dropped.
    """
    return tuple(name for name, spec in (rows if rows is not None else _rows()).items()
                 if not spec.get("provider_model")
                 or metering_mod.chat_capable(spec["provider_model"]))


#: The longest chain the screen will store: a short ordered preference, not a catalogue.
MAX_CHAIN = 8


def embedders(rows: dict[str, dict] | None = None) -> tuple[str, ...]:
    """This machine's own embedding models by name: the rows `choices` drops as models that answer nothing, narrowed to `ollama-local`. An embedder is never a cloud row (a vector is the
    owner's text in another form), so no other provider's is offered."""
    return tuple(dict.fromkeys(
        spec["provider_model"] for name, spec in (rows if rows is not None else _rows()).items()
        if roles_mod.on_machine_value(name) and spec.get("provider_model") and not metering_mod.chat_capable(spec["provider_model"])))


def one_per_model(kept, listed) -> tuple[str, ...]:
    """`kept` (the stored name, then the default) then each `listed` model, each once: `x` and `x:latest` are
    one model. The first spelling wins, so a stored `:latest` name stays re-saveable and the default's bare
    spelling is dropped."""
    taken: dict[str, str] = {}
    for name in (*kept, *listed):
        taken.setdefault(name.removesuffix(":latest"), name)
    return tuple(taken.values())


def levers(Setting) -> dict:
    """The chat chain, background, utility, reader and reviewer rows, built against the caller's `Setting`
    class.

    The value is `<slug>/<model>`, never a bare name: the slug decides the bill.
    """
    rows = _rows()
    roles = choices(rows)
    # What is stored, so the screen can re-save what it shows. The file is hand-editable, so the shape is
    # checked.
    held = overlay_mod.read("routing").get("models")
    stored = held if isinstance(held, dict) else {}
    chain = stored.get("chain") if isinstance(stored.get("chain"), list) else []
    # Same shape as `chain`, so an unlisted model the background chain holds can still be shown and re-saved.
    background = stored.get("background") if isinstance(stored.get("background"), list) else []
    chat_chain = dial_mod.Dial({"models": {"chain": chain}}).model_chain("chat")

    # The shown default (no local model: the alphabetical pick, never a blank), computed fresh like `chain`'s
    # choices.
    fallback = autos.local_model()
    utility_default = f"{roles_mod.LOCAL_PROVIDER_SLUG}/{fallback}" if fallback else ""
    utility_stored = stored.get("utility") if isinstance(stored.get("utility"), str) else ""
    summariser_stored = stored.get("summariser") if isinstance(stored.get("summariser"), str) else ""
    reader_stored = stored.get("reader_class") if isinstance(stored.get("reader_class"), str) else ""
    reviewer_stored = stored.get("reviewer") if isinstance(stored.get("reviewer"), str) else ""
    embedder_stored = str(stored.get("embedder") or "").removeprefix(f"{roles_mod.LOCAL_PROVIDER_SLUG}/") if isinstance(stored.get("embedder"), str) else ""
    if embedder_stored.casefold().endswith(embeddings_mod.CLOUD_SUFFIXES):
        embedder_stored = ""                      # a cloud model is no embedder (`embeddings.embed` refuses it): not kept as a choice to re-save
    out: dict = {
        # The one chat chain: asked in order, one pass per model call, every skip recorded
        # (`core/inference/chain.py`). This list is the only place a chat model is chosen.
        "models.chain": Setting(
            key="models.chain", label="Chat models, in order",
            help=("Who answers when you are the one asking, in order: the first that is not "
                  "rate-limited or down answers, and every skip is shown on the run. Scheduled "
                  "tasks run on it too."),
            default=[], kind="list", maximum=MAX_CHAIN,
            choices=tuple(dict.fromkeys(
                (*(c for c in chain if isinstance(c, str)), *roles))),
            group="models", binding="routing", nest="models", field="chain",
            order=1, featured=True),
        # The background chain, for unwatched work: light tasks (`core.agent.subagents.route`, `escalate`) and the
        # memory jobs (`core.jobs.asker`). Empty is `auto` (this machine's model while it fits, else the chat
        # chain). Never a chat fallback; an agent cannot write it (`core.settings.selfmanage.DENIED`).
        "models.background": Setting(
            key="models.background", label="Background tasks",
            help=("Work you are not watching: light tasks, and the memory jobs that read your notes and chats. "
                  f"Empty means {autos.background(chat_chain)[1]} here."),
            default=[], kind="list", maximum=MAX_CHAIN,
            choices=tuple(dict.fromkeys(
                (*(c for c in background if isinstance(c, str)), *roles))),
            group="models", binding="routing", nest="models", field="background",
            order=2, featured=True),
        # The utility model: extraction, curation, and the reviewer when none is named. Any enrolled model;
        # unset means this machine's model while one is installed. An agent cannot write it: unwatched work
        # runs on it.
        "models.utility": Setting(
            key="models.utility", label="Utility model",
            help=("The model for small chores: sorting what you say into memory notes, and the security reviewer when you have not named one. "
                  "Unset uses a model on this machine, the first by name, shown here."),
            default=utility_default, kind="enum",
            choices=tuple(dict.fromkeys(((utility_stored,) if utility_stored else ()) + roles)),
            group="models", binding="routing", nest="models", field="utility", order=3, featured=True),
        # The summariser (`core.compaction`): any enrolled model. Unset is `FOLLOWS_CHAT`, the chat's model,
        # so the request reuses the provider's cache; a pick is sent the whole conversation. An agent cannot
        # write it.
        resolve_mod.SUMMARISER_KEY: Setting(
            key=resolve_mod.SUMMARISER_KEY, label="Summariser model",
            help=("The model that writes the summary of a long chat, so the chat can carry on. Unset it is the model the chat runs on, which keeps the summary cheap on a provider that caches. "
                  "Any model you have enrolled can be named, and it is sent the whole conversation."),
            default=roles_mod.FOLLOWS_CHAT, kind="enum",
            choices=tuple(dict.fromkeys((roles_mod.FOLLOWS_CHAT, *((summariser_stored,) if summariser_stored else ()), *roles))),
            group="models", binding="routing", nest="models", field="summariser", order=4, featured=True),
        # The page reader: reads each fetched page so the chat model never gets the page. `auto` is
        # `autos.reader`, shown and never applied over a pick; named models come from the chat chain's rows.
        resolve_mod.READER_KEY: Setting(
            key=resolve_mod.READER_KEY, label="Model that reads web pages",
            help=("Reads each page the assistant fetches, so your chat model sees only its short answer. Auto reads with "
                  "your chat model, else the local model; or name any model you have enrolled. "
                  f"Auto reads with {autos.reader(dial_mod.current().model_chain('chat'))[1]} here."),
            default="auto", kind="enum",
            choices=tuple(dict.fromkeys((*resolve_mod.READER_CLASSES, *((reader_stored,) if reader_stored else ()), *roles))),
            group="models", binding="routing", nest="models", field="reader_class", order=4),
        # The security reviewer's model: says concur or challenge at the pause; it advises and the card still
        # waits. `OPENASSIST_REVIEWER_MODEL` is this lever's default.
        reviewer_mod.MODEL_KEY: Setting(
            key=reviewer_mod.MODEL_KEY, label="Security reviewer's model",
            help=("The second model that reads a card's call before you do and says concur or challenge. It only advises: the card still waits for you. "
                  "Chain is the models of the run it reads along. A model on this machine keeps what it reads at home; a cloud model is sent the call."),
            default=reviewer_mod.env_default(), kind="enum",
            choices=tuple(dict.fromkeys((reviewer_mod.CHAIN, *((reviewer_stored,) if reviewer_stored else ()), *roles))),
            group="models", binding="routing", nest="models", field="reviewer", order=5),
        # The embedder (`core.memory.adapters.embedder`), on by default. Local models only: a vector is the
        # owner's text in another form, so no cloud embedder is offered. Off, memory is searched by words and
        # Today says so.
        "models.embedder_on": Setting(
            key="models.embedder_on", label="Find notes by meaning",
            help=("Finds a note by what it says, not only by its words: a question about the invoice finds the receipt. It runs on this machine and your notes are never sent out for it. "
                  "Off, memory is searched by its words alone."),
            default=True, kind="bool",
            group="models", binding="routing", nest="models", field="embedder_on", order=6),
        "models.embedder": Setting(
            key="models.embedder", label="Embedding model",
            help="The model on this machine that turns a note into numbers for meaning search. Changing it makes the notes be embedded again, and keyword search serves meanwhile.",
            default=embeddings_mod.DEFAULT_EMBED_MODEL, kind="enum",
            choices=one_per_model((*((embedder_stored,) if embedder_stored else ()), embeddings_mod.DEFAULT_EMBED_MODEL), embedders(rows)),
            group="models", binding="routing", nest="models", field="embedder", order=7),
        # How hard each role's model thinks (`core.inference.model.effort_for`): the role's, never a provider's. Auto is the role's own default
        # (`routing.EFFORT_AUTO`). An agent cannot write it: thinking is billed as output.
        **{f"models.effort.{role}": Setting(
            key=f"models.effort.{role}", label="Thinking",
            help=("How much the model thinks before it answers on this job. Auto is the job's default; Off sends the provider's off switch. "
                  "Thinking is billed as output, so a higher level costs more and takes longer."),
            default="auto", kind="enum", choices=dial_mod.EFFORTS,
            group="models", binding="routing", nest="models.effort", field=role, order=8) for role in ROLES},
    }
    return out
