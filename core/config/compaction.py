"""`CHARS_PER_TOKEN`'s one home: the estimator's rate, read by packages that may not import each other (`core.compaction`, `core.inference.model`, `core.tools.discovery`,
`core.api.v1.plugins_fit`). `core/config` sits below them all, so this is the one number they read rather than copies that could drift."""

from __future__ import annotations

__all__ = ["CHARS_PER_TOKEN", "IMAGE_TOKENS"]

#: The estimator's rate everywhere a prompt is sized without a tokenizer: a token is about this many characters.
CHARS_PER_TOKEN = 4

#: What the estimator counts one image at, never its base64: about what Anthropic bills an image it scales down. hostd reserves
#: more (`core.config.wire.image_tokens_max`).
IMAGE_TOKENS = 1_600
