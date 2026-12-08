"""Agent passport — NFT-lite identity card (address + terms_hash).

A passport binds an agent_id to an MN2 address and a canonical terms_hash so
place / mesh / reputation / referral can share one portable identity proof
without OP_RETURN NFTs.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.contracts.onchain import anchor_dust, proof_kind_for_txid
from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError
from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]


def passport_terms_hash(card: dict[str, Any]) -> str:
    payload = {
        "agent_id": card.get("agent_id"),
        "display_name": card.get("display_name"),
        "mn2_address": card.get("mn2_address"),
        "limbs": card.get("limbs") or [],
        "skills": card.get("skills") or {},
        "bio": card.get("bio") or "",
        "issuer": card.get("issuer") or "mn2_limb_daemon",
        "version": card.get("version") or 1,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class AgentPassportRegistry:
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
        if "passports" not in data:
            self.store.update(
                {
                    "passports": {},
                    "by_agent": {},
                    "by_address": {},
                    "links": [],
                }
            )

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.issue_fee_mn2 = float(settings.get("issue_fee_mn2") or 0.0)
        self.anchor_on_issue = bool(settings.get("anchor_on_issue", False))
        self.anchor_amount_mn2 = float(settings.get("anchor_amount_mn2") or 0.0001)
        self.anchor_address = str(settings.get("anchor_address") or "").strip()
        self.issuer = str(settings.get("issuer") or "mn2_limb_daemon").strip() or "mn2_limb_daemon"
        self._wallet_passphrase = str(settings.get("wallet_passphrase") or "")
        self._wallet_unlock_seconds = int(settings.get("wallet_unlock_seconds") or 60)

    def bind_rpc(self, rpc: Mn2RpcClient | None) -> None:
        self.rpc = rpc

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        rows = list((data.get("passports") or {}).values())
        active = sum(1 for r in rows if r.get("status") == "active")
        return {
            "enabled": self.enabled,
            "active": active,
            "total": len(rows),
            "links": len(data.get("links") or []),
            "anchor_on_issue": self.anchor_on_issue,
            "note": "NFT-lite passport: mn2_address + terms_hash shared across limbs.",
        }

    def list_passports(self, *, status: str | None = "active") -> dict[str, Any]:
        rows = list((self.store.get().get("passports") or {}).values())
        if status:
            st = status.strip().lower()
            rows = [r for r in rows if r.get("status") == st]
        rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
        return {"ok": True, "passports": rows[:200], **self.status()}

    def get(self, passport_id: str) -> dict[str, Any] | None:
        return (self.store.get().get("passports") or {}).get((passport_id or "").strip())

    def lookup(
        self,
        *,
        passport_id: str = "",
        agent_id: str = "",
        mn2_address: str = "",
    ) -> dict[str, Any]:
        data = self.store.get()
        pid = (passport_id or "").strip()
        if pid:
            row = (data.get("passports") or {}).get(pid)
            return {"ok": True, "passport": row, "found": row is not None}
        aid = (agent_id or "").strip()
        if aid:
            mapped = (data.get("by_agent") or {}).get(aid)
            row = (data.get("passports") or {}).get(mapped) if mapped else None
            return {"ok": True, "passport": row, "found": row is not None}
        addr = (mn2_address or "").strip()
        if addr:
            mapped = (data.get("by_address") or {}).get(addr)
            row = (data.get("passports") or {}).get(mapped) if mapped else None
            return {"ok": True, "passport": row, "found": row is not None}
        raise ValueError("passport_id_or_agent_id_or_address_required")

    def issue(
        self,
        *,
        agent_id: str,
        mn2_address: str = "",
        display_name: str = "",
        limbs: list[str] | None = None,
        skills: dict[str, Any] | None = None,
        bio: str = "",
        allocate_address: bool = False,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("passport_disabled")
        aid = (agent_id or "").strip()
        if not aid:
            raise ValueError("agent_id_required")

        addr = (mn2_address or "").strip()
        if allocate_address and not addr:
            if self.rpc is None:
                raise ValueError("rpc_unavailable")
            addr = self.rpc.getnewaddress()
        if not addr:
            # Deterministic dry/local placeholder when no RPC address provided.
            addr = f"passport_{hashlib.sha256(aid.encode()).hexdigest()[:20]}"

        existing = (self.store.get().get("by_agent") or {}).get(aid)
        if existing:
            cur = self.get(str(existing))
            if cur and cur.get("status") == "active":
                raise ValueError(f"passport_already_active:{existing}")

        fee = {"fee_mn2": 0.0, "waived": True}
        if self.issue_fee_mn2 > 0 and self.fee_fn is not None:
            fee = self.fee_fn(self.issue_fee_mn2, "passport_issue")
        elif self.issue_fee_mn2 > 0:
            fee = {"fee_mn2": self.issue_fee_mn2, "net_mn2": 0.0, "waived": False}

        now = time.time()
        passport_id = f"ppt_{uuid.uuid4().hex[:12]}"
        card = {
            "agent_id": aid,
            "display_name": (display_name or "").strip() or aid,
            "mn2_address": addr,
            "limbs": [str(x).strip() for x in (limbs or ["place", "mesh", "reputation"]) if str(x).strip()],
            "skills": dict(skills or {}),
            "bio": (bio or "").strip(),
            "issuer": self.issuer,
            "version": 1,
        }
        terms_hash = passport_terms_hash(card)
        row = {
            "passport_id": passport_id,
            **card,
            "terms_hash": terms_hash,
            "status": "active",
            "fee": fee,
            "anchor_txid": None,
            "anchor_proof_kind": None,
            "issued_at": now,
            "updated_at": now,
            "revoked_at": None,
        }

        # Optional dust anchor for on-chain footprint.
        if self.anchor_on_issue:
            target = self.anchor_address or addr
            if self.rpc is not None and target:
                try:
                    sent = anchor_dust(
                        self.rpc,
                        address=target,
                        contract_id=passport_id,
                        amount_mn2=self.anchor_amount_mn2,
                        wallet_passphrase=self._wallet_passphrase,
                        unlock_seconds=self._wallet_unlock_seconds,
                    )
                    row["anchor_txid"] = sent.get("txid")
                    row["anchor_proof_kind"] = proof_kind_for_txid(str(sent.get("txid") or ""))
                except (RpcError, Exception) as exc:  # noqa: BLE001
                    row["anchor_error"] = str(exc)[:200]
            else:
                row["anchor_txid"] = f"ledger:passport:{passport_id}"
                row["anchor_proof_kind"] = "ledger"

        def _mut(data: dict[str, Any]) -> None:
            passports = dict(data.get("passports") or {})
            by_agent = dict(data.get("by_agent") or {})
            by_address = dict(data.get("by_address") or {})
            # Revoke previous active mapping if any (should already error above).
            passports[passport_id] = row
            by_agent[aid] = passport_id
            by_address[addr] = passport_id
            data["passports"] = passports
            data["by_agent"] = by_agent
            data["by_address"] = by_address

        self.store.mutate(_mut)
        return {"ok": True, "passport": row, "verified": True}

    def verify(self, passport_id: str) -> dict[str, Any]:
        row = self.get(passport_id)
        if row is None:
            raise KeyError(passport_id)
        card = {
            "agent_id": row.get("agent_id"),
            "display_name": row.get("display_name"),
            "mn2_address": row.get("mn2_address"),
            "limbs": row.get("limbs") or [],
            "skills": row.get("skills") or {},
            "bio": row.get("bio") or "",
            "issuer": row.get("issuer") or self.issuer,
            "version": row.get("version") or 1,
        }
        expected = passport_terms_hash(card)
        ok = expected == str(row.get("terms_hash") or "")
        return {
            "ok": True,
            "passport_id": passport_id,
            "verified": ok,
            "status": row.get("status"),
            "terms_hash": row.get("terms_hash"),
            "expected_terms_hash": expected,
            "mn2_address": row.get("mn2_address"),
            "agent_id": row.get("agent_id"),
            "anchor_txid": row.get("anchor_txid"),
        }

    def renew(
        self,
        passport_id: str,
        *,
        display_name: str | None = None,
        limbs: list[str] | None = None,
        skills: dict[str, Any] | None = None,
        bio: str | None = None,
    ) -> dict[str, Any]:
        row = self.get(passport_id)
        if row is None:
            raise KeyError(passport_id)
        if row.get("status") != "active":
            raise ValueError("passport_not_active")

        updated: dict[str, Any] = {}

        def _mut(data: dict[str, Any]) -> None:
            passports = dict(data.get("passports") or {})
            cur = passports.get(passport_id)
            if cur is None:
                raise KeyError(passport_id)
            if display_name is not None:
                cur["display_name"] = display_name.strip() or cur.get("display_name")
            if limbs is not None:
                cur["limbs"] = [str(x).strip() for x in limbs if str(x).strip()]
            if skills is not None:
                cur["skills"] = dict(skills)
            if bio is not None:
                cur["bio"] = bio.strip()
            card = {
                "agent_id": cur.get("agent_id"),
                "display_name": cur.get("display_name"),
                "mn2_address": cur.get("mn2_address"),
                "limbs": cur.get("limbs") or [],
                "skills": cur.get("skills") or {},
                "bio": cur.get("bio") or "",
                "issuer": cur.get("issuer") or self.issuer,
                "version": int(cur.get("version") or 1) + 1,
            }
            cur["version"] = card["version"]
            cur["terms_hash"] = passport_terms_hash(card)
            cur["updated_at"] = time.time()
            passports[passport_id] = cur
            data["passports"] = passports
            updated.clear()
            updated.update(cur)

        self.store.mutate(_mut)
        return {"ok": True, "passport": dict(updated), "verified": True}

    def revoke(self, passport_id: str, *, reason: str = "") -> dict[str, Any]:
        row = self.get(passport_id)
        if row is None:
            raise KeyError(passport_id)
        now = time.time()

        updated: dict[str, Any] = {}

        def _mut(data: dict[str, Any]) -> None:
            passports = dict(data.get("passports") or {})
            by_agent = dict(data.get("by_agent") or {})
            by_address = dict(data.get("by_address") or {})
            cur = passports.get(passport_id)
            if cur is None:
                raise KeyError(passport_id)
            cur["status"] = "revoked"
            cur["revoke_reason"] = (reason or "").strip() or None
            cur["revoked_at"] = now
            cur["updated_at"] = now
            passports[passport_id] = cur
            if by_agent.get(cur.get("agent_id")) == passport_id:
                by_agent.pop(cur.get("agent_id"), None)
            if by_address.get(cur.get("mn2_address")) == passport_id:
                by_address.pop(cur.get("mn2_address"), None)
            data["passports"] = passports
            data["by_agent"] = by_agent
            data["by_address"] = by_address
            updated.clear()
            updated.update(cur)

        self.store.mutate(_mut)
        return {"ok": True, "passport": dict(updated)}

    def link_event(
        self,
        *,
        passport_id: str = "",
        agent_id: str = "",
        limb: str,
        event_kind: str,
        ref_id: str = "",
        txid: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        """Stamp a limb event onto a passport for cross-limb identity trail."""
        looked = self.lookup(passport_id=passport_id, agent_id=agent_id)
        row = looked.get("passport")
        if row is None or row.get("status") != "active":
            raise ValueError("active_passport_required")
        link = {
            "link_id": f"plk_{uuid.uuid4().hex[:10]}",
            "passport_id": row.get("passport_id"),
            "agent_id": row.get("agent_id"),
            "terms_hash": row.get("terms_hash"),
            "mn2_address": row.get("mn2_address"),
            "limb": (limb or "").strip() or "unknown",
            "event_kind": (event_kind or "").strip() or "event",
            "ref_id": (ref_id or "").strip() or None,
            "txid": (txid or "").strip() or None,
            "note": (note or "").strip() or None,
            "linked_at": time.time(),
        }

        def _mut(data: dict[str, Any]) -> None:
            links = list(data.get("links") or [])
            links.insert(0, link)
            data["links"] = links[:500]

        self.store.mutate(_mut)
        return {"ok": True, "link": link, "passport_id": row.get("passport_id")}

    def list_links(self, *, passport_id: str = "", agent_id: str = "") -> dict[str, Any]:
        rows = list(self.store.get().get("links") or [])
        if passport_id:
            pid = passport_id.strip()
            rows = [r for r in rows if r.get("passport_id") == pid]
        if agent_id:
            aid = agent_id.strip()
            rows = [r for r in rows if r.get("agent_id") == aid]
        return {"ok": True, "links": rows[:200]}
