"""High-level handle on the Node body: connect, observe, act."""

from __future__ import annotations

from types import TracebackType
from typing import Any

from mirrorcraft.core.config import MirrorCraftConfig
from mirrorcraft.core.errors import InfraFault
from mirrorcraft.env.client import EnvClient, EnvError
from mirrorcraft.env.skills import SkillSpec, default_spec
from mirrorcraft.env.types import ActionResult, Observation


class BodyError(InfraFault):
    """The body could not be started or connected (an infrastructure problem, not an agent error)."""


class Body:
    """One agent body on one server.

    ``act`` never raises for agent mistakes: bad arguments, missing items and unreachable
    targets come back as an :class:`ActionResult` with a non-``ok`` status. Only infrastructure
    failures (env process died, disconnect) raise.
    """

    def __init__(self, cfg: MirrorCraftConfig, client: EnvClient | None = None) -> None:
        self.cfg = cfg
        self.client = client or EnvClient.from_config(cfg)
        self._owns_client = client is None
        self.spec: SkillSpec = default_spec()
        self.info: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> Body:
        if self.client.process is None:
            self.client.start()
        ping = self.client.call("ping")
        if not ping.get("mineflayer"):
            raise BodyError("mineflayer is not installed: run `npm install` in env/")
        remote = SkillSpec.from_dict(self.client.call("skills"))
        if remote.version != self.spec.version or remote.names != self.spec.names:
            raise BodyError("the Node body and the Python package disagree on the skill spec; reinstall both")
        return self

    def connect(self, host: str, port: int, *, username: str | None = None) -> dict[str, Any]:
        env = self.cfg.env
        params = {
            "host": host,
            "port": port,
            "username": username or env.username,
            "version": self.cfg.minecraft.version,
            "timeoutMs": int(env.connect_timeout_s * 1000),
            "options": dict(env.body),
        }
        try:
            self.info = self.client.call("connect", params, timeout=env.connect_timeout_s + 15)
        except EnvError as exc:
            raise BodyError(f"body could not join {host}:{port}: {exc}") from exc
        return self.info

    def close(self) -> None:
        try:
            if self.client.process is not None:
                self.client.call("close", timeout=10)
        except (EnvError, InfraFault):
            pass
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> Body:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ use

    @property
    def options(self) -> dict[str, Any]:
        return dict(self.info.get("options") or {})

    def observe(self, blocks: list[str] | None = None) -> Observation:
        params = {"blocks": blocks} if blocks else {}
        return Observation.model_validate(self.client.call("observe", params, timeout=30))

    def inventory(self) -> dict[str, int]:
        return dict(self.client.call("inventory", timeout=30))

    def act(self, skill: str, args: dict[str, Any] | None = None, **kwargs: Any) -> ActionResult:
        payload = {**(args or {}), **kwargs}
        limit_ms = self.options.get("action_timeout_ms", 180_000)
        reply = self.client.call("act", {"skill": skill, "args": payload}, timeout=limit_ms / 1000 + 30)
        return ActionResult.model_validate(reply)
