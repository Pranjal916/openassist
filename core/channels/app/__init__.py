"""The channel's use cases: in the host, the intake every adapter delivers to (owner check, dedupe, drop counts, the ring) and the host
that connects adapters and runs operations; in the console, the pump that takes the owner's words into the chat door and the renderer
that streams a run back; both use whole-text delivery and the stream by edit."""

__all__ = ["deliver", "host", "intake", "pump", "render", "stream"]
