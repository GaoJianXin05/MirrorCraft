"""A minimal RCON server that reproduces the vanilla server's framing, for tests.

Like Minecraft's ``RconClient`` thread, it handles each request with a single
``recv`` of at most 1460 bytes and closes the connection unless that read is
exactly one packet. A short pause before each read makes it deterministic that
two back-to-back packets from a client end up in the same read, as they can on
a real server.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from collections.abc import Callable

READ_SIZE = 1460


def _pack(req_id: int, ptype: int, body: str) -> bytes:
    payload = body.encode("utf-8")
    return struct.pack("<iii", len(payload) + 10, req_id, ptype) + payload + b"\x00\x00"


class FakeRconServer:
    def __init__(
        self,
        host: str,
        port: int,
        password: str,
        handler: Callable[[str], str],
        max_chunk: int = 4096,
        read_delay_s: float = 0.02,
    ) -> None:
        self.host = host
        self.password = password
        self.handler = handler
        self.max_chunk = max_chunk
        self.read_delay_s = read_delay_s
        self.dropped_connections = 0
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port))
        self._sock.listen()
        self.port = self._sock.getsockname()[1]
        self._closed = threading.Event()

    def start(self) -> FakeRconServer:
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self

    def close(self) -> None:
        self._closed.set()
        try:
            self._sock.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._closed.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        authed = False
        with conn:
            try:
                while True:
                    time.sleep(self.read_delay_s)
                    raw = conn.recv(READ_SIZE)
                    if len(raw) < 10:
                        return
                    (length,) = struct.unpack("<i", raw[:4])
                    if length != len(raw) - 4:
                        # Vanilla behaviour: anything but exactly one packet per read ends the session.
                        self.dropped_connections += 1
                        return
                    data = raw[4:]
                    req_id, ptype = struct.unpack("<ii", data[:8])
                    body = data[8:-2].decode("utf-8")
                    if ptype == 3:
                        authed = body == self.password
                        conn.sendall(_pack(req_id if authed else -1, 2, ""))
                    elif ptype == 2 and authed:
                        response = self.handler(body)
                        chunks = [response[i : i + self.max_chunk] for i in range(0, len(response), self.max_chunk)] or [""]
                        for chunk in chunks:
                            conn.sendall(_pack(req_id, 0, chunk))
                    else:
                        conn.sendall(_pack(req_id, 0, f"Unknown request {ptype:x}"))
            except (ConnectionError, OSError, struct.error):
                return
