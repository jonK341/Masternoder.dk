"""Limb contract for the MN2 limb daemon."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LimbStatus:
    name: str
    enabled: bool
    ready: bool
    description: str
    events: int = 0
    last_error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "enabled": self.enabled,
            "ready": self.ready,
            "description": self.description,
            "events": self.events,
            "last_error": self.last_error,
            "detail": self.detail,
        }


class Limb(ABC):
    """One product arm/leg of the daemon. Limbs do real economic work only."""

    name: str = "limb"
    description: str = ""

    def __init__(self) -> None:
        self.enabled = False
        self.events = 0
        self.last_error: str | None = None

    @abstractmethod
    def configure(self, settings: dict[str, Any]) -> None:
        """Apply limb-specific settings from controller config."""

    def enable(self) -> LimbStatus:
        self.enabled = True
        self.last_error = None
        return self.status()

    def disable(self) -> LimbStatus:
        self.enabled = False
        return self.status()

    def tick(self) -> dict[str, Any]:
        """One scheduler tick. Stub limbs return idle; live limbs do real work."""
        if not self.enabled:
            return {"ok": True, "limb": self.name, "action": "idle", "reason": "disabled"}
        try:
            result = self.run_tick()
            return result
        except Exception as exc:  # noqa: BLE001 — surface to controller UI
            self.last_error = str(exc)
            return {"ok": False, "limb": self.name, "error": str(exc)}

    @abstractmethod
    def run_tick(self) -> dict[str, Any]:
        """Perform one unit of real product work when enabled."""

    def status(self) -> LimbStatus:
        return LimbStatus(
            name=self.name,
            enabled=self.enabled,
            ready=self.is_ready(),
            description=self.description,
            events=self.events,
            last_error=self.last_error,
            detail=self.detail(),
        )

    def is_ready(self) -> bool:
        return True

    def detail(self) -> dict[str, Any]:
        return {}
