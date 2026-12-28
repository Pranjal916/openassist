"""The resume half of a turn: cashing a human's approval before the model is asked anything (`ResumeMixin`)."""

from __future__ import annotations

import contextlib
import time

from core.runs import cancel as cancel_mod
from core.agent import citations
from core.agent import gate as loopgate
from core.agent import reads as reads_mod
from core.agent import sameturn
from core.agent import toolbox as tools_mod
from core.runs import record as looprecord
from core.inference import model as inference_model
from core.inference.toolsummary import NO_ARGUMENTS, summarise
from core.security import decision_mac
from core.security import metered as metered_mod
from core.agent.subagents import join as join_mod
from core.util import fingerprint as fingerprint_mod
from core.agent.loop import replay as replay_mod
from core.tools import registry
from core.tools.mcp_session import Failure, NotRecorded
from core.types import Event


class ResumeMixin:
    """`AgentLoop`'s side of a resumed turn: the owner's tap, re-verified and cashed."""

    async def _execute_approved_call(self, task, ctx, caps, started: float, workdir,
                                   authorize, attached):
        """A resume carrying an approved call executes that call first, before asking the model anything.

        Telling the model "approved, carry on" produced false completions; the human approved a specific
        action, and running it is what the approval means. A stop that landed after the resume wins: the
        checkpoint stays unspent. `self._turn_ended` tells `_run_task` whether the turn is over.
        `authorize` is a parameter because tests patch `core.agent.turn.authorize`.
        """
        self._turn_ended = False
        self._just_allowed = None
        if self.approved_call and self._stop_requested(ctx):
            yield self._terminal(task, ctx, cancel_mod.STATUS, started, "stopped by you")
            self._turn_ended = True
            return
        if self.approved_call:
            call = self.approved_call
            self.approved_call = None
            if call.get("skipped"):
                # A deny that lets the run carry on: the step is recorded and the model told in words.
                told = ("Not run: the person you work for said no to this call. "
                        "Do not retry it; continue with what you may do without it, and "
                        'say what you could not do, speaking to them as "you" '
                        '("you said no to this").')
                yield Event(
                    trace_id=ctx.trace_id, span_id=call["span_id"], kind="tool_call",
                    provider=self.provider, model=self.model, tier=self.tier,
                    tool=call["tool"], ns=task.ns, allowed=0,
                    latency_ms=0, status="denied",
                    input_summary=summarise(call["tool"], call.get("arguments") or {}),
                    tool_input=call.get("arguments") or {},
                    says=told,
                )
                self._append(
                    {"role": "tool", "tool_call_id": call["span_id"],
                     "name": call["tool"], "content": self._with_what_ended(ctx.trace_id, citations.told(told))})
                # ITS TWIN IN THE SAME REPLY is refused with it, or the model sends it again and the owner is asked twice.
                sameturn.answer_siblings(self.messages, call, self._NOT_RUN["needs_approval"], sameturn.SAME_AS_DENIED)
                self._checkpoint(ctx.trace_id, "messages", self.messages)
                self._checkpoint(ctx.trace_id, "pending_approval", {**call, "done": True})
                self.pending_approval = None
            else:
                resumed_began = time.monotonic()
                # WHO PERFORMS IT, read off its record (`core.tools.registry`); a plugin's tool is the run's, and is `ROOM` once `attached` says it holds it.
                kind = registry.performer(call["tool"])
                # The owner's tap may be irreversible, so a Stop lets it finish and records the result; cutting
                # it could leave an error over an effect that happened.
                shield = contextlib.ExitStack()
                shield.enter_context(self._shield(call["tool"]))
                metered_mod.tool_started(ctx.trace_id, call["span_id"], call["tool"], summarise(call["tool"], call.get("arguments") or {}))
                approval = self._approval_for(ctx.trace_id, call["span_id"], call["tool"])
                # The guard binds, not this process (`loopgate.guard_refuses_the_resume`); a gateway-performed
                # tool is re-presented there with the tap.
                try:
                    # The offered set binds a resumed leg as it binds the first.
                    withheld = loopgate.not_offered(call["tool"], self.offered)
                    attached.expect(call["tool"], str(call.get("room") or ""))
                    # The resumed call's exec ticket, read back from the dict `guard_refuses_the_resume` fills.
                    ticket_out: dict = {}
                    refused = (f"Not run: {withheld}." if withheld else
                               loopgate.guard_refuses_the_resume(
                                   call, approval, ns=task.ns, workdir=workdir,
                                   trace_id=ctx.trace_id, authorize=authorize,
                                   conn=self.conn, ticket_out=ticket_out, rooms=attached))
                    if refused is not None:
                        result = None
                    elif kind == registry.GATEWAY:
                        result = reads_mod.shown(call["tool"], call["span_id"], loopgate.perform_through_the_guard(
                            call, approval, ns=task.ns, workdir=workdir,
                            trace_id=ctx.trace_id, conn=self.conn))
                    elif attached.handles(call["tool"]):
                        kind = registry.ROOM
                        # A tapped MCP call is run by its server on the resumed leg, as in `dispatch.py`.
                        answer = attached.call(
                            call["tool"], call.get("arguments") or {}, ticket=ticket_out.get("ticket", ""),
                            ns=str(call.get("ns") or task.ns), span=call["span_id"])
                        # A server's failure sentence is a failed call on the ledger.
                        result = looprecord.ToolResult(
                            answer, ("unrecorded" if isinstance(answer, NotRecorded) else "exception") if isinstance(answer, Failure) else None)
                    else:
                        result = reads_mod.shown(call["tool"], call["span_id"], tools_mod.perform(
                            call["tool"], call.get("arguments") or {},
                            conn=self.conn, ns=task.ns, cwd=workdir,
                            client=self.client, model=self.model,
                            # Which tap authorised this, looked up: the checkpoint predates the approval row.
                            trace_id=ctx.trace_id,
                            span_id=call["span_id"],
                            approval_id=self._approval_id_for(ctx.trace_id, call["span_id"]),
                            approval=approval,
                            conversation=self._conversation_of(ctx.trace_id),
                            ticket=ticket_out.get("ticket", ""),
                            posture=ticket_out.get("posture"),
                        ))
                except loopgate.AskedAgain:
                    # The tap did not verify for this call: a fresh card, and the run parks. Nothing ran.
                    self.pending_approval, told = loopgate.ask_again(
                        self.conn, call, trace_id=ctx.trace_id)
                    yield Event(
                        trace_id=ctx.trace_id, span_id=call["span_id"], kind="tool_call",
                        provider=self.provider, model=self.model, tier=self.tier,
                        tool=call["tool"], ns=task.ns, allowed=0,
                        latency_ms=int((time.monotonic() - resumed_began) * 1000),
                        status="needs_approval",
                        input_summary=summarise(call["tool"], call.get("arguments") or {}),
                        tool_input=call.get("arguments") or {},
                        says=told,
                    )
                    self._checkpoint(ctx.trace_id, "pending_approval", self.pending_approval)
                    self.last_output = told
                    yield self._terminal(task, ctx, "needs_approval", started, told)
                    self._turn_ended = True
                    return
                finally:
                    # THE SHIELD LIFTS WHATEVER HAPPENED INSIDE: the call ended, was refused, asked again, or raised.
                    shield.close()
                if refused is None:
                    self._let_finish(call["tool"], ctx)             # only a call that really ran was "let finish"
                record = (looprecord.recorded(result) if refused is None
                          else {"status": "denied", "says": refused})
                output = record["says"]
                # A call that ran and returned is a source whatever its exit code (the dispatch rule): the exit is the row's outcome.
                ran_ok = refused is None and record["reason"] is None
                number = self._claim(worked=ran_ok)
                yield Event(
                    trace_id=ctx.trace_id, span_id=call["span_id"], kind="tool_call",
                    provider=self.provider, model=self.model, tier=self.tier, source=number,
                    tool=call["tool"], ns=task.ns, allowed=0 if refused else 1,
                    # This call's own clock; the run's spans the owner's wait.
                    latency_ms=int((time.monotonic() - resumed_began) * 1000),
                    input_summary=summarise(call["tool"], call.get("arguments") or {}),
                    tool_input=call.get("arguments") or {},
                    hosts=(attached.hosts_of(call["tool"])
                           if not refused and kind == registry.ROOM else None), **record)
                if not refused:
                    self._ran.append((call["tool"], call.get("arguments") or {}, output))
                told = (tools_mod.plugin_data(call["tool"], str(output))
                        if not refused and kind == registry.ROOM else output)
                told = self._inlined(ctx, call["tool"], call["span_id"], str(told))     # a fenced result is cut inside its fence (`inline.shown`)
                if ran_ok and kind == registry.ROOM:
                    page, shown = self._page_after(inference_model.ToolCall(call["span_id"], call["tool"], call.get("arguments") or {}), task, ctx, "", workdir,
                                                   authorize, attached, self._wall_left(caps))
                    if page is not None:
                        yield page
                    told += shown
                told = citations.told(citations.defuse(told)) if number is None else citations.numbered(number, told)
                self._append(
                    {"role": "tool", "tool_call_id": call["span_id"], "name": call["tool"],
                     "content": self._with_what_ended(ctx.trace_id, told)})
                self._checkpoint(ctx.trace_id, "messages", self.messages)
                # Spend the approval: checkpoints are append-only, so `done` is written, or one tap could be
                # cashed again by any later resume of the trace.
                # A twin of this call in the same reply is told what became of it, or the model sends it again.
                if sameturn.answer_siblings(self.messages, call, self._NOT_RUN["needs_approval"],
                                            sameturn.SAME_AS_ALLOWED if ran_ok else sameturn.SAME_AS_TRIED):
                    self._checkpoint(ctx.trace_id, "messages", self.messages)
                self._checkpoint(ctx.trace_id, "pending_approval",
                                 {**call, "done": True, "executed_ms": int(time.time() * 1000)})
                # THE NEXT CALL MAY BE THIS ONE AGAIN, and is then told it ran (`sameturn.repeats_allowed`): one tap, one run.
                if ran_ok:
                    self._just_allowed = (call["tool"], call.get("arguments") or {})

    def _with_what_ended(self, trace_id: str, told: str) -> str:
        """The resumed call's result, with what happened to its background tasks while the run waited.

        Otherwise the history's stale "still waiting" is repeated. A tool result, since a report is task data."""
        update = join_mod.ended_since(self.conn, trace_id, self.messages)
        return f"{told}\n\n{update}" if update else told

    def _approval_for(self, trace_id: str, span_id: str, tool: str):
        """The owner's tap, in the shape the gateway wants it re-presented in.

        A resumed call is decided again, not executed from its checkpoint: every rule above the approval still
        applies, and only the fingerprint holder can tell a different command from the card's. `None` without
        a tap or fingerprint, so the gateway pauses again.
        """
        row = replay_mod.approval_for(self.conn, trace_id, span_id)
        if row is None:
            return None
        # The owner's own edit wins: they approved the amended call.
        sha = row.get("amended_sha256") or row.get("input_sha256")
        if not sha or not row.get("id"):
            return None
        # The digest is a person's reading, never compared, but the gateway wants one present.
        digest = str(row.get("input_digest") or "")
        if not digest and str(sha) == fingerprint_mod.input_sha256(
                str(row.get("tool") or tool), {}, str(row.get("ns") or ""), str(row.get("cwd") or "")):
            digest = NO_ARGUMENTS            # decided from the fingerprint of the call, never from the absence of text
        return tools_mod.Approval(
            approval_id=str(row["id"]), tool=str(row.get("tool") or tool),
            digest=digest, sha256=str(sha),
            decided_at=str(row.get("decided_at") or ""),
            mac=str(row.get("decided_mac") or ""),
            # Both widening scopes are signed into the tag, so both travel with it; any other word is none.
            scope=str(row.get("scope") or "") if row.get("scope") in (decision_mac.SCOPE_RUN, decision_mac.SCOPE_MARK) else "")

    def _approval_id_for(self, trace_id: str, span_id: str) -> str | None:
        return looprecord.approval_id_for(self.conn, trace_id, span_id)
