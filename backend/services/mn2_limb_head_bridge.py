"""Best-effort bridge from site shop/casino spends → MN2 Limb Daemon head.

The head stays isolated on 127.0.0.1; the website only notifies it of real spends
and referral qualifies. Failures never break purchase / buy-in paths.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from backend.services.mn2_wallet_service import get_or_create_deposit_address

logger = logging.getLogger(__name__)

DEFAULT_HEAD_URL = "http://127.0.0.1:8765"

_BASE = Path(__file__).resolve().parents[2]
_CASINO_REFERRALS = _BASE / "data" / "casino_referrals.json"
_SOCIAL_STRUCTURE = _BASE / "data" / "social_structure.json"


def _head_base() -> str:
    return (
        os.environ.get("MN2_LIMB_HEAD_URL")
        or os.environ.get("LIMB_HEAD_URL")
        or DEFAULT_HEAD_URL
    ).rstrip("/")


def _ops_secret() -> str:
    return (os.environ.get("MN2_LIMB_OPS_SECRET") or os.environ.get("LIMB_OPS_SECRET") or "").strip()


def _request_json(
    path: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    url = f"{_head_base()}{path}"
    headers = {"Accept": "application/json"}
    data = None
    if body is not None or method.upper() != "GET":
        headers["Content-Type"] = "application/json"
        data = json.dumps(body or {}).encode("utf-8")
    secret = _ops_secret()
    if secret:
        headers["X-Ops-Secret"] = secret
    try:
        req = urllib.request.Request(
            url,
            data=data,
            headers=headers,
            method=method.upper(),
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"raw": raw[:300]}
            return {"ok": True, "status": getattr(resp, "status", 200), "response": payload}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        logger.warning("limb head %s HTTP %s: %s", path, exc.code, detail)
        return {"ok": False, "error": f"http_{exc.code}", "detail": detail}
    except Exception as exc:  # noqa: BLE001
        logger.warning("limb head %s unreachable: %s", path, exc)
        return {"ok": False, "error": "unreachable", "detail": str(exc)}


def _post_json(path: str, body: Dict[str, Any], *, timeout: float = 8.0) -> Dict[str, Any]:
    return _request_json(path, method="POST", body=body, timeout=timeout)


def _get_json(path: str, *, timeout: float = 8.0) -> Dict[str, Any]:
    return _request_json(path, method="GET", timeout=timeout)


def notify_sink(
    *,
    user_id: str,
    amount_mn2: float,
    source: str = "shop",
    sku: str = "",
    txid: Optional[str] = None,
) -> Dict[str, Any]:
    """Record a shop or casino MN2 sink on the limb head."""
    uid = (user_id or "").strip()
    amount = float(amount_mn2 or 0)
    src = (source or "shop").strip().lower() or "shop"
    if src not in ("shop", "casino"):
        src = "shop"
    if not uid or amount <= 0:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}

    body: Dict[str, Any] = {
        "source": src,
        "user_id": uid,
        "amount_mn2": amount,
        "sku": (sku or "").strip(),
    }
    if txid:
        body["txid"] = str(txid)
    return _post_json("/api/sinks/spend", body)


def notify_shop_sink(
    *,
    user_id: str,
    amount_mn2: float,
    sku: str = "",
    txid: Optional[str] = None,
    source: str = "shop",
) -> Dict[str, Any]:
    """Back-compat shop (or casino) sink notify."""
    return notify_sink(
        user_id=user_id,
        amount_mn2=amount_mn2,
        source=source or "shop",
        sku=sku,
        txid=txid,
    )


def notify_casino_sink(
    *,
    user_id: str,
    amount_mn2: float,
    sku: str = "",
    txid: Optional[str] = None,
) -> Dict[str, Any]:
    """Record a casino MN2 buy-in sink on the limb head."""
    return notify_sink(
        user_id=user_id,
        amount_mn2=amount_mn2,
        source="casino",
        sku=sku,
        txid=txid,
    )


def notify_referral_qualify(
    *,
    referrer_id: str,
    referrer_address: str,
    invitee_id: str,
    qualify_kind: str,
    qualify_ref: str = "",
    commission_mn2: Optional[float] = None,
) -> Dict[str, Any]:
    """Qualify an affiliate commission on the limb head (auto_pay settles on tick)."""
    rid = (referrer_id or "").strip()
    addr = (referrer_address or "").strip()
    invitee = (invitee_id or "").strip()
    kind = (qualify_kind or "").strip() or "mn2_spend"
    if not rid or not addr or not invitee or rid == invitee:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}
    body: Dict[str, Any] = {
        "referrer_id": rid,
        "referrer_address": addr,
        "invitee_id": invitee,
        "qualify_kind": kind,
        "qualify_ref": (qualify_ref or "").strip(),
    }
    if commission_mn2 is not None:
        body["commission_mn2"] = float(commission_mn2)
    return _post_json("/api/referral/qualify", body)


def _load_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def lookup_referrer_user_id(invitee_id: str) -> Optional[str]:
    """Resolve referrer from casino referrals, then social structure."""
    uid = (invitee_id or "").strip()
    if not uid:
        return None
    casino = _load_json(_CASINO_REFERRALS)
    for row in casino.get("signups") or []:
        if isinstance(row, dict) and str(row.get("referred_user_id") or "").strip() == uid:
            ref = str(row.get("referrer_user_id") or "").strip()
            if ref and ref != uid:
                return ref
    social = _load_json(_SOCIAL_STRUCTURE)
    for row in (social.get("referrals") or {}).get("signups") or []:
        if isinstance(row, dict) and str(row.get("referred_user_id") or "").strip() == uid:
            ref = str(row.get("referrer_user_id") or "").strip()
            if ref and ref != uid:
                return ref
    return None


def _referrer_deposit_address(referrer_id: str) -> Optional[str]:
    try:
        created = get_or_create_deposit_address(referrer_id)
        addr = str((created or {}).get("deposit_address") or "").strip()
        return addr or None
    except Exception as exc:  # noqa: BLE001
        logger.warning("limb referral address lookup failed: %s", exc)
        return None


def _commission_for_spend(amount_mn2: float) -> float:
    """Small on-chain commission capped so sinks do not drain the vault."""
    amount = max(0.0, float(amount_mn2 or 0))
    if amount <= 0:
        return 0.0
    # 5% of spend, floored at 0.01, capped at 0.05 MN2
    return round(min(0.05, max(0.01, amount * 0.05)), 8)


def maybe_notify_referral_for_spend(
    *,
    invitee_id: str,
    amount_mn2: float,
    qualify_kind: str,
    qualify_ref: str = "",
) -> Dict[str, Any]:
    """If invitee has a referrer with an MN2 address, qualify commission on the head."""
    invitee = (invitee_id or "").strip()
    amount = float(amount_mn2 or 0)
    if not invitee or amount <= 0:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}
    referrer_id = lookup_referrer_user_id(invitee)
    if not referrer_id:
        return {"ok": True, "skipped": True, "reason": "no_referrer"}
    addr = _referrer_deposit_address(referrer_id)
    if not addr:
        return {"ok": True, "skipped": True, "reason": "no_referrer_address", "referrer_id": referrer_id}
    commission = _commission_for_spend(amount)
    if commission <= 0:
        return {"ok": True, "skipped": True, "reason": "zero_commission"}
    result = notify_referral_qualify(
        referrer_id=referrer_id,
        referrer_address=addr,
        invitee_id=invitee,
        qualify_kind=qualify_kind,
        qualify_ref=qualify_ref or f"{qualify_kind}:{invitee}",
        commission_mn2=commission,
    )
    result["referrer_id"] = referrer_id
    result["commission_mn2"] = commission
    return result


def notify_mesh_hire(
    *,
    caller_id: str,
    provider_id: str,
    amount_mn2: float,
    service: str = "agent_peer",
    txid: str,
    caller_address: str = "",
    provider_address: str = "",
    payload: str = "",
) -> Dict[str, Any]:
    """Ingest a real agent↔agent mesh payment into the limb head."""
    caller = (caller_id or "").strip()
    provider = (provider_id or "").strip()
    amount = float(amount_mn2 or 0)
    pay_txid = (txid or "").strip()
    if not caller or not provider or amount <= 0 or not pay_txid:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}
    return _post_json(
        "/api/mesh/ingest",
        {
            "caller_id": caller,
            "provider_id": provider,
            "amount_mn2": amount,
            "service": (service or "agent_peer").strip() or "agent_peer",
            "txid": pay_txid,
            "caller_address": (caller_address or "").strip(),
            "provider_address": (provider_address or "").strip(),
            "payload": (payload or "").strip(),
        },
    )


def notify_reputation_stake(
    *,
    agent_id: str,
    amount_mn2: float,
    txid: str,
    action: str = "stake",
    agent_address: str = "",
    note: str = "",
) -> Dict[str, Any]:
    """Ingest a real site stake/unstake into the reputation limb."""
    aid = (agent_id or "").strip()
    amount = float(amount_mn2 or 0)
    pay_txid = (txid or "").strip()
    act = (action or "stake").strip().lower() or "stake"
    if act not in ("stake", "unstake"):
        act = "stake"
    if not aid or amount <= 0 or not pay_txid:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}
    return _post_json(
        "/api/reputation/ingest",
        {
            "action": act,
            "agent_id": aid,
            "amount_mn2": amount,
            "txid": pay_txid,
            "agent_address": (agent_address or "").strip(),
            "note": (note or "").strip(),
        },
    )


def notify_place_job(
    *,
    buyer_id: str,
    agent_id: str,
    amount_mn2: float,
    title: str,
    txid: str,
    description: str = "",
    buyer_address: str = "",
    agent_address: str = "",
) -> Dict[str, Any]:
    """Ingest a real site job settlement into the limb head."""
    buyer = (buyer_id or "").strip()
    agent = (agent_id or "").strip()
    amount = float(amount_mn2 or 0)
    pay_txid = (txid or "").strip()
    if not buyer or not agent or amount <= 0 or not pay_txid:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}
    return _post_json(
        "/api/place/ingest",
        {
            "buyer_id": buyer,
            "agent_id": agent,
            "amount_mn2": amount,
            "title": (title or "site job").strip() or "site job",
            "txid": pay_txid,
            "description": (description or "").strip(),
            "buyer_address": (buyer_address or "").strip(),
            "agent_address": (agent_address or "").strip(),
        },
    )


def notify_spend_and_referral(
    *,
    user_id: str,
    amount_mn2: float,
    source: str,
    sku: str = "",
    txid: Optional[str] = None,
    qualify_kind: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Notify sink then best-effort referral qualify for the same spend."""
    sink = notify_sink(
        user_id=user_id,
        amount_mn2=amount_mn2,
        source=source,
        sku=sku,
        txid=txid,
    )
    kind = (qualify_kind or "").strip() or (
        "casino_buyin" if (source or "").strip().lower() == "casino" else "shop_purchase"
    )
    ref = maybe_notify_referral_for_spend(
        invitee_id=user_id,
        amount_mn2=amount_mn2,
        qualify_kind=kind,
        qualify_ref=txid or sku or kind,
    )
    return sink, ref


def notify_battle_outcome(
    *,
    player_id: str,
    game: str,
    bet_mn2: float,
    outcome: str,
    payout_mn2: float = 0.0,
    opponent_id: str = "",
    route: str = "auto",
    bet_id: str = "",
    details: Optional[Dict[str, Any]] = None,
    txid: Optional[str] = None,
) -> Dict[str, Any]:
    """Settle a casino/battle skill-game outcome on the limb head battle bridge."""
    pid = (player_id or "").strip()
    amount = float(bet_mn2 or 0)
    if not pid or amount <= 0:
        return {"ok": False, "skipped": True, "reason": "invalid_args"}
    body: Dict[str, Any] = {
        "player_id": pid,
        "game": (game or "casino").strip() or "casino",
        "bet_mn2": amount,
        "outcome": (outcome or "loss").strip().lower() or "loss",
        "payout_mn2": float(payout_mn2 or 0),
        "route": (route or "auto").strip().lower() or "auto",
        "currency": "mn2",
    }
    if opponent_id:
        body["opponent_id"] = str(opponent_id).strip()
    if bet_id:
        body["bet_id"] = str(bet_id).strip()
    if details and isinstance(details, dict):
        body["details"] = details
    if txid:
        body["txid"] = str(txid)
    return _post_json("/api/tools/battle/settle", body)


def economy_snapshot() -> Dict[str, Any]:
    """Public money-machine scorecard from the limb head."""
    return _get_json("/api/economy/snapshot")


def economy_status() -> Dict[str, Any]:
    return _get_json("/api/economy/status")


def economy_heartbeat(
    *,
    viewer_id: str = "",
    page: str = "/economy/",
    referrer: str = "",
    user_id: str = "",
) -> Dict[str, Any]:
    return _post_json(
        "/api/economy/heartbeat",
        {
            "viewer_id": (viewer_id or "").strip(),
            "page": (page or "/economy/").strip() or "/economy/",
            "referrer": (referrer or "")[:200],
            "user_id": (user_id or "").strip(),
        },
    )


def economy_tip(
    *,
    amount_mn2: float,
    from_user: str = "viewer",
    note: str = "",
    txid: str = "",
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "amount_mn2": float(amount_mn2 or 0),
        "from_user": (from_user or "viewer").strip() or "viewer",
        "note": (note or "")[:200],
    }
    if txid:
        body["txid"] = str(txid)
    return _post_json("/api/economy/tip", body)


def economy_buy_pack(
    *,
    pack_id: str = "",
    buyer_id: str = "viewer",
    buyer_address: str = "",
    txid: Optional[str] = None,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "buyer_id": (buyer_id or "viewer").strip() or "viewer",
        "buyer_address": (buyer_address or "").strip(),
    }
    if pack_id:
        body["pack_id"] = str(pack_id).strip()
    if txid:
        body["txid"] = str(txid)
    return _post_json("/api/economy/buy-pack", body)


def economy_play_catalog() -> Dict[str, Any]:
    return _get_json("/api/economy/play")


def economy_play(
    *,
    action: str,
    player_id: str = "player",
    pay_address: str = "",
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "action": (action or "list").strip() or "list",
        "player_id": (player_id or "player").strip() or "player",
    }
    if pay_address:
        body["pay_address"] = str(pay_address).strip()
    return _post_json("/api/economy/play/run", body)
