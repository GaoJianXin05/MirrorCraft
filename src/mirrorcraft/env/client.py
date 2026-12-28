"""JSON-RPC client that spawns and talks to ``node env/src/main.js``."""

from __future__ import annotations

import collections
import itertools
import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import InfraFault

DEFAULT_SCRIPT = Path(__file__).resolve().parents[3] / "env" / "src" / "main.js"

EventHandler = Callable[[str, Any], None]


class EnvError(RuntimeError):
    """An error returned by the env process for one call."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.data = data


class EnvDied(InfraFault):
    """The env process exited or stopped answering."""


class EnvClient:
    def __init__(
        self,
        node: str = "node",
        script: Path | None = None,
        *,
        default_timeout_s: float = 60.0,
        on_event: EventHandler | None = None,
    ) -> None:
        self.node = node
        self.script = Path(script) if script else DEFAULT_SCRIPT
        self.default_timeout_s = default_timeout_s
        self.on_event = on_event
        self.events: collections.deque[tuple[str, Any]] = collections.deque(maxlen=1000)
        self.process: subprocess.Popen[str] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, list[Any]] = {}
        self._lock = threading.Lock()
        self._stderr: collections.deque[str] = collections.deque(maxlen=200)
        self._threads: list[threading.Thread] = []

    @classmethod
    def from_config(cls, cfg: MirrorCraftConfig, **kwargs: Any) -> EnvClient:
        return cls(cfg.env.node, cfg.env.script, **kwargs)

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> EnvClient:
        if not self.script.is_file():
            raise EnvDied(f"env script not found: {self.script}")
        try:
            self.process = subprocess.Popen(
                [self.node, str(self.script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            raise EnvDied(f"could not start {self.node!r}: {exc}") from exc
        for target, name in ((self._read_stdout, "env-stdout"), (self._read_stderr, "env-stderr")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        return self

    def close(self, timeout_s: float = 10.0) -> None:
        proc = self.process
        if proc is None:
            return
        if proc.poll() is None:
            try:
                self.call("shutdown", timeout=timeout_s)
            except (EnvError, EnvDied):
                pass
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=timeout_s)
        for thread in self._threads:
            thread.join(timeout=2)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        self.process = None

    def __enter__(self) -> EnvClient:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def stderr_tail(self, n: int = 30) -> str:
        return "\n".join(list(self._stderr)[-n:])

    # ------------------------------------------------------------------ calls

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        proc = self.process
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise EnvDied(f"env process is not running\n{self.stderr_tail()}")
        req_id = next(self._ids)
        done = threading.Event()
        with self._lock:
            self._pending[req_id] = [done, None]
        message = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        try:
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
        except OSError as exc:
            with self._lock:
                self._pending.pop(req_id, None)
            raise EnvDied(f"env process closed its input: {exc}") from exc
        limit = self.default_timeout_s if timeout is None else timeout
        if not done.wait(limit):
            with self._lock:
                self._pending.pop(req_id, None)
            raise EnvDied(f"env call {method!r} timed out after {limit:.0f}s")
        with self._lock:
            _, reply = self._pending.pop(req_id)
        if reply is None:
            raise EnvDied(f"env process exited during {method!r}\n{self.stderr_tail()}")
        if "error" in reply:
            err = reply["error"] or {}
            raise EnvError(int(err.get("code", -32000)), str(err.get("message", "unknown error")), err.get("data"))
        return reply.get("result")

    # ------------------------------------------------------------------ readers

    def _read_stdout(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        for line in self.process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._stderr.append(f"[non-protocol stdout] {line}")
                continue
            msg_id = msg.get("id")
            if msg_id is not None:
                with self._lock:
                    slot = self._pending.get(msg_id)
                    if slot is not None:
                        slot[1] = msg
                        slot[0].set()
            elif "method" in msg:
                event = (msg["method"], msg.get("params"))
                self.events.append(event)
                if self.on_event is not None:
                    self.on_event(*event)
        with self._lock:
            for slot in self._pending.values():
                slot[0].set()

    def _read_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        for line in self.process.stderr:
            self._stderr.append(line.rstrip("\r\n"))
