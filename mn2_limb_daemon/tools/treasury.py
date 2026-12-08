"""Treasury split router — allocate fees across shop/casino/ops/dev addresses.

Transparent house books: configure recipients with weight or bps, quote a split,
then distribute (ledger by default; optional on-chain sendtoaddress).
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.rpc.send import send_mn2
from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]

DEFAULT_RECIPIENTS: list[dict[str, Any]] = [
    {"id": "shop", "label": "Shop treasury", "weight": 40, "address": ""},
    {"id": "casino", "label": "Casino treasury", "weight": 30, "address": ""},
    {"id": "ops", "label": "Ops", "weight": 20, "address": ""},
    {"id": "dev", "label": "Dev", "weight": 10, "address": ""},
]


def _normalize_recipients(raw: list[Any] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("id") or "").strip()
        if not rid:
            continue
        weight = item.get("weight")
        bps = item.get("bps")
        row = {
            "id": rid,
            "label": str(item.get("label") or rid),
            "address": str(item.get("address") or "").strip(),
            "weight": float(weight) if weight is not None else None,
            "bps": int(bps) if bps is not None else None,
            "enabled": bool(item.get("enabled", True)),
        }
        rows.append(row)
    return rows


class TreasurySplitRouter:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        fee_fn: FeeFn | None = None,
        rpc: Mn2RpcClient | None = None,
    ) -> None:
        self.store = store
        self.fee_fn = fee_fn
        self.rpc = rpc
        self._wallet_passphrase = ""
        self._wallet_unlock_seconds = 60
        self.configure(settings or {})
        data = self.store.get()
        if "distributions" not in data:
            self.store.update({"distributions": [], "stats": {}})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"
        self.min_amount_mn2 = float(settings.get("min_amount_mn2") or 0.001)
        self.dust_mn2 = float(settings.get("dust_mn2") or 0.00000001)
        recipients = _normalize_recipients(settings.get("recipients"))
        self.recipients = recipients or _normalize_recipients(DEFAULT_RECIPIENTS)
        # Optional address overrides from sinks / fee treasury
        addr_map = settings.get("addresses") if isinstance(settings.get("addresses"), dict) else {}
        for row in self.recipients:
            override = str(addr_map.get(row["id"]) or "").strip()
            if override and not row.get("address"):
                row["address"] = override
        self._wallet_passphrase = str(settings.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(settings.get("wallet_unlock_seconds") or 60)

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def bind_rpc(self, rpc: Mn2RpcClient | None) -> None:
        self.rpc = rpc

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        stats = dict(data.get("stats") or {})
        active = [r for r in self.recipients if r.get("enabled", True)]
        return {
            "enabled": self.enabled,
            "pay_mode": self.pay_mode,
            "recipients": len(active),
            "distributions": len(data.get("distributions") or []),
            "volume_mn2": float(stats.get("volume_mn2") or 0),
            "note": "Auto-split fees across shop/casino/ops/dev — transparent house books.",
        }

    def list_recipients(self) -> dict[str, Any]:
        st = self.status()
        return {
            "ok": True,
            "recipients": [dict(r) for r in self.recipients if r.get("enabled", True)],
            "enabled": st.get("enabled"),
            "pay_mode": st.get("pay_mode"),
            "distributions": st.get("distributions"),
            "volume_mn2": st.get("volume_mn2"),
        }

    def list_distributions(self, *, limit: int = 100) -> dict[str, Any]:
        rows = list(self.store.get().get("distributions") or [])
        return {"ok": True, "distributions": rows[: max(1, min(500, int(limit)))]}

    def set_recipient(
        self,
        recipient_id: str,
        *,
        address: str | None = None,
        weight: float | None = None,
        bps: int | None = None,
        label: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("treasury_splits_disabled")
        rid = (recipient_id or "").strip()
        if not rid:
            raise ValueError("recipient_id_required")
        found = None
        for row in self.recipients:
            if row.get("id") == rid:
                found = row
                break
        if found is None:
            found = {"id": rid, "label": rid, "address": "", "weight": 0.0, "bps": None, "enabled": True}
            self.recipients.append(found)
        if address is not None:
            found["address"] = address.strip()
        if weight is not None:
            found["weight"] = float(weight)
            found["bps"] = None
        if bps is not None:
            found["bps"] = int(bps)
            found["weight"] = None
        if label is not None:
            found["label"] = label.strip() or rid
        if enabled is not None:
            found["enabled"] = bool(enabled)
        return {"ok": True, "recipient": dict(found), "recipients": self.list_recipients()["recipients"]}

    def _shares(self) -> list[tuple[dict[str, Any], float]]:
        active = [r for r in self.recipients if r.get("enabled", True)]
        if not active:
            raise ValueError("no_recipients")
        # Prefer explicit bps when any recipient has bps set
        if any(r.get("bps") is not None for r in active):
            total_bps = sum(int(r.get("bps") or 0) for r in active)
            if total_bps <= 0:
                raise ValueError("bps_total_zero")
            return [(r, int(r.get("bps") or 0) / float(total_bps)) for r in active]
        total_w = sum(float(r.get("weight") or 0) for r in active)
        if total_w <= 0:
            # Equal split fallback
            frac = 1.0 / len(active)
            return [(r, frac) for r in active]
        return [(r, float(r.get("weight") or 0) / total_w) for r in active]

    def quote(self, amount_mn2: float, *, kind: str = "fee") -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("treasury_splits_disabled")
        amount = round(max(0.0, float(amount_mn2 or 0)), 8)
        if amount < self.min_amount_mn2:
            raise ValueError(f"amount_below_minimum:{amount}<{self.min_amount_mn2}")
        shares = self._shares()
        legs: list[dict[str, Any]] = []
        allocated = 0.0
        for i, (row, frac) in enumerate(shares):
            if i == len(shares) - 1:
                part = round(max(0.0, amount - allocated), 8)
            else:
                part = round(amount * frac, 8)
                allocated = round(allocated + part, 8)
            if part < self.dust_mn2:
                continue
            legs.append(
                {
                    "recipient_id": row.get("id"),
                    "label": row.get("label"),
                    "address": row.get("address") or None,
                    "fraction": round(frac, 8),
                    "amount_mn2": part,
                }
            )
        # Reconcile rounding: ensure sum == amount
        total_legs = round(sum(float(l["amount_mn2"]) for l in legs), 8)
        if legs and abs(total_legs - amount) >= self.dust_mn2:
            legs[-1]["amount_mn2"] = round(float(legs[-1]["amount_mn2"]) + (amount - total_legs), 8)
        return {
            "ok": True,
            "kind": (kind or "fee").strip().lower() or "fee",
            "gross_mn2": amount,
            "legs": legs,
            "recipients": len(legs),
            "pay_mode": self.pay_mode,
        }

    def distribute(
        self,
        amount_mn2: float,
        *,
        kind: str = "fee",
        source: str = "",
        note: str = "",
        txid: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("treasury_splits_disabled")
        quoted = self.quote(amount_mn2, kind=kind)
        legs = list(quoted.get("legs") or [])
        if not legs:
            raise ValueError("no_legs")

        protocol_fee = {"fee_mn2": 0.0, "waived": True, "kind": "treasury_split"}
        if self.fee_fn is not None:
            # Optional meta-fee on the distribution itself (usually waived for house books)
            protocol_fee = self.fee_fn(0.0, "treasury_split")

        now = time.time()
        dist_id = f"tsplit_{uuid.uuid4().hex[:12]}"
        paid_legs: list[dict[str, Any]] = []
        mode = "ledger" if dry_run else self.pay_mode

        for leg in legs:
            part = float(leg.get("amount_mn2") or 0)
            addr = str(leg.get("address") or "").strip()
            leg_txid = None
            status = "ledger"
            error = None
            if mode == "onchain" and not dry_run:
                if not addr:
                    status = "skipped_no_address"
                elif self.rpc is None:
                    status = "skipped_no_rpc"
                else:
                    try:
                        sent = send_mn2(
                            self.rpc,
                            addr,
                            part,
                            wallet_passphrase=self._wallet_passphrase,
                            unlock_seconds=self._wallet_unlock_seconds,
                        )
                        leg_txid = sent.get("txid")
                        status = "sent"
                    except (RpcError, Exception) as exc:  # noqa: BLE001
                        status = "error"
                        error = str(exc)[:200]
                        leg_txid = f"ledger:treasury_fail:{dist_id}:{leg.get('recipient_id')}"
            else:
                leg_txid = (
                    (txid or "").strip()
                    or f"ledger:treasury:{dist_id}:{leg.get('recipient_id')}"
                )
                status = "ledger"
            paid_legs.append(
                {
                    **leg,
                    "txid": leg_txid,
                    "status": status,
                    "error": error,
                }
            )

        row = {
            "distribution_id": dist_id,
            "kind": quoted.get("kind"),
            "source": (source or "").strip() or None,
            "note": (note or "").strip() or None,
            "gross_mn2": quoted.get("gross_mn2"),
            "legs": paid_legs,
            "pay_mode": mode,
            "protocol_fee": protocol_fee,
            "created_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            dists = list(data.get("distributions") or [])
            dists.insert(0, row)
            data["distributions"] = dists[:1000]
            stats = dict(data.get("stats") or {})
            stats["volume_mn2"] = round(
                float(stats.get("volume_mn2") or 0) + float(quoted.get("gross_mn2") or 0),
                8,
            )
            stats["count"] = int(stats.get("count") or 0) + 1
            data["stats"] = stats

        if not dry_run:
            self.store.mutate(_mut)
        return {
            "ok": True,
            "distribution": row if not dry_run else {**row, "dry_run": True},
            "quote": quoted,
        }
