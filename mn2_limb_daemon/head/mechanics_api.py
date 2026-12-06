"""HTTP helpers for vital mechanics (referral, sinks, health, place dispute)."""

from __future__ import annotations

from typing import Any, Callable

from mn2_limb_daemon.contracts import contract_kinds, contract_statuses
from mn2_limb_daemon.limbs.mesh import MeshLimb
from mn2_limb_daemon.limbs.place import PlaceLimb
from mn2_limb_daemon.limbs.referral import ReferralLimb
from mn2_limb_daemon.limbs.reputation import ReputationLimb
from mn2_limb_daemon.limbs.sinks import SinksLimb
from mn2_limb_daemon.mechanics import mechanics_catalog


ErrorFn = Callable[[Exception], tuple[int, dict[str, Any]]]


def _err_map(not_found: str) -> ErrorFn:
    def _inner(exc: Exception) -> tuple[int, dict[str, Any]]:
        if isinstance(exc, KeyError):
            return 404, {"ok": False, "error": not_found}
        if isinstance(exc, ValueError):
            return 400, {"ok": False, "error": str(exc)}
        return 500, {"ok": False, "error": str(exc)}

    return _inner


def handle_get(app: Any, path: str) -> tuple[int, dict[str, Any]] | None:
    if path == "/api/mechanics":
        return 200, mechanics_catalog()
    if path == "/api/health/network":
        dust = float((app.config.get("health") or {}).get("dust_mn2") or 0.0001)
        return 200, app.state.health(dust_mn2=dust)
    if path == "/api/referral/list" or path == "/api/referral/referrals":
        limb = _referral(app)
        if limb is None:
            return 500, {"ok": False, "error": "referral_missing"}
        return 200, {"ok": True, "referrals": limb.list_referrals()}
    if path == "/api/referral/rpc":
        limb = _referral(app)
        if limb is None:
            return 500, {"ok": False, "error": "referral_missing"}
        return 200, limb.rpc_status()
    if path == "/api/sinks/list" or path == "/api/sinks":
        limb = _sinks(app)
        if limb is None:
            return 500, {"ok": False, "error": "sinks_missing"}
        return 200, {"ok": True, "sinks": limb.list_sinks(), "addresses": limb.ensure_sink_addresses()}
    if path == "/api/sinks/rpc":
        limb = _sinks(app)
        if limb is None:
            return 500, {"ok": False, "error": "sinks_missing"}
        return 200, limb.rpc_status()
    if path == "/api/contracts" or path == "/api/contracts/list":
        store = getattr(app, "contracts", None)
        if store is None:
            return 500, {"ok": False, "error": "contracts_missing"}
        return 200, {
            "ok": True,
            "kinds": list(contract_kinds()),
            "statuses": list(contract_statuses()),
            "contracts": store.list_contracts()[:100],
            "idea": (
                "Contracts are durable agreements (job/service/bond/commission/sink_terms) "
                "linked to limb settlements — who owes whom, under what terms."
            ),
            "onchain": (getattr(app, "config", {}) or {}).get("contracts", {}).get("onchain")
            or {
                "enabled": True,
                "mode": "settlement",
                "note": "MN2 has no OP_RETURN; settlement txid + terms_hash is the proof.",
            },
        }
    return None


def handle_post(app: Any, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    if path == "/api/referral/demo":
        limb = _referral(app)
        if limb is None:
            return 500, {"ok": False, "error": "referral_missing"}
        if not limb.enabled:
            limb.enable()
        try:
            return 200, limb.demo_cycle(commission_mn2=float(body.get("commission_mn2") or 0.5))
        except Exception as exc:  # noqa: BLE001
            return _err_map("referral_not_found")(exc)
    if path == "/api/referral/qualify":
        limb = _referral(app)
        if limb is None:
            return 500, {"ok": False, "error": "referral_missing"}
        try:
            result = limb.qualify(
                referrer_id=str(body.get("referrer_id") or ""),
                referrer_address=str(body.get("referrer_address") or ""),
                invitee_id=str(body.get("invitee_id") or ""),
                qualify_kind=str(body.get("qualify_kind") or "paid_job"),
                qualify_ref=str(body.get("qualify_ref") or ""),
                commission_mn2=(
                    float(body["commission_mn2"]) if body.get("commission_mn2") is not None else None
                ),
            )
            referral = result.get("referral") or {}
            ctr = None
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="commission",
                    limb="referral",
                    parties=[
                        {"role": "referrer", "id": str(referral.get("referrer_id") or body.get("referrer_id") or "")},
                        {"role": "invitee", "id": str(referral.get("invitee_id") or body.get("invitee_id") or "")},
                    ],
                    amount_mn2=float(referral.get("commission_mn2") or body.get("commission_mn2") or 0),
                    terms={
                        "qualify_kind": referral.get("qualify_kind") or body.get("qualify_kind"),
                        "qualify_ref": referral.get("qualify_ref") or body.get("qualify_ref"),
                        "referrer_address": referral.get("referrer_address") or body.get("referrer_address"),
                    },
                    linked={"referral_id": str(referral.get("referral_id") or "")},
                    txid=str(referral.get("pay_txid") or "") or None,
                    status="active",
                )
            if ctr:
                result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return _err_map("referral_not_found")(exc)
    if path.startswith("/api/referral/") and path.endswith("/pay"):
        referral_id = path.split("/")[3]
        limb = _referral(app)
        if limb is None:
            return 500, {"ok": False, "error": "referral_missing"}
        try:
            return 200, limb.pay_referral(referral_id)
        except Exception as exc:  # noqa: BLE001
            return _err_map("referral_not_found")(exc)
    if path == "/api/sinks/demo":
        limb = _sinks(app)
        if limb is None:
            return 500, {"ok": False, "error": "sinks_missing"}
        if not limb.enabled:
            limb.enable()
        try:
            return 200, limb.demo_cycle(
                amount_mn2=float(body.get("amount_mn2") or 0.25),
                source=str(body.get("source") or "shop"),
            )
        except Exception as exc:  # noqa: BLE001
            return _err_map("sink_not_found")(exc)
    if path == "/api/sinks/spend":
        limb = _sinks(app)
        if limb is None:
            return 500, {"ok": False, "error": "sinks_missing"}
        try:
            result = limb.spend(
                source=str(body.get("source") or "shop"),
                user_id=str(body.get("user_id") or ""),
                amount_mn2=float(body.get("amount_mn2") or 0),
                sku=str(body.get("sku") or ""),
                txid=body.get("txid"),
            )
            sink = result.get("sink") or {}
            src = str(sink.get("source") or body.get("source") or "shop").strip().lower() or "shop"
            ctr = None
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="sink_terms",
                    limb="sinks",
                    parties=[
                        {"role": "payer", "id": str(sink.get("user_id") or body.get("user_id") or "")},
                        {"role": "treasury", "id": f"{src}:{sink.get('sink_address') or 'treasury'}"},
                    ],
                    amount_mn2=float(sink.get("amount_mn2") or body.get("amount_mn2") or 0),
                    terms={
                        "source": src,
                        "sku": sink.get("sku") or body.get("sku"),
                        "sink_address": sink.get("sink_address"),
                    },
                    linked={"sink_id": str(sink.get("sink_id") or "")},
                    txid=str(result.get("txid") or sink.get("txid") or "") or None,
                    status="settled",
                    sink_address=str(sink.get("sink_address") or "") or None,
                )
            if ctr:
                result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return _err_map("sink_not_found")(exc)
    if path == "/api/mesh/ingest":
        limb = _mesh(app)
        if limb is None:
            return 500, {"ok": False, "error": "mesh_missing"}
        try:
            result = limb.ingest_external_call(
                caller_id=str(body.get("caller_id") or ""),
                provider_id=str(body.get("provider_id") or ""),
                amount_mn2=float(body.get("amount_mn2") or 0),
                service=str(body.get("service") or "agent_peer"),
                txid=str(body.get("txid") or ""),
                caller_address=str(body.get("caller_address") or ""),
                provider_address=str(body.get("provider_address") or ""),
                payload=str(body.get("payload") or ""),
                result_note=str(body.get("result_note") or ""),
            )
            call = result.get("call") or {}
            ctr = None
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="service",
                    limb="mesh",
                    parties=[
                        {"role": "caller", "id": str(call.get("caller_id") or "")},
                        {"role": "provider", "id": str(call.get("provider_id") or "")},
                    ],
                    amount_mn2=float(call.get("amount_mn2") or body.get("amount_mn2") or 0),
                    terms={"service": call.get("service"), "payload": call.get("payload")},
                    linked={"call_id": str(call.get("call_id") or "")},
                    txid=str(result.get("txid") or ""),
                    status="settled",
                )
            if ctr:
                result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return _err_map("call_not_found")(exc)
    if path == "/api/place/ingest":
        limb = _place(app)
        if limb is None:
            return 500, {"ok": False, "error": "place_missing"}
        try:
            result = limb.ingest_external_job(
                buyer_id=str(body.get("buyer_id") or ""),
                agent_id=str(body.get("agent_id") or ""),
                title=str(body.get("title") or "site job"),
                amount_mn2=float(body.get("amount_mn2") or 0),
                txid=str(body.get("txid") or ""),
                description=str(body.get("description") or ""),
                buyer_address=str(body.get("buyer_address") or ""),
                agent_address=str(body.get("agent_address") or ""),
            )
            job = result.get("job") or {}
            ctr = None
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="job",
                    limb="place",
                    parties=[
                        {"role": "buyer", "id": str(job.get("buyer_id") or "")},
                        {"role": "agent", "id": str(job.get("agent_id") or "")},
                    ],
                    amount_mn2=float(job.get("amount_mn2") or body.get("amount_mn2") or 0),
                    terms={"title": job.get("title"), "description": job.get("description")},
                    linked={"job_id": str(job.get("job_id") or "")},
                    txid=str(result.get("txid") or ""),
                    status="settled",
                )
            if ctr:
                result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return _err_map("job_not_found")(exc)
    if path == "/api/reputation/ingest":
        limb = _reputation(app)
        if limb is None:
            return 500, {"ok": False, "error": "reputation_missing"}
        action = str(body.get("action") or "stake").strip().lower() or "stake"
        try:
            if action == "unstake":
                result = limb.ingest_external_unstake(
                    agent_id=str(body.get("agent_id") or ""),
                    amount_mn2=float(body.get("amount_mn2") or 0),
                    txid=str(body.get("txid") or ""),
                    agent_address=str(body.get("agent_address") or ""),
                    note=str(body.get("note") or ""),
                )
            else:
                result = limb.ingest_external_stake(
                    agent_id=str(body.get("agent_id") or ""),
                    amount_mn2=float(body.get("amount_mn2") or 0),
                    txid=str(body.get("txid") or ""),
                    agent_address=str(body.get("agent_address") or ""),
                    note=str(body.get("note") or ""),
                )
            stake = result.get("stake") or {}
            ctr = None
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="bond",
                    limb="reputation",
                    parties=[{"role": "agent", "id": str(stake.get("agent_id") or body.get("agent_id") or "")}],
                    amount_mn2=float(body.get("amount_mn2") or 0),
                    terms={"action": action, "note": body.get("note")},
                    linked={"stake_id": str(stake.get("stake_id") or "")},
                    txid=str(result.get("txid") or ""),
                    status="settled" if action == "unstake" else "active",
                )
            if ctr:
                result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return _err_map("stake_not_found")(exc)
    if path == "/api/contracts":
        store = getattr(app, "contracts", None)
        if store is None:
            return 500, {"ok": False, "error": "contracts_missing"}
        try:
            row = store.open_contract(
                kind=str(body.get("kind") or "job"),
                limb=str(body.get("limb") or "place"),
                parties=list(body.get("parties") or []),
                amount_mn2=float(body.get("amount_mn2") or 0),
                terms=body.get("terms") if isinstance(body.get("terms"), dict) else {},
                linked=body.get("linked") if isinstance(body.get("linked"), dict) else {},
                status=str(body.get("status") or "active"),
                txid=str(body.get("txid") or "") or None,
            )
            return 200, {"ok": True, "contract": row}
        except Exception as exc:  # noqa: BLE001
            return _err_map("contract_invalid")(exc)
    if path.startswith("/api/place/jobs/") and path.endswith("/dispute"):
        job_id = path.split("/")[4]
        place = app._place()
        if place is None:
            return 500, {"ok": False, "error": "place_missing"}
        try:
            result = place.dispute_job(job_id, reason=str(body.get("reason") or ""))
            # Open a watchtower evidence case when tools are available.
            tools = getattr(app, "tools", None)
            if tools is not None and getattr(tools, "watchtower", None) is not None:
                try:
                    case = tools.watchtower.open_case(
                        subject_id=job_id,
                        subject_kind="place_job",
                        opener_id=str(body.get("opener_id") or body.get("buyer_id") or ""),
                        reason=str(body.get("reason") or "place_dispute"),
                    )
                    result["watchtower_case"] = case.get("case")
                    result["watchtower_recommendation"] = case.get("recommendation")
                except Exception as wt_exc:  # noqa: BLE001
                    result["watchtower_error"] = str(wt_exc)[:200]
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return app._place_error(exc)
    if path.startswith("/api/place/jobs/") and path.endswith("/resolve"):
        job_id = path.split("/")[4]
        place = app._place()
        if place is None:
            return 500, {"ok": False, "error": "place_missing"}
        try:
            return 200, place.resolve_dispute(job_id, outcome=str(body.get("outcome") or ""))
        except Exception as exc:  # noqa: BLE001
            return app._place_error(exc)
    if path.startswith("/api/place/jobs/") and "/milestones/" in path and path.endswith("/release"):
        # /api/place/jobs/<id>/milestones/<mid>/release
        parts = path.split("/")
        job_id, milestone_id = parts[4], parts[6]
        place = app._place()
        if place is None:
            return 500, {"ok": False, "error": "place_missing"}
        try:
            return 200, place.release_milestone(job_id, milestone_id)
        except Exception as exc:  # noqa: BLE001
            return app._place_error(exc)
    return None


def _referral(app: Any) -> ReferralLimb | None:
    limb = app.state.limbs.get("referral")
    return limb if isinstance(limb, ReferralLimb) else None


def _sinks(app: Any) -> SinksLimb | None:
    limb = app.state.limbs.get("sinks")
    return limb if isinstance(limb, SinksLimb) else None


def _mesh(app: Any) -> MeshLimb | None:
    limb = app.state.limbs.get("mesh")
    return limb if isinstance(limb, MeshLimb) else None


def _place(app: Any) -> PlaceLimb | None:
    limb = app.state.limbs.get("place")
    return limb if isinstance(limb, PlaceLimb) else None


def _reputation(app: Any) -> ReputationLimb | None:
    limb = app.state.limbs.get("reputation")
    return limb if isinstance(limb, ReputationLimb) else None


def wire_recorders(app: Any) -> None:
    for name in ("place", "mesh", "reputation", "referral", "sinks"):
        limb = app.state.limbs.get(name)
        if limb is not None and hasattr(limb, "bind_recorder"):
            limb.bind_recorder(app.state.record_limb_event)
