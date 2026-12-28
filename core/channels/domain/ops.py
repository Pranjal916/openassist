"""What the console asks the host to do on a platform (`ChannelHost.do`): one shape per `Channel` method that sends."""

from __future__ import annotations

from dataclasses import dataclass

from core.channels.domain.outbound import Body, Prompt
from core.channels.domain.refs import ChatRef, MessageRef

__all__ = ["EditOp", "Op", "PromptOp", "RetireOp", "SendOp", "ThreadOp", "TypingOp"]


@dataclass(frozen=True)
class SendOp:
    to: ChatRef
    body: Body


@dataclass(frozen=True)
class EditOp:
    msg: MessageRef
    text: str
    final: bool = False


@dataclass(frozen=True)
class TypingOp:
    to: ChatRef


@dataclass(frozen=True)
class ThreadOp:
    at: MessageRef
    title: str


@dataclass(frozen=True)
class PromptOp:
    to: ChatRef
    card: Prompt


@dataclass(frozen=True)
class RetireOp:
    msg: MessageRef
    outcome: str


Op = SendOp | EditOp | TypingOp | ThreadOp | PromptOp | RetireOp
