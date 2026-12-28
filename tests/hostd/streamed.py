"""A stand-in provider's reply, made relayable.

`httpx.Response(200, json=...)` is read as it is built, so hostd's relay (`forward._relay`) meets `httpx.StreamConsumed` on the first chunk. A real provider's
answer is a stream, and a relay that breaks closes its reservation at what it delivered, so a stand-in whose body cannot be streamed makes every test that reads the ledger
afterwards see a broken call. `streamed` gives such a reply a stream with the same status, headers and bytes; one that is already a stream passes through.
"""

from __future__ import annotations

import httpx

__all__ = ["streamed"]


def streamed(response: httpx.Response) -> httpx.Response:
    if not response.is_stream_consumed:
        return response
    return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))
