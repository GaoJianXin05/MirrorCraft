"""Exception hierarchy.

MirrorCraft separates *infrastructure faults* from *evaluation outcomes*:
an infrastructure fault (server failed to start, missing datapack, client
disconnect) means the episode never measured the agent and must be rerun
under the same episode id. Deaths, exhausted budgets and bad plans are
outcomes and are never raised as exceptions of this kind.
"""

from __future__ import annotations


class MirrorCraftError(Exception):
    """Base class for all MirrorCraft errors."""


class ConfigError(MirrorCraftError):
    """The configuration is missing, malformed or inconsistent."""


class InfraFault(MirrorCraftError):
    """The episode could not be evaluated because the infrastructure failed."""


class EulaNotAccepted(InfraFault):
    """The Minecraft EULA has not been accepted by the user."""

    def __init__(self) -> None:
        super().__init__(
            "The Minecraft server requires you to accept the Minecraft EULA "
            "(https://aka.ms/MinecraftEULA). Read it, then set "
            "`minecraft.accept_eula: true` in your config or pass "
            "`--set minecraft.accept_eula=true`."
        )


class ServerStartError(InfraFault):
    """The managed Minecraft server did not become ready."""


class JarNotFound(MirrorCraftError):
    """No server jar is available for the requested Minecraft version."""
