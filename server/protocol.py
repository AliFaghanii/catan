"""Newline delimited JSON framing over a TCP byte stream.

A single ``recv`` may return half a message or several messages at once, so
the reader keeps a buffer and only emits complete lines.  UTF-8 is used
everywhere.
"""

import json


def encode(message: dict) -> bytes:
    return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")


class LineReader:
    __slots__ = ("_buffer",)

    def __init__(self):
        self._buffer = b""

    def feed(self, chunk: bytes):
        """Add raw bytes, return the list of complete decoded messages."""
        self._buffer += chunk
        messages = []
        while b"\n" in self._buffer:
            raw, self._buffer = self._buffer.split(b"\n", 1)
            raw = raw.strip()
            if not raw:
                continue
            try:
                messages.append(json.loads(raw.decode("utf-8")))
            except (UnicodeDecodeError, json.JSONDecodeError):
                messages.append({"type": "__INVALID__", "raw": raw[:200].decode("utf-8", "replace")})
        return messages

    def pending(self) -> bytes:
        return self._buffer
