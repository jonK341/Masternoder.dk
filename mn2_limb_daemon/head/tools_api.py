"""HTTP API for daemon core tools."""

from __future__ import annotations

from typing import Any, Callable


ErrorFn = Callable[[Exception], tuple[int, dict[str, Any]]]


def _err() -> ErrorFn:
    def _inner(exc: Exception) -> tuple[int, dict[str, Any]]:
        if isinstance(exc, KeyError):
            return 404, {"ok": False, "error": "not_found", "detail": str(exc)}
        if isinstance(exc, ValueError):
            return 400, {"ok": False, "error": str(exc)}
        return 500, {"ok": False, "error": str(exc)}

    return _inner


def _tools(app: Any) -> Any:
    return getattr(app, "tools", None)


def handle_get(app: Any, path: str) -> tuple[int, dict[str, Any]] | None:
    tools = _tools(app)
    if tools is None:
        return None
    if path == "/api/tools":
        return 200, tools.catalog()
    if path == "/api/tools/ideas":
        from mn2_limb_daemon.tools.ideas import ideas_payload

        return 200, ideas_payload()
    if path == "/api/tools/fee":
        return 200, {"ok": True, "fee": tools.fee.status()}
    if path == "/api/tools/entitlements":
        return 200, tools.entitlements.current()
    if path == "/api/tools/upgrades":
        return 200, tools.upgrades.list_catalog()
    if path == "/api/tools/peers":
        return 200, tools.peers.list_peers()
    if path == "/api/tools/wallet":
        return 200, {"ok": True, **tools.wallet.status()}
    if path == "/api/tools/rate-limit":
        return 200, {"ok": True, "rate_limit": tools.rate_limit.status()}
    if path == "/api/tools/missions" or path == "/api/missions":
        return 200, tools.missions.list_board()
    if path == "/api/tools/missions/assignments" or path == "/api/missions/assignments":
        return 200, tools.missions.list_assignments()
    if path in ("/api/tools/escrow", "/api/escrow"):
        return 200, tools.escrow.list_escrows()
    if path.startswith("/api/tools/escrow/") or path.startswith("/api/escrow/"):
        eid = path.rstrip("/").split("/")[-1]
        if eid not in ("escrow", "open", "fund", "approve", "release", "refund", "dispute", "cancel"):
            row = tools.escrow.get(eid)
            if row is None:
                return 404, {"ok": False, "error": "escrow_not_found"}
            return 200, {"ok": True, "escrow": row}
    if path in ("/api/tools/packs", "/api/packs"):
        return 200, tools.packs.list_packs()
    if path in ("/api/tools/packs/publishers", "/api/packs/publishers"):
        return 200, tools.packs.list_publishers()
    if path in ("/api/tools/packs/sales", "/api/packs/sales"):
        return 200, tools.packs.list_sales()
    if path.startswith("/api/tools/packs/") or path.startswith("/api/packs/"):
        tail = path.rstrip("/").split("/")[-1]
        if tail not in ("packs", "publish", "buy", "register", "verify", "publishers", "sales"):
            if path.endswith("/verify"):
                pid = path.rstrip("/").split("/")[-2]
                try:
                    return 200, tools.packs.verify_pack(pid)
                except Exception as exc:  # noqa: BLE001
                    return _err()(exc)
            row = tools.packs.get_pack(tail)
            if row is None:
                return 404, {"ok": False, "error": "pack_not_found"}
            return 200, {"ok": True, "pack": row}
    if path in ("/api/tools/passport", "/api/tools/passports", "/api/passport", "/api/passports"):
        return 200, tools.passport.list_passports()
    if path in ("/api/tools/passport/links", "/api/passport/links"):
        return 200, tools.passport.list_links()
    if path.startswith("/api/tools/passport/") or path.startswith("/api/passport/"):
        tail = path.rstrip("/").split("/")[-1]
        if tail not in ("passport", "passports", "issue", "verify", "lookup", "renew", "revoke", "link", "links"):
            if path.endswith("/verify"):
                pid = path.rstrip("/").split("/")[-2]
                try:
                    return 200, tools.passport.verify(pid)
                except Exception as exc:  # noqa: BLE001
                    return _err()(exc)
            row = tools.passport.get(tail)
            if row is None:
                return 404, {"ok": False, "error": "passport_not_found"}
            return 200, {"ok": True, "passport": row}
    if path in ("/api/tools/relay", "/api/relay"):
        return 200, tools.relay.status()
    if path in ("/api/tools/relay/clients", "/api/relay/clients"):
        return 200, tools.relay.list_clients()
    if path in ("/api/tools/relay/posts", "/api/relay/posts"):
        return 200, tools.relay.list_posts()
    if path in ("/api/tools/battle", "/api/battle"):
        return 200, tools.battle.status()
    if path in ("/api/tools/battle/outcomes", "/api/battle/outcomes"):
        return 200, tools.battle.list_outcomes()
    if path.startswith("/api/tools/battle/") or path.startswith("/api/battle/"):
        tail = path.rstrip("/").split("/")[-1]
        if tail not in ("battle", "outcomes", "settle", "duel", "house"):
            row = tools.battle.get(tail)
            if row is None:
                return 404, {"ok": False, "error": "outcome_not_found"}
            return 200, {"ok": True, "outcome": row}
    if path in ("/api/tools/scheduler", "/api/tools/cron", "/api/scheduler", "/api/cron"):
        return 200, tools.scheduler.status()
    if path in (
        "/api/tools/scheduler/schedules",
        "/api/tools/cron/schedules",
        "/api/scheduler/schedules",
        "/api/cron/schedules",
    ):
        return 200, tools.scheduler.list_schedules()
    if path in (
        "/api/tools/scheduler/runs",
        "/api/tools/cron/runs",
        "/api/scheduler/runs",
        "/api/cron/runs",
    ):
        return 200, tools.scheduler.list_runs()
    if path.startswith("/api/tools/scheduler/") or path.startswith("/api/tools/cron/") or path.startswith("/api/scheduler/") or path.startswith("/api/cron/"):
        tail = path.rstrip("/").split("/")[-1]
        if tail not in ("scheduler", "cron", "schedules", "runs", "create", "run", "due", "pause", "resume", "cancel"):
            row = tools.scheduler.get(tail)
            if row is None:
                return 404, {"ok": False, "error": "schedule_not_found"}
            return 200, {"ok": True, "schedule": row}
    if path in ("/api/tools/watchtower", "/api/watchtower"):
        return 200, tools.watchtower.status()
    if path in ("/api/tools/watchtower/watchers", "/api/watchtower/watchers"):
        return 200, tools.watchtower.list_watchers()
    if path in ("/api/tools/watchtower/attestations", "/api/watchtower/attestations"):
        return 200, tools.watchtower.list_attestations()
    if path in ("/api/tools/watchtower/cases", "/api/watchtower/cases"):
        return 200, tools.watchtower.list_cases()
    if path.startswith("/api/tools/watchtower/") or path.startswith("/api/watchtower/"):
        tail = path.rstrip("/").split("/")[-1]
        if tail not in (
            "watchtower",
            "watchers",
            "attestations",
            "cases",
            "register",
            "attest",
            "open",
            "recommend",
            "resolve",
        ):
            if path.endswith("/recommend"):
                # /api/tools/watchtower/cases/<id>/recommend or subject recommend via query body on POST
                pass
            case = tools.watchtower.get_case(tail)
            if case is not None:
                return 200, {"ok": True, "case": case}
            return 404, {"ok": False, "error": "not_found"}
    if path in ("/api/tools/treasury", "/api/treasury"):
        return 200, tools.treasury.status()
    if path in ("/api/tools/treasury/recipients", "/api/treasury/recipients"):
        return 200, tools.treasury.list_recipients()
    if path in ("/api/tools/treasury/distributions", "/api/treasury/distributions"):
        return 200, tools.treasury.list_distributions()
    if path in ("/api/tools/mobile", "/api/mobile"):
        return 200, tools.mobile.status()
    if path in ("/api/tools/mobile/snapshot", "/api/mobile/snapshot"):
        try:
            return 200, tools.mobile.snapshot()
        except Exception as exc:  # noqa: BLE001
            return _err()(exc)
    if path in ("/api/tools/mobile/tui", "/api/mobile/tui"):
        try:
            return 200, {"ok": True, "text": tools.mobile.tui_text()}
        except Exception as exc:  # noqa: BLE001
            return _err()(exc)
    if path in ("/api/tools/mobile/actions", "/api/mobile/actions"):
        return 200, {"ok": True, "actions": tools.mobile.action_catalog()}
    if path in ("/api/tools/machine", "/api/machine", "/api/economy", "/api/economy/snapshot"):
        try:
            return 200, tools.machine.snapshot()
        except Exception as exc:  # noqa: BLE001
            return _err()(exc)
    if path in ("/api/tools/machine/status", "/api/machine/status", "/api/economy/status"):
        return 200, {"ok": True, **tools.machine.status()}
    if path in ("/api/tools/play", "/api/play", "/api/economy/play"):
        return 200, tools.playbook.catalog()
    return None


def handle_post(app: Any, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    tools = _tools(app)
    if tools is None:
        return None
    err = _err()

    # Rate-limit mutating tool endpoints (and callers may also rate-limit limb posts).
    if path.startswith("/api/tools/"):
        gate = tools.check_rate(str(body.get("client_id") or body.get("buyer_id") or "tools"))
        if not gate.get("allowed", True):
            return 429, {"ok": False, "error": "rate_limited", **gate}

    if path == "/api/tools/fee/quote":
        quote = tools.apply_fee(
            float(body.get("amount_mn2") or 0),
            kind=str(body.get("kind") or "economic"),
        )
        return 200, quote

    if path == "/api/tools/entitlements/activate":
        try:
            return 200, tools.entitlements.activate(
                tier=str(body.get("tier") or "free"),
                license_key=str(body.get("license_key") or ""),
                owner_id=str(body.get("owner_id") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path == "/api/tools/upgrades/purchase":
        try:
            result = tools.purchase_upgrade(
                str(body.get("upgrade_id") or body.get("id") or ""),
                buyer_id=str(body.get("buyer_id") or "local"),
                txid=str(body.get("txid") or "") or None,
            )
            # Open a sink_terms-style contract for the upgrade purchase when possible.
            if hasattr(app, "maybe_open_contract"):
                purchase = result.get("purchase") or {}
                fee = purchase.get("fee") or {}
                ctr = app.maybe_open_contract(
                    kind="sink_terms",
                    limb="sinks",
                    parties=[
                        {"role": "buyer", "id": str(purchase.get("buyer_id") or "local")},
                        {"role": "treasury", "id": "upgrades"},
                    ],
                    amount_mn2=float(purchase.get("price_mn2") or 0),
                    terms={
                        "upgrade_id": purchase.get("upgrade_id"),
                        "fee_mn2": fee.get("fee_mn2"),
                        "source": "upgrade_shop",
                    },
                    linked={"purchase_id": str(purchase.get("purchase_id") or "")},
                    txid=str(purchase.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["contract"] = ctr
            if hasattr(app, "apply_upgrade_effects"):
                result["applied"] = app.apply_upgrade_effects()
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path == "/api/tools/peers/register":
        try:
            return 200, tools.peers.register(
                name=str(body.get("name") or ""),
                head_url=str(body.get("head_url") or ""),
                limbs=list(body.get("limbs") or []),
                pay_address=str(body.get("pay_address") or ""),
                note=str(body.get("note") or ""),
                peer_id=str(body.get("peer_id") or "") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path.startswith("/api/tools/peers/") and path.endswith("/remove"):
        peer_id = path.split("/")[4]
        try:
            return 200, tools.peers.remove(peer_id)
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path == "/api/tools/wallet/probe":
        return 200, tools.wallet.probe()

    if path == "/api/tools/wallet/newaddress":
        try:
            return 200, tools.wallet.new_address(label=str(body.get("label") or ""))
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/missions/create", "/api/missions/create"):
        try:
            return 200, tools.missions.create_mission(
                mission_id=str(body.get("mission_id") or "") or None,
                title=str(body.get("title") or ""),
                description=str(body.get("description") or ""),
                reward_mn2=float(body.get("reward_mn2") or 0),
                limb=str(body.get("limb") or "place"),
                difficulty=str(body.get("difficulty") or "custom"),
                proof_hint=str(body.get("proof_hint") or ""),
                max_claims=int(body.get("max_claims") or 100),
                poster_id=str(body.get("poster_id") or "operator"),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/missions/claim", "/api/missions/claim"):
        try:
            result = tools.missions.claim(
                str(body.get("mission_id") or ""),
                agent_id=str(body.get("agent_id") or ""),
                pay_address=str(body.get("pay_address") or ""),
            )
            assignment = result.get("assignment") or {}
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="job",
                    limb="place",
                    parties=[
                        {"role": "poster", "id": "mission_board"},
                        {"role": "agent", "id": str(assignment.get("agent_id") or "")},
                    ],
                    amount_mn2=float(assignment.get("reward_mn2") or 0),
                    terms={
                        "mission_id": assignment.get("mission_id"),
                        "title": assignment.get("title"),
                        "source": "mission_board",
                    },
                    linked={"assignment_id": str(assignment.get("assignment_id") or "")},
                    status="active",
                )
                if ctr:
                    result["contract"] = ctr
                    try:
                        tools.missions.attach_contract(
                            str(assignment.get("assignment_id") or ""),
                            str(ctr.get("contract_id") or ""),
                        )
                        result["assignment"]["contract_id"] = ctr.get("contract_id")
                    except Exception:  # noqa: BLE001
                        pass
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/missions/submit", "/api/missions/submit"):
        try:
            return 200, tools.missions.submit(
                str(body.get("assignment_id") or ""),
                proof=str(body.get("proof") or ""),
                note=str(body.get("note") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/missions/approve", "/api/missions/approve"):
        try:
            result = tools.missions.approve(
                str(body.get("assignment_id") or ""),
                reviewer_id=str(body.get("reviewer_id") or "operator"),
                txid=str(body.get("txid") or "") or None,
            )
            assignment = result.get("assignment") or {}
            payout = result.get("payout") or {}
            if hasattr(app, "maybe_open_contract") and assignment.get("status") == "paid":
                ctr = app.maybe_open_contract(
                    kind="job",
                    limb="place",
                    parties=[
                        {"role": "poster", "id": "mission_board"},
                        {"role": "agent", "id": str(assignment.get("agent_id") or "")},
                    ],
                    amount_mn2=float(payout.get("net_mn2") or assignment.get("reward_mn2") or 0),
                    terms={
                        "mission_id": assignment.get("mission_id"),
                        "assignment_id": assignment.get("assignment_id"),
                        "fee_mn2": payout.get("fee_mn2"),
                        "source": "mission_payout",
                    },
                    linked={
                        "assignment_id": str(assignment.get("assignment_id") or ""),
                        "prior_contract_id": str(assignment.get("contract_id") or ""),
                    },
                    txid=str(payout.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["payout_contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/missions/reject", "/api/missions/reject"):
        try:
            return 200, tools.missions.reject(
                str(body.get("assignment_id") or ""),
                reason=str(body.get("reason") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/missions/cancel", "/api/missions/cancel"):
        try:
            return 200, tools.missions.cancel(
                str(body.get("assignment_id") or ""),
                reason=str(body.get("reason") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/open", "/api/escrow/open"):
        try:
            result = tools.escrow.open(
                buyer_id=str(body.get("buyer_id") or ""),
                agent_id=str(body.get("agent_id") or ""),
                amount_mn2=float(body.get("amount_mn2") or 0),
                buyer_address=str(body.get("buyer_address") or ""),
                agent_address=str(body.get("agent_address") or ""),
                title=str(body.get("title") or ""),
                job_id=str(body.get("job_id") or ""),
                memo=str(body.get("memo") or ""),
            )
            escrow = result.get("escrow") or {}
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="job",
                    limb="place",
                    parties=[
                        {"role": "buyer", "id": str(escrow.get("buyer_id") or "")},
                        {"role": "agent", "id": str(escrow.get("agent_id") or "")},
                    ],
                    amount_mn2=float(escrow.get("amount_mn2") or 0),
                    terms={
                        "source": "escrow",
                        "escrow_id": escrow.get("escrow_id"),
                        "escrow_address": escrow.get("escrow_address"),
                        "multisig": escrow.get("multisig"),
                        "title": escrow.get("title"),
                    },
                    linked={"escrow_id": str(escrow.get("escrow_id") or "")},
                    status="active",
                )
                if ctr:
                    result["contract"] = ctr
                    try:
                        tools.escrow.attach_contract(
                            str(escrow.get("escrow_id") or ""),
                            str(ctr.get("contract_id") or ""),
                        )
                        result["escrow"]["contract_id"] = ctr.get("contract_id")
                    except Exception:  # noqa: BLE001
                        pass
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/fund", "/api/escrow/fund"):
        try:
            return 200, tools.escrow.fund(
                str(body.get("escrow_id") or ""),
                txid=str(body.get("txid") or "") or None,
                self_fund=bool(body.get("self_fund")),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/approve", "/api/escrow/approve"):
        try:
            return 200, tools.escrow.approve(
                str(body.get("escrow_id") or ""),
                party=str(body.get("party") or ""),
                action=str(body.get("action") or "release"),
                party_id=str(body.get("party_id") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/release", "/api/escrow/release"):
        try:
            result = tools.escrow.release(
                str(body.get("escrow_id") or ""),
                operator_force=bool(body.get("operator_force")),
                txid=str(body.get("txid") or "") or None,
            )
            settlement = result.get("settlement") or {}
            escrow = result.get("escrow") or {}
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="job",
                    limb="place",
                    parties=[
                        {"role": "buyer", "id": str(escrow.get("buyer_id") or "")},
                        {"role": "agent", "id": str(escrow.get("agent_id") or "")},
                    ],
                    amount_mn2=float(settlement.get("net_mn2") or escrow.get("amount_mn2") or 0),
                    terms={
                        "source": "escrow_release",
                        "escrow_id": escrow.get("escrow_id"),
                        "fee_mn2": settlement.get("fee_mn2"),
                    },
                    linked={"escrow_id": str(escrow.get("escrow_id") or "")},
                    txid=str(settlement.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["settle_contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/refund", "/api/escrow/refund"):
        try:
            result = tools.escrow.refund(
                str(body.get("escrow_id") or ""),
                operator_force=bool(body.get("operator_force")),
                txid=str(body.get("txid") or "") or None,
            )
            settlement = result.get("settlement") or {}
            escrow = result.get("escrow") or {}
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="job",
                    limb="place",
                    parties=[
                        {"role": "buyer", "id": str(escrow.get("buyer_id") or "")},
                        {"role": "agent", "id": str(escrow.get("agent_id") or "")},
                    ],
                    amount_mn2=float(settlement.get("net_mn2") or escrow.get("amount_mn2") or 0),
                    terms={
                        "source": "escrow_refund",
                        "escrow_id": escrow.get("escrow_id"),
                        "fee_mn2": settlement.get("fee_mn2"),
                    },
                    linked={"escrow_id": str(escrow.get("escrow_id") or "")},
                    txid=str(settlement.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["settle_contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/dispute", "/api/escrow/dispute"):
        try:
            return 200, tools.escrow.dispute(
                str(body.get("escrow_id") or ""),
                reason=str(body.get("reason") or ""),
                party=str(body.get("party") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/escrow/cancel", "/api/escrow/cancel"):
        try:
            return 200, tools.escrow.cancel(
                str(body.get("escrow_id") or ""),
                reason=str(body.get("reason") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/packs/register", "/api/packs/register"):
        try:
            return 200, tools.packs.register_publisher(
                name=str(body.get("name") or ""),
                pay_address=str(body.get("pay_address") or ""),
                secret=str(body.get("secret") or ""),
                publisher_id=str(body.get("publisher_id") or "") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/packs/publish", "/api/packs/publish"):
        try:
            grants = body.get("grants") if isinstance(body.get("grants"), dict) else {}
            return 200, tools.packs.publish(
                publisher_id=str(body.get("publisher_id") or ""),
                secret=str(body.get("secret") or ""),
                title=str(body.get("title") or ""),
                price_mn2=float(body.get("price_mn2") or 0),
                grants=grants,
                description=str(body.get("description") or ""),
                limbs=list(body.get("limbs") or []),
                pack_id=str(body.get("pack_id") or "") or None,
                version=str(body.get("version") or "1.0.0"),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/packs/buy", "/api/packs/buy"):
        try:
            result = tools.packs.buy(
                str(body.get("pack_id") or ""),
                buyer_id=str(body.get("buyer_id") or ""),
                txid=str(body.get("txid") or "") or None,
                buyer_address=str(body.get("buyer_address") or ""),
            )
            sale = result.get("sale") or {}
            try:
                tools.machine.record_pack_sale(price_mn2=float(sale.get("price_mn2") or 0))
            except Exception:  # noqa: BLE001
                pass
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="sink_terms",
                    limb="sinks",
                    parties=[
                        {"role": "buyer", "id": str(sale.get("buyer_id") or "")},
                        {"role": "seller", "id": str(sale.get("publisher_id") or "publisher")},
                    ],
                    amount_mn2=float(sale.get("price_mn2") or 0),
                    terms={
                        "source": "pack_marketplace",
                        "pack_id": sale.get("pack_id"),
                        "fee_mn2": (sale.get("fee") or {}).get("fee_mn2"),
                        "seller_net_mn2": sale.get("seller_net_mn2"),
                    },
                    linked={"sale_id": str(sale.get("sale_id") or "")},
                    txid=str(sale.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/packs/verify", "/api/packs/verify"):
        try:
            return 200, tools.packs.verify_pack(str(body.get("pack_id") or ""))
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/passport/issue", "/api/passport/issue"):
        try:
            skills = body.get("skills") if isinstance(body.get("skills"), dict) else {}
            result = tools.passport.issue(
                agent_id=str(body.get("agent_id") or ""),
                mn2_address=str(body.get("mn2_address") or ""),
                display_name=str(body.get("display_name") or ""),
                limbs=list(body.get("limbs") or []),
                skills=skills,
                bio=str(body.get("bio") or ""),
                allocate_address=bool(body.get("allocate_address")),
            )
            passport = result.get("passport") or {}
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="bond",
                    limb="reputation",
                    parties=[{"role": "agent", "id": str(passport.get("agent_id") or "")}],
                    amount_mn2=max(0.001, float((passport.get("fee") or {}).get("fee_mn2") or 0.001)),
                    terms={
                        "source": "agent_passport",
                        "passport_id": passport.get("passport_id"),
                        "terms_hash": passport.get("terms_hash"),
                        "mn2_address": passport.get("mn2_address"),
                        "limbs": passport.get("limbs"),
                    },
                    linked={"passport_id": str(passport.get("passport_id") or "")},
                    txid=str(passport.get("anchor_txid") or "") or None,
                    status="active",
                )
                if ctr:
                    result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/passport/verify", "/api/passport/verify"):
        try:
            return 200, tools.passport.verify(str(body.get("passport_id") or ""))
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/passport/lookup", "/api/passport/lookup"):
        try:
            return 200, tools.passport.lookup(
                passport_id=str(body.get("passport_id") or ""),
                agent_id=str(body.get("agent_id") or ""),
                mn2_address=str(body.get("mn2_address") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/passport/renew", "/api/passport/renew"):
        try:
            skills = body.get("skills") if isinstance(body.get("skills"), dict) else None
            return 200, tools.passport.renew(
                str(body.get("passport_id") or ""),
                display_name=str(body["display_name"]) if body.get("display_name") is not None else None,
                limbs=list(body.get("limbs") or []) if body.get("limbs") is not None else None,
                skills=skills,
                bio=str(body["bio"]) if body.get("bio") is not None else None,
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/passport/revoke", "/api/passport/revoke"):
        try:
            return 200, tools.passport.revoke(
                str(body.get("passport_id") or ""),
                reason=str(body.get("reason") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/passport/link", "/api/passport/link"):
        try:
            return 200, tools.passport.link_event(
                passport_id=str(body.get("passport_id") or ""),
                agent_id=str(body.get("agent_id") or ""),
                limb=str(body.get("limb") or ""),
                event_kind=str(body.get("event_kind") or body.get("kind") or "event"),
                ref_id=str(body.get("ref_id") or ""),
                txid=str(body.get("txid") or ""),
                note=str(body.get("note") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/relay/register", "/api/relay/register"):
        try:
            return 200, tools.relay.register_client(
                name=str(body.get("name") or ""),
                client_id=str(body.get("client_id") or ""),
                secret=str(body.get("secret") or ""),
                peer_id=str(body.get("peer_id") or ""),
                pay_address=str(body.get("pay_address") or ""),
                note=str(body.get("note") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/relay/quote", "/api/relay/quote"):
        try:
            return 200, tools.relay.quote_bandwidth(
                payload=body.get("payload"),
                events=int(body.get("events") or 1),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/relay/post", "/api/relay/post"):
        try:
            result = tools.relay.post(
                client_id=str(body.get("client_id") or ""),
                secret=str(body.get("secret") or ""),
                limb=str(body.get("limb") or "mesh"),
                kind=str(body.get("kind") or "relay"),
                amount_mn2=float(body.get("amount_mn2") or 0),
                from_agent=str(body.get("from_agent") or ""),
                to_agent=str(body.get("to_agent") or ""),
                note=str(body.get("note") or ""),
                payload=body.get("payload"),
                txid=str(body.get("txid") or ""),
                ref_id=str(body.get("ref_id") or ""),
            )
            fwd = result.get("forward") or {}
            state = getattr(app, "state", None)
            if state is not None and hasattr(state, "record_limb_event"):
                try:
                    state.record_limb_event(
                        kind=str(fwd.get("kind") or "relay"),
                        limb=str(fwd.get("limb") or "mesh"),
                        amount_mn2=float(fwd.get("amount_mn2") or 0),
                        from_agent=str(fwd.get("from_agent") or ""),
                        to_agent=str(fwd.get("to_agent") or ""),
                        txid=str(fwd.get("txid") or "") or None,
                        note=str(fwd.get("note") or "relay"),
                    )
                    result["forwarded"] = True
                except ValueError as wash:
                    result["forwarded"] = False
                    result["forward_error"] = str(wash)
            if hasattr(app, "maybe_open_contract"):
                post = result.get("post") or {}
                ctr = app.maybe_open_contract(
                    kind="service",
                    limb=str(post.get("limb") or "mesh"),
                    parties=[
                        {"role": "client", "id": str(post.get("client_id") or "")},
                        {"role": "operator", "id": "relay"},
                    ],
                    amount_mn2=max(
                        0.001,
                        float((post.get("fee") or {}).get("fee_mn2") or 0)
                        + float(post.get("bandwidth_gross_mn2") or 0.001),
                    ),
                    terms={
                        "source": "live_relay",
                        "post_id": post.get("post_id"),
                        "kind": post.get("kind"),
                        "payload_bytes": post.get("payload_bytes"),
                    },
                    linked={"post_id": str(post.get("post_id") or "")},
                    txid=str(post.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/battle/settle",
        "/api/battle/settle",
        "/api/tools/battle/duel",
        "/api/battle/duel",
        "/api/tools/battle/house",
        "/api/battle/house",
    ):
        try:
            details = body.get("details") if isinstance(body.get("details"), dict) else {}
            if path.endswith("/duel"):
                result = tools.battle.settle_duel(
                    player_id=str(body.get("player_id") or body.get("user_id") or ""),
                    opponent_id=str(body.get("opponent_id") or ""),
                    bet_mn2=float(body.get("bet_mn2") or body.get("amount_mn2") or 0),
                    winner_id=str(body.get("winner_id") or ""),
                    game=str(body.get("game") or "duel"),
                    bet_id=str(body.get("bet_id") or ""),
                    details=details,
                    txid=str(body.get("txid") or ""),
                )
            elif path.endswith("/house"):
                result = tools.battle.settle_house(
                    player_id=str(body.get("player_id") or body.get("user_id") or ""),
                    game=str(body.get("game") or "casino"),
                    bet_mn2=float(body.get("bet_mn2") or body.get("amount_mn2") or body.get("bet") or 0),
                    outcome=str(body.get("outcome") or body.get("result") or "loss"),
                    payout_mn2=float(body.get("payout_mn2") or body.get("payout") or 0),
                    bet_id=str(body.get("bet_id") or ""),
                    details=details,
                    txid=str(body.get("txid") or ""),
                )
            else:
                result = tools.battle.settle(
                    player_id=str(body.get("player_id") or body.get("user_id") or ""),
                    game=str(body.get("game") or "unknown"),
                    bet_mn2=float(body.get("bet_mn2") or body.get("amount_mn2") or body.get("bet") or 0),
                    outcome=str(body.get("outcome") or body.get("result") or "loss"),
                    payout_mn2=float(body.get("payout_mn2") or body.get("payout") or 0),
                    opponent_id=str(body.get("opponent_id") or ""),
                    route=str(body.get("route") or "auto"),
                    bet_id=str(body.get("bet_id") or ""),
                    details=details,
                    txid=str(body.get("txid") or ""),
                    currency=str(body.get("currency") or "mn2"),
                )
            if result.get("deduped"):
                return 200, result
            row = result.get("outcome") or {}
            fwd = result.get("forward") or {}
            state = getattr(app, "state", None)
            if state is not None and hasattr(state, "record_limb_event"):
                try:
                    state.record_limb_event(
                        kind=str(fwd.get("kind") or "battle"),
                        limb=str(fwd.get("limb") or row.get("limb") or "sinks"),
                        amount_mn2=float(fwd.get("amount_mn2") or row.get("bet_mn2") or 0),
                        from_agent=str(fwd.get("from_agent") or ""),
                        to_agent=str(fwd.get("to_agent") or ""),
                        txid=str(fwd.get("txid") or "") or None,
                        note=str(fwd.get("note") or "battle"),
                    )
                    result["forwarded"] = True
                except ValueError as wash:
                    result["forwarded"] = False
                    result["forward_error"] = str(wash)
            # Best-effort limb sinks/mesh ingest when configured.
            if bool(getattr(tools.battle, "forward_to_limbs", True)):
                try:
                    limbs = getattr(getattr(app, "state", None), "limbs", None)
                    if fwd.get("route") == "sinks" and limbs is not None:
                        sinks = limbs.get("sinks") if hasattr(limbs, "get") else None
                        if sinks is not None and hasattr(sinks, "spend"):
                            sink_res = sinks.spend(
                                source=str(fwd.get("sink_source") or "casino"),
                                user_id=str(row.get("player_id") or ""),
                                amount_mn2=float(row.get("bet_mn2") or 0),
                                sku=str(fwd.get("sku") or ""),
                                txid=str(row.get("txid") or ""),
                            )
                            result["limb_sink"] = {
                                "ok": True,
                                "sink_id": (sink_res.get("sink") or {}).get("sink_id"),
                                "txid": sink_res.get("txid"),
                            }
                    elif fwd.get("route") == "mesh":
                        mesh = None
                        if hasattr(app, "_mesh"):
                            mesh = app._mesh()
                        elif limbs is not None and hasattr(limbs, "get"):
                            mesh = limbs.get("mesh")
                        if mesh is not None and hasattr(mesh, "ingest_external_call"):
                            mesh_res = mesh.ingest_external_call(
                                caller_id=str(row.get("player_id") or ""),
                                provider_id=str(row.get("opponent_id") or ""),
                                amount_mn2=float(row.get("bet_mn2") or 0),
                                service=str(fwd.get("mesh_service") or "battle"),
                                txid=str(row.get("txid") or ""),
                                payload=str((row.get("details") or {}).get("note") or row.get("result") or ""),
                            )
                            result["limb_mesh"] = {
                                "ok": True,
                                "call_id": (mesh_res.get("call") or {}).get("call_id"),
                                "txid": mesh_res.get("txid"),
                            }
                except Exception as limb_exc:  # noqa: BLE001
                    result["limb_forward_error"] = str(limb_exc)[:200]
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind=str(row.get("contract_kind") or "sink_terms"),
                    limb=str(row.get("limb") or "sinks"),
                    parties=[
                        {"role": "player", "id": str(row.get("player_id") or "")},
                        {
                            "role": "opponent" if row.get("route") == "mesh" else "house",
                            "id": str(row.get("opponent_id") or row.get("to_agent") or "casino_house"),
                        },
                    ],
                    amount_mn2=float(row.get("amount_mn2") or row.get("bet_mn2") or 0),
                    terms=dict(row.get("terms") or {}),
                    linked={"outcome_id": str(row.get("outcome_id") or ""), "bet_id": row.get("bet_id")},
                    txid=str(row.get("txid") or "") or None,
                    status="settled",
                    sink_address=None,
                )
                if ctr:
                    result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/scheduler/create",
        "/api/tools/cron/create",
        "/api/scheduler/create",
        "/api/cron/create",
    ):
        try:
            params = body.get("params") if isinstance(body.get("params"), dict) else {}
            interval = body.get("interval_seconds")
            return 200, tools.scheduler.create(
                title=str(body.get("title") or ""),
                action=str(body.get("action") or "heartbeat"),
                every=str(body.get("every") or ""),
                interval_seconds=int(interval) if interval is not None else None,
                limb=str(body.get("limb") or ""),
                params=params,
                owner_id=str(body.get("owner_id") or body.get("client_id") or "local"),
                schedule_id=str(body.get("schedule_id") or ""),
                note=str(body.get("note") or ""),
                run_immediately=bool(body.get("run_immediately")),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/scheduler/run",
        "/api/tools/cron/run",
        "/api/scheduler/run",
        "/api/cron/run",
    ):
        try:
            handlers = {}
            if hasattr(app, "_scheduler_handlers"):
                handlers = app._scheduler_handlers()
            sid = str(body.get("schedule_id") or "")
            if sid:
                action = str((tools.scheduler.get(sid) or {}).get("action") or "")
                handler = handlers.get(action) if handlers else None
                return 200, tools.scheduler.run_one(
                    sid,
                    handler=handler,
                    force=bool(body.get("force")),
                )
            return 200, tools.scheduler.run_due(handlers=handlers or None)
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/scheduler/due",
        "/api/tools/cron/due",
        "/api/scheduler/due",
        "/api/cron/due",
    ):
        try:
            handlers = {}
            if hasattr(app, "_scheduler_handlers"):
                handlers = app._scheduler_handlers()
            return 200, tools.scheduler.run_due(handlers=handlers or None)
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/scheduler/pause",
        "/api/tools/cron/pause",
        "/api/scheduler/pause",
        "/api/cron/pause",
    ):
        try:
            return 200, tools.scheduler.pause(str(body.get("schedule_id") or ""))
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/scheduler/resume",
        "/api/tools/cron/resume",
        "/api/scheduler/resume",
        "/api/cron/resume",
    ):
        try:
            return 200, tools.scheduler.resume(str(body.get("schedule_id") or ""))
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/scheduler/cancel",
        "/api/tools/cron/cancel",
        "/api/scheduler/cancel",
        "/api/cron/cancel",
    ):
        try:
            return 200, tools.scheduler.cancel(str(body.get("schedule_id") or ""))
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/watchtower/register", "/api/watchtower/register"):
        try:
            return 200, tools.watchtower.register_watcher(
                name=str(body.get("name") or ""),
                watcher_id=str(body.get("watcher_id") or ""),
                secret=str(body.get("secret") or ""),
                peer_id=str(body.get("peer_id") or ""),
                pay_address=str(body.get("pay_address") or ""),
                note=str(body.get("note") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/watchtower/attest", "/api/watchtower/attest"):
        try:
            result = tools.watchtower.attest(
                watcher_id=str(body.get("watcher_id") or ""),
                secret=str(body.get("secret") or ""),
                subject_id=str(body.get("subject_id") or body.get("job_id") or ""),
                subject_kind=str(body.get("subject_kind") or "place_job"),
                verdict=str(body.get("verdict") or ""),
                note=str(body.get("note") or ""),
                uri=str(body.get("uri") or ""),
            )
            att = result.get("attestation") or {}
            if hasattr(app, "maybe_open_contract"):
                ctr = app.maybe_open_contract(
                    kind="service",
                    limb="place",
                    parties=[
                        {"role": "watcher", "id": str(att.get("watcher_id") or "")},
                        {"role": "subject", "id": str(att.get("subject_id") or "")},
                    ],
                    amount_mn2=max(
                        0.001,
                        float((att.get("fee") or {}).get("fee_mn2") or 0.001),
                    ),
                    terms={
                        "source": "watchtower",
                        "attestation_id": att.get("attestation_id"),
                        "evidence_hash": att.get("evidence_hash"),
                        "verdict": att.get("verdict"),
                        "subject_kind": att.get("subject_kind"),
                    },
                    linked={"attestation_id": str(att.get("attestation_id") or "")},
                    txid=str(att.get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["contract"] = ctr
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/watchtower/open", "/api/watchtower/open", "/api/tools/watchtower/case", "/api/watchtower/case"):
        try:
            return 200, tools.watchtower.open_case(
                subject_id=str(body.get("subject_id") or body.get("job_id") or ""),
                subject_kind=str(body.get("subject_kind") or "place_job"),
                opener_id=str(body.get("opener_id") or body.get("client_id") or ""),
                reason=str(body.get("reason") or ""),
                case_id=str(body.get("case_id") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/watchtower/recommend", "/api/watchtower/recommend"):
        try:
            return 200, tools.watchtower.recommend(
                subject_id=str(body.get("subject_id") or body.get("job_id") or ""),
                subject_kind=str(body.get("subject_kind") or "place_job"),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/watchtower/resolve", "/api/watchtower/resolve"):
        try:
            result = tools.watchtower.resolve_case(
                str(body.get("case_id") or ""),
                outcome=str(body.get("outcome") or ""),
                follow_recommendation=bool(body.get("follow_recommendation", True)),
            )
            fwd = result.get("forward") or {}
            # Best-effort apply to place dispute when subject is a place job.
            if (
                fwd.get("subject_kind") == "place_job"
                and fwd.get("dispute_outcome") in ("release", "refund")
                and hasattr(app, "_place")
            ):
                place = app._place()
                if place is not None and hasattr(place, "resolve_dispute"):
                    try:
                        job = None
                        if hasattr(place, "store") and place.store is not None:
                            job = place.store.get(str(fwd.get("subject_id") or ""))
                        if job and job.get("status") == "disputed":
                            applied = place.resolve_dispute(
                                str(fwd.get("subject_id")),
                                outcome=str(fwd.get("dispute_outcome")),
                            )
                            result["place_resolve"] = applied
                    except Exception as place_exc:  # noqa: BLE001
                        result["place_resolve_error"] = str(place_exc)[:200]
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/treasury/quote", "/api/treasury/quote"):
        try:
            return 200, tools.treasury.quote(
                float(body.get("amount_mn2") or body.get("amount") or 0),
                kind=str(body.get("kind") or "fee"),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/treasury/distribute", "/api/treasury/distribute"):
        try:
            result = tools.treasury.distribute(
                float(body.get("amount_mn2") or body.get("amount") or 0),
                kind=str(body.get("kind") or "fee"),
                source=str(body.get("source") or ""),
                note=str(body.get("note") or ""),
                txid=str(body.get("txid") or ""),
                dry_run=bool(body.get("dry_run")),
            )
            dist = result.get("distribution") or {}
            if hasattr(app, "maybe_open_contract") and not body.get("dry_run"):
                ctr = app.maybe_open_contract(
                    kind="sink_terms",
                    limb="sinks",
                    parties=[
                        {"role": "source", "id": str(body.get("source") or "house")},
                        {"role": "treasury", "id": "split"},
                    ],
                    amount_mn2=float(dist.get("gross_mn2") or 0),
                    terms={
                        "source": "treasury_splits",
                        "distribution_id": dist.get("distribution_id"),
                        "legs": [
                            {
                                "recipient_id": leg.get("recipient_id"),
                                "amount_mn2": leg.get("amount_mn2"),
                                "address": leg.get("address"),
                            }
                            for leg in (dist.get("legs") or [])
                        ],
                    },
                    linked={"distribution_id": str(dist.get("distribution_id") or "")},
                    txid=str((dist.get("legs") or [{}])[0].get("txid") or "") or None,
                    status="settled",
                )
                if ctr:
                    result["contract"] = ctr
            state = getattr(app, "state", None)
            if state is not None and hasattr(state, "record_limb_event") and not body.get("dry_run"):
                try:
                    for leg in dist.get("legs") or []:
                        state.record_limb_event(
                            kind="treasury_split",
                            limb="sinks",
                            amount_mn2=float(leg.get("amount_mn2") or 0),
                            from_agent=str(body.get("source") or "house"),
                            to_agent=str(leg.get("recipient_id") or "treasury"),
                            txid=str(leg.get("txid") or "") or None,
                            note=f"treasury split {dist.get('distribution_id')}",
                        )
                    result["forwarded"] = True
                except ValueError as wash:
                    result["forwarded"] = False
                    result["forward_error"] = str(wash)
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/treasury/set-recipient", "/api/treasury/set-recipient"):
        try:
            weight = body.get("weight")
            bps = body.get("bps")
            enabled = body.get("enabled")
            return 200, tools.treasury.set_recipient(
                str(body.get("recipient_id") or body.get("id") or ""),
                address=str(body["address"]) if body.get("address") is not None else None,
                weight=float(weight) if weight is not None else None,
                bps=int(bps) if bps is not None else None,
                label=str(body["label"]) if body.get("label") is not None else None,
                enabled=bool(enabled) if enabled is not None else None,
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/mobile/action",
        "/api/mobile/action",
        "/api/tools/mobile/run",
        "/api/mobile/run",
    ):
        try:
            amount = body.get("amount_mn2")
            if amount is None:
                amount = body.get("amount")
            return 200, tools.mobile.run_action(
                str(body.get("action") or body.get("id") or "snapshot"),
                amount_mn2=float(amount) if amount is not None else None,
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/machine/heartbeat",
        "/api/machine/heartbeat",
        "/api/economy/heartbeat",
    ):
        try:
            return 200, tools.machine.heartbeat(
                viewer_id=str(body.get("viewer_id") or ""),
                page=str(body.get("page") or "/economy/"),
                referrer=str(body.get("referrer") or ""),
                user_id=str(body.get("user_id") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in ("/api/tools/machine/tip", "/api/machine/tip", "/api/economy/tip"):
        try:
            return 200, tools.machine.tip(
                amount_mn2=float(body.get("amount_mn2") or body.get("amount") or 0),
                from_user=str(body.get("from_user") or body.get("user_id") or "viewer"),
                note=str(body.get("note") or ""),
                txid=str(body.get("txid") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/machine/ensure-offers",
        "/api/machine/ensure-offers",
        "/api/economy/ensure-offers",
    ):
        try:
            return 200, tools.machine.ensure_offers()
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/machine/buy",
        "/api/machine/buy",
        "/api/economy/buy",
        "/api/economy/buy-pack",
    ):
        try:
            pack_id = str(body.get("pack_id") or "").strip()
            if not pack_id:
                offers = list((tools.packs.list_packs().get("packs") or []))
                if offers:
                    pack_id = str(offers[0].get("pack_id") or "")
            result = tools.packs.buy(
                pack_id,
                buyer_id=str(body.get("buyer_id") or body.get("user_id") or "viewer"),
                txid=str(body.get("txid") or "") or None,
                buyer_address=str(body.get("buyer_address") or ""),
            )
            sale = result.get("sale") or {}
            try:
                tools.machine.record_pack_sale(price_mn2=float(sale.get("price_mn2") or 0))
            except Exception:  # noqa: BLE001
                pass
            return 200, result
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    if path in (
        "/api/tools/play",
        "/api/tools/play/run",
        "/api/play",
        "/api/play/run",
        "/api/economy/play",
        "/api/economy/play/run",
    ):
        try:
            return 200, tools.playbook.run(
                str(body.get("action") or body.get("play") or body.get("id") or "list"),
                player_id=str(body.get("player_id") or body.get("user_id") or body.get("agent_id") or "player"),
                pay_address=str(body.get("pay_address") or body.get("deposit_address") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return err(exc)

    return None
