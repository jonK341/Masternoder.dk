"""Watchtower — third-party observers attest job delivery for dispute quality.

Watchers register (optional peer link), then attest place jobs / escrow refs.
Attestations form evidence packs that recommend release vs refund on dispute.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]
ALLOWED_VERDICTS = frozenset({"delivered", "not_delivered", "partial", "inconclusive"})
ALLOWED_SUBJECTS = frozenset({"place_job", "escrow", "mesh_call", "custom"})


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def evidence_hash(payload: dict[str, Any]) -> str:
    blob = {
        "subject_kind": payload.get("subject_kind"),
        "subject_id": payload.get("subject_id"),
        "verdict": payload.get("verdict"),
        "note": payload.get("note") or "",
        "uri": payload.get("uri") or "",
        "watcher_id": payload.get("watcher_id"),
        "observed_at": payload.get("observed_at"),
    }
    raw = json.dumps(blob, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class Watchtower:
    def __init__(
        self,
        store: JsonStore,
        settings: dict[str, Any] | None = None,
        *,
        fee_fn: FeeFn | None = None,
    ) -> None:
        self.store = store
        self.fee_fn = fee_fn
        self.configure(settings or {})
        data = self.store.get()
        if "watchers" not in data:
            self.store.update(
                {"watchers": {}, "attestations": [], "cases": {}, "by_subject": {}}
            )

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.attest_fee_mn2 = float(settings.get("attest_fee_mn2") or 0.001)
        self.require_secret = bool(settings.get("require_secret", True))
        self.min_attestations_for_recommend = max(
            1, int(settings.get("min_attestations_for_recommend") or 1)
        )
        self.max_attestations_kept = max(100, int(settings.get("max_attestations_kept") or 2000))

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        return {
            "enabled": self.enabled,
            "watchers": len(data.get("watchers") or {}),
            "attestations": len(data.get("attestations") or []),
            "cases": len(data.get("cases") or {}),
            "attest_fee_mn2": self.attest_fee_mn2,
            "min_attestations_for_recommend": self.min_attestations_for_recommend,
            "note": "Third-party delivery attestations for place/escrow disputes.",
        }

    def list_watchers(self) -> dict[str, Any]:
        rows = []
        for r in (self.store.get().get("watchers") or {}).values():
            rows.append(
                {
                    "watcher_id": r.get("watcher_id"),
                    "name": r.get("name"),
                    "peer_id": r.get("peer_id"),
                    "pay_address": r.get("pay_address"),
                    "attestations": r.get("attestations") or 0,
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                }
            )
        rows.sort(key=lambda x: float(x.get("updated_at") or 0), reverse=True)
        st = self.status()
        return {
            "ok": True,
            "watchers": rows[:200],
            "enabled": st.get("enabled"),
            "attestations": st.get("attestations"),
            "cases": st.get("cases"),
        }

    def list_attestations(
        self,
        *,
        subject_id: str = "",
        watcher_id: str = "",
        limit: int = 100,
    ) -> dict[str, Any]:
        rows = list(self.store.get().get("attestations") or [])
        if subject_id:
            sid = subject_id.strip()
            rows = [r for r in rows if r.get("subject_id") == sid]
        if watcher_id:
            wid = watcher_id.strip()
            rows = [r for r in rows if r.get("watcher_id") == wid]
        return {"ok": True, "attestations": rows[: max(1, min(500, int(limit)))]}

    def list_cases(self, *, status: str = "") -> dict[str, Any]:
        rows = list((self.store.get().get("cases") or {}).values())
        if status:
            st = status.strip().lower()
            rows = [r for r in rows if r.get("status") == st]
        rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
        st = self.status()
        return {
            "ok": True,
            "cases": rows[:200],
            "enabled": st.get("enabled"),
            "watchers": st.get("watchers"),
            "attestations": st.get("attestations"),
        }

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        return (self.store.get().get("cases") or {}).get((case_id or "").strip())

    def register_watcher(
        self,
        *,
        name: str,
        watcher_id: str = "",
        secret: str = "",
        peer_id: str = "",
        pay_address: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("watchtower_disabled")
        label = (name or "").strip()
        if not label:
            raise ValueError("name_required")
        wid = (watcher_id or "").strip() or f"wch_{uuid.uuid4().hex[:10]}"
        raw_secret = (secret or "").strip() or secrets.token_urlsafe(18)
        if len(raw_secret) < 8:
            raise ValueError("secret_too_short")
        now = time.time()
        row = {
            "watcher_id": wid,
            "name": label,
            "secret_hash": _hash_secret(raw_secret),
            "peer_id": (peer_id or "").strip() or None,
            "pay_address": (pay_address or "").strip() or None,
            "note": (note or "").strip() or None,
            "attestations": 0,
            "created_at": now,
            "updated_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            watchers = dict(data.get("watchers") or {})
            existing = watchers.get(wid)
            if existing:
                row["created_at"] = existing.get("created_at") or now
                row["attestations"] = existing.get("attestations") or 0
            watchers[wid] = row
            data["watchers"] = watchers

        self.store.mutate(_mut)
        return {
            "ok": True,
            "watcher": {
                "watcher_id": wid,
                "name": label,
                "peer_id": row["peer_id"],
                "pay_address": row["pay_address"],
            },
            "secret": raw_secret,
            "warning": "store_secret_now_not_shown_again",
        }

    def _auth(self, watcher_id: str, secret: str) -> dict[str, Any]:
        wid = (watcher_id or "").strip()
        if not wid:
            raise ValueError("watcher_id_required")
        row = (self.store.get().get("watchers") or {}).get(wid)
        if row is None:
            raise KeyError(wid)
        if self.require_secret:
            provided = (secret or "").strip()
            if not provided:
                raise ValueError("secret_required")
            expected = str(row.get("secret_hash") or "")
            if not hmac.compare_digest(_hash_secret(provided), expected):
                raise ValueError("invalid_watcher_secret")
        return row

    def attest(
        self,
        *,
        watcher_id: str,
        secret: str = "",
        subject_id: str,
        subject_kind: str = "place_job",
        verdict: str,
        note: str = "",
        uri: str = "",
        observed_at: float | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("watchtower_disabled")
        watcher = self._auth(watcher_id, secret)
        sid = (subject_id or "").strip()
        if not sid:
            raise ValueError("subject_id_required")
        kind = (subject_kind or "place_job").strip().lower() or "place_job"
        if kind not in ALLOWED_SUBJECTS:
            raise ValueError(f"subject_kind_not_allowed:{kind}")
        verd = (verdict or "").strip().lower()
        if verd not in ALLOWED_VERDICTS:
            raise ValueError(f"verdict_not_allowed:{verd}")

        fee = {"fee_mn2": 0.0, "waived": True, "kind": "watchtower_attest"}
        if self.attest_fee_mn2 > 0 and self.fee_fn is not None:
            fee = self.fee_fn(self.attest_fee_mn2, "watchtower_attest")
        elif self.attest_fee_mn2 > 0:
            fee = {
                "fee_mn2": self.attest_fee_mn2,
                "net_mn2": 0.0,
                "waived": False,
                "kind": "watchtower_attest",
            }

        now = time.time()
        obs = float(observed_at) if observed_at is not None else now
        att_id = f"att_{uuid.uuid4().hex[:12]}"
        card = {
            "subject_kind": kind,
            "subject_id": sid,
            "verdict": verd,
            "note": (note or "").strip(),
            "uri": (uri or "").strip(),
            "watcher_id": watcher.get("watcher_id"),
            "observed_at": obs,
        }
        ehash = evidence_hash(card)
        row = {
            "attestation_id": att_id,
            **card,
            "evidence_hash": ehash,
            "watcher_name": watcher.get("name"),
            "fee": fee,
            "txid": f"ledger:watchtower:{att_id}",
            "attested_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            watchers = dict(data.get("watchers") or {})
            cur = dict(watchers.get(str(watcher.get("watcher_id"))) or watcher)
            cur["attestations"] = int(cur.get("attestations") or 0) + 1
            cur["updated_at"] = now
            watchers[str(watcher.get("watcher_id"))] = cur
            data["watchers"] = watchers
            atts = list(data.get("attestations") or [])
            atts.insert(0, row)
            data["attestations"] = atts[: self.max_attestations_kept]
            by_subject = dict(data.get("by_subject") or {})
            key = f"{kind}:{sid}"
            ids = list(by_subject.get(key) or [])
            ids.insert(0, att_id)
            by_subject[key] = ids[:100]
            data["by_subject"] = by_subject
            # Auto-attach to open case for this subject if any
            cases = dict(data.get("cases") or {})
            for case in cases.values():
                if (
                    case.get("status") == "open"
                    and case.get("subject_id") == sid
                    and case.get("subject_kind") == kind
                ):
                    aids = list(case.get("attestation_ids") or [])
                    if att_id not in aids:
                        aids.insert(0, att_id)
                    case["attestation_ids"] = aids[:50]
                    case["updated_at"] = now
            data["cases"] = cases

        self.store.mutate(_mut)
        return {"ok": True, "attestation": row, "recommendation": self.recommend(subject_id=sid, subject_kind=kind)}

    def open_case(
        self,
        *,
        subject_id: str,
        subject_kind: str = "place_job",
        opener_id: str = "",
        reason: str = "",
        case_id: str = "",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("watchtower_disabled")
        sid = (subject_id or "").strip()
        if not sid:
            raise ValueError("subject_id_required")
        kind = (subject_kind or "place_job").strip().lower() or "place_job"
        if kind not in ALLOWED_SUBJECTS:
            raise ValueError(f"subject_kind_not_allowed:{kind}")
        # Reuse open case for same subject
        for existing in (self.store.get().get("cases") or {}).values():
            if (
                existing.get("status") == "open"
                and existing.get("subject_id") == sid
                and existing.get("subject_kind") == kind
            ):
                return {"ok": True, "case": existing, "reused": True}

        now = time.time()
        cid = (case_id or "").strip() or f"wtc_{uuid.uuid4().hex[:12]}"
        key = f"{kind}:{sid}"
        existing_ids = list((self.store.get().get("by_subject") or {}).get(key) or [])
        row = {
            "case_id": cid,
            "subject_kind": kind,
            "subject_id": sid,
            "opener_id": (opener_id or "").strip() or None,
            "reason": (reason or "").strip() or None,
            "status": "open",
            "attestation_ids": existing_ids[:50],
            "recommendation": None,
            "resolved_outcome": None,
            "created_at": now,
            "updated_at": now,
        }
        rec = self.recommend(subject_id=sid, subject_kind=kind)
        row["recommendation"] = rec.get("recommendation")

        def _mut(data: dict[str, Any]) -> None:
            cases = dict(data.get("cases") or {})
            cases[cid] = row
            data["cases"] = cases

        self.store.mutate(_mut)
        return {"ok": True, "case": row, "reused": False, "recommendation": rec}

    def recommend(self, *, subject_id: str, subject_kind: str = "place_job") -> dict[str, Any]:
        sid = (subject_id or "").strip()
        kind = (subject_kind or "place_job").strip().lower() or "place_job"
        rows = [
            r
            for r in (self.store.get().get("attestations") or [])
            if r.get("subject_id") == sid and r.get("subject_kind") == kind
        ]
        counts: dict[str, int] = {}
        for r in rows:
            v = str(r.get("verdict") or "")
            counts[v] = counts.get(v, 0) + 1
        total = len(rows)
        if total < self.min_attestations_for_recommend:
            return {
                "ok": True,
                "ready": False,
                "recommendation": None,
                "dispute_outcome": None,
                "counts": counts,
                "attestations": total,
                "needed": self.min_attestations_for_recommend,
            }
        # Majority → map to place resolve outcome
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        verdict = top[0][0] if top else None
        outcome = None
        if verdict == "delivered":
            outcome = "release"
        elif verdict == "not_delivered":
            outcome = "refund"
        elif verdict == "partial":
            outcome = None  # operator must decide
        return {
            "ok": True,
            "ready": True,
            "recommendation": verdict,
            "dispute_outcome": outcome,
            "counts": counts,
            "attestations": total,
            "needed": self.min_attestations_for_recommend,
        }

    def resolve_case(
        self,
        case_id: str,
        *,
        outcome: str = "",
        follow_recommendation: bool = True,
    ) -> dict[str, Any]:
        case = self.get_case(case_id)
        if case is None:
            raise KeyError(case_id)
        if case.get("status") != "open":
            raise ValueError("case_not_open")
        rec = self.recommend(
            subject_id=str(case.get("subject_id") or ""),
            subject_kind=str(case.get("subject_kind") or "place_job"),
        )
        decided = (outcome or "").strip().lower()
        if not decided and follow_recommendation:
            decided = str(rec.get("dispute_outcome") or "")
        if decided not in ("release", "refund", "dismiss"):
            raise ValueError("outcome_must_be_release_refund_or_dismiss")
        now = time.time()

        def _mut(data: dict[str, Any]) -> None:
            cases = dict(data.get("cases") or {})
            cur = cases.get(case_id)
            if cur is None:
                raise KeyError(case_id)
            cur["status"] = "resolved"
            cur["resolved_outcome"] = decided
            cur["recommendation"] = rec.get("recommendation")
            cur["updated_at"] = now
            cases[case_id] = cur
            data["cases"] = cases

        self.store.mutate(_mut)
        return {
            "ok": True,
            "case": self.get_case(case_id),
            "recommendation": rec,
            "forward": {
                "subject_kind": case.get("subject_kind"),
                "subject_id": case.get("subject_id"),
                "dispute_outcome": decided if decided in ("release", "refund") else None,
            },
        }
