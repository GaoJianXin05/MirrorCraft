"""Minecraft RCON client (Source RCON protocol), dependency-free.

Two quirks of the vanilla server shape this client:

* The server reads each request with a single ``read`` of at most 1460 bytes
  and drops the connection unless that read holds exactly one packet. So we
  never have more than one packet in flight: each request waits for its reply.
* Replies longer than 4096 characters are split into several packets. Only
  when a reply chunk is that long do we send a follow-up packet of an unknown
  type; the server answers it ("Unknown request ...") under its own id after
  it has written every chunk, which marks the end of the long reply.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from types import TracebackType

from mirrorcraft.core.errors import InfraFault

TYPE_RESPONSE = 0
TYPE_COMMAND = 2
TYPE_LOGIN = 3
CHUNK_CHARS = 4096
"""The server splits replies into chunks of this many characters."""
MAX_REQUEST_BYTES = 1460 - 14
"""Largest command body the vanilla server accepts in one read."""
_MAX_BODY = 4096 * 4


class RconError(InfraFault):
    pass


class RconAuthError(RconError):
    pass


class RconClient:
    def __init__(self, host: str, port: int, password: str, timeout: float = 15.0) -> None:
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._next_id = 1
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ connection

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self) -> RconClient:
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        self._sock = sock
        req_id = self._new_id()
        try:
            self._send(req_id, TYPE_LOGIN, self.password)
            while True:
                resp_id, _type, _body = self._recv()
                if resp_id == -1:
                    raise RconAuthError("RCON authentication failed (wrong password)")
                if resp_id == req_id:
                    return self
        except BaseException:
            self.close()
            raise

    def connect_with_retry(self, deadline_s: float, interval_s: float = 0.5) -> RconClient:
        end = time.monotonic() + deadline_s
        last: Exception | None = None
        while time.monotonic() < end:
            try:
                return self.connect()
            except RconAuthError:
                raise
            except OSError as exc:
                last = exc
                time.sleep(interval_s)
        raise RconError(f"could not connect to RCON at {self.host}:{self.port}: {last}")

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def __enter__(self) -> RconClient:
        if not self.connected:
            self.connect()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ commands

    def command(self, cmd: str) -> str:
        if "\n" in cmd or "\r" in cmd:
            raise ValueError("RCON commands must be a single line")
        if len(cmd.encode("utf-8")) > MAX_REQUEST_BYTES:
            raise ValueError(f"RCON command longer than {MAX_REQUEST_BYTES} bytes")
        with self._lock:
            if self._sock is None:
                raise RconError("RCON is not connected")
            cmd_id = self._new_id()
            try:
                self._send(cmd_id, TYPE_COMMAND, cmd)
                body = self._recv_for(cmd_id)
                if len(body) < CHUNK_CHARS:
                    return body
                # Possibly split: ask for an end marker now that the server is done writing.
                end_id = self._new_id()
                self._send(end_id, TYPE_RESPONSE, "")
                parts = [body]
                while True:
                    resp_id, _type, chunk = self._recv()
                    if resp_id == cmd_id:
                        parts.append(chunk)
                    elif resp_id == end_id:
                        return "".join(parts)
            except OSError as exc:
                self.close()
                raise RconError(f"RCON command failed: {exc}") from exc

    def _recv_for(self, req_id: int) -> str:
        while True:
            resp_id, _type, body = self._recv()
            if resp_id == req_id:
                return body

    # ------------------------------------------------------------------ framing

    def _new_id(self) -> int:
        value = self._next_id
        self._next_id = 1 if self._next_id >= 2**31 - 2 else self._next_id + 1
        return value

    def _send(self, req_id: int, ptype: int, body: str) -> None:
        assert self._sock is not None
        payload = body.encode("utf-8")
        packet = struct.pack("<iii", len(payload) + 10, req_id, ptype) + payload + b"\x00\x00"
        self._sock.sendall(packet)

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        chunks, remaining = [], n
        while remaining:
            chunk = self._sock.recv(remaining)
            if not chunk:
                raise ConnectionError("RCON connection closed by server")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _recv(self) -> tuple[int, int, str]:
        (length,) = struct.unpack("<i", self._recv_exact(4))
        if length < 10 or length > _MAX_BODY + 10:
            raise ConnectionError(f"bad RCON packet length {length}")
        data = self._recv_exact(length)
        req_id, ptype = struct.unpack("<ii", data[:8])
        return req_id, ptype, data[8:-2].decode("utf-8", errors="replace")
