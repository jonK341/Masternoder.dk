"""Network health: honest counts of meaningful economic events only."""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

# Dust / noise below this MN2 amount is excluded from "meaningful" totals.
DEFAULT_DUST_MN2 = 0.0001

# Kind → public label for explorer-style honesty metrics.
KIND_LABELS: dict[str, str] = {
    "job_fund": "job_escrow",
    "job_settle": "job_payment",
    "job_refund": "job_refund",
    "job_milestone": "job_milestone",
    "mesh_pay": "agent_mesh_pay",
    "reputation_stake": "stake",
    "reputation_unstake": "unstake",
    "reputation_slash": "slash",
    "referral_pay": "referral_commission",
    "shop_spend": "shop_sink",
    "casino_buyin": "casino_sink",
}

MEANINGFUL_KINDS = frozenset(KIND_LABELS.keys())


def network_health(
    events: Iterable[dict[str, Any]],
    *,
    dust_mn2: float = DEFAULT_DUST_MN2,
) -> dict[str, Any]:
    """Aggregate typed meaningful txs; filter dust and unknown/wash kinds."""
    by_kind: Counter[str] = Counter()
    by_label: Counter[str] = Counter()
    by_limb: Counter[str] = Counter()
    volume_by_label: dict[str, float] = {}
    meaningful = 0
    dust_filtered = 0
    ignored = 0
    total_volume = 0.0

    for ev in events:
        kind = str(ev.get("kind") or "")
        amount = float(ev.get("amount_mn2") or 0)
        limb = str(ev.get("limb") or "unknown")
        if kind not in MEANINGFUL_KINDS:
            ignored += 1
            continue
        if amount < dust_mn2:
            dust_filtered += 1
            continue
        label = KIND_LABELS[kind]
        by_kind[kind] += 1
        by_label[label] += 1
        by_limb[limb] += 1
        volume_by_label[label] = round(volume_by_label.get(label, 0.0) + amount, 8)
        meaningful += 1
        total_volume = round(total_volume + amount, 8)

    return {
        "meaningful_tx_count": meaningful,
        "total_volume_mn2": total_volume,
        "dust_filtered": dust_filtered,
        "ignored_kinds": ignored,
        "dust_threshold_mn2": dust_mn2,
        "by_label": dict(by_label),
        "by_kind": dict(by_kind),
        "by_limb": dict(by_limb),
        "volume_by_label": volume_by_label,
        "labels": KIND_LABELS,
        "note": (
            "Honest network health: only job/mesh/stake/referral/shop/casino "
            "economic events above dust — no wash volume."
        ),
    }
