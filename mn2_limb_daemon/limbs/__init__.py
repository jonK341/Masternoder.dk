"""Limb plugins — vital automatic mechanics controlled by the head."""

from mn2_limb_daemon.limbs.base import Limb, LimbStatus
from mn2_limb_daemon.limbs.mesh import MeshLimb
from mn2_limb_daemon.limbs.place import PlaceLimb
from mn2_limb_daemon.limbs.referral import ReferralLimb
from mn2_limb_daemon.limbs.registry import LimbRegistry
from mn2_limb_daemon.limbs.reputation import ReputationLimb
from mn2_limb_daemon.limbs.sinks import SinksLimb

__all__ = [
    "Limb",
    "LimbStatus",
    "LimbRegistry",
    "PlaceLimb",
    "MeshLimb",
    "ReputationLimb",
    "ReferralLimb",
    "SinksLimb",
]
