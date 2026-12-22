"""Thin threaded TCP client for the GUI.

The socket is read on a background thread.  Every decoded message is handed
to the GUI thread through the ``post`` callback (``root.after(0, ...)``) so
Tkinter widgets are only ever touched from the main thread.
"""

import socket
import threading

from server.protocol import LineReader, encode


class GameClient:
    def __init__(self, post, on_welcome, on_state, on_event, on_ack,
                 on_error, on_finished, on_close):
        self.post = post
        self.on_welcome = on_welcome
        self.on_state = on_state
        self.on_event = on_event
        self.on_ack = on_ack
        self.on_error = on_error
        self.on_finished = on_finished
        self.on_close = on_close

        self.sock = None
        self.reader = LineReader()
        self._send_lock = threading.Lock()
        self._seq = 0
        self._closed = False
        self._reader_thread = None

    # ------------------------------------------------------------------ #
    def connect(self, host: str, port: int) -> None:
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(None)
        self.reader = LineReader()
        self._closed = False
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader_thread.start()

    def is_connected(self) -> bool:
        return self.sock is not None and not self._closed

    def close(self) -> None:
        self._closed = True
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass

    # ------------------------------------------------------------------ #
    def send(self, mtype: str, payload=None):
        with self._send_lock:
            self._seq += 1
            request_id = f"c{self._seq}"
            message = {"type": mtype, "requestId": request_id}
            if payload is not None:
                message["payload"] = payload
            try:
                self.sock.sendall(encode(message))
            except OSError:
                self._closed = True
                self.post(self._notify_close)
                return request_id
            return request_id

    # ------------------------------------------------------------------ #
    def _notify_close(self):
        self.on_close()

    def _reader_loop(self) -> None:
        while not self._closed:
            try:
                chunk = self.sock.recv(8192)
            except OSError:
                break
            if not chunk:
                break
            for message in self.reader.feed(chunk):
                self.post(self._dispatch, message)
        self._closed = True
        self.post(self._notify_close)

    def _dispatch(self, message: dict) -> None:
        mtype = message.get("type")
        if mtype == "WELCOME":
            self.on_welcome(message)
        elif mtype == "STATE_UPDATE":
            self.on_state(message.get("state") or {})
        elif mtype == "EVENT_LOG":
            self.on_event(message.get("event") or {})
        elif mtype == "ACK":
            self.on_ack(message.get("requestId"), message.get("data"),
                        message.get("version"))
        elif mtype == "ERROR":
            self.on_error(message.get("requestId"), message.get("code", "ERROR"),
                          message.get("message", ""))
        elif mtype == "MATCH_FINISHED":
            self.on_finished(message)
