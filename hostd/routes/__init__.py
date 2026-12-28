"""The credentials process's routes, one module per concern.

`forward.py` is the Anthropic and OpenAI SDKs' `base_url`s and their spend settlement; `forwards.py` is the console's read of the record of each of those calls; `connectors.py` is the OAuth dance and the token store; `account.py` is the
owner's username and password; `providers.py` is holding, forgetting and listing a provider's
key; `roomsecrets.py` is the rooms broker's route for the secrets a room's spec names; `vaultmeta.py` is what the vault holds, never a value, and the owner's typing, replacing and forgetting of an entry; `channels.py` is the chat channels' enrolment, events and sends, the console's alone. Does not own the wire shapes, the
ledger or the vault itself — those stay at `hostd/` top. Import-free on
purpose: consumers import submodules by full path.
"""

__all__ = ["account", "channels", "connectors", "forward", "forwards", "providers", "proxylist", "roomsecrets", "vaultmeta"]
