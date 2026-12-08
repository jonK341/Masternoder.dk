"""Registry of daemon limbs (vital automatic mechanics under the head)."""

from __future__ import annotations

from typing import Any

from mn2_limb_daemon.limbs.base import Limb, LimbStatus
from mn2_limb_daemon.limbs.mesh import MeshLimb
from mn2_limb_daemon.limbs.place import PlaceLimb
from mn2_limb_daemon.limbs.referral import ReferralLimb
from mn2_limb_daemon.limbs.reputation import ReputationLimb
from mn2_limb_daemon.limbs.sinks import SinksLimb


class LimbRegistry:
    def __init__(self) -> None:
        self._limbs: dict[str, Limb] = {
            "place": PlaceLimb(),
            "mesh": MeshLimb(),
            "reputation": ReputationLimb(),
            "referral": ReferralLimb(),
            "sinks": SinksLimb(),
        }

    def names(self) -> list[str]:
        return list(self._limbs.keys())

    def get(self, name: str) -> Limb | None:
        return self._limbs.get(name)

    def configure_all(self, limbs_config: dict[str, Any]) -> None:
        for name, limb in self._limbs.items():
            limb.configure(limbs_config.get(name, {}) or {})

    def status_all(self) -> list[dict[str, Any]]:
        return [limb.status().to_dict() for limb in self._limbs.values()]

    def enable(self, name: str) -> LimbStatus | None:
        limb = self._limbs.get(name)
        if limb is None:
            return None
        return limb.enable()

    def disable(self, name: str) -> LimbStatus | None:
        limb = self._limbs.get(name)
        if limb is None:
            return None
        return limb.disable()

    def tick_enabled(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for limb in self._limbs.values():
            if limb.enabled:
                results.append(limb.tick())
        return results

    def total_events(self) -> int:
        return sum(limb.events for limb in self._limbs.values())
