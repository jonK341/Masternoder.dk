"""One-tap playbook — turn limb menu mechanics into usable money loops.

Each action is a complete demo/earn path with sensible defaults so operators
and /economy/ players do not need to memorize CLI flags.
"""

from __future__ import annotations

import secrets
import time
import uuid
from typing import Any


PLAYS: dict[str, dict[str, str]] = {
    "mission_earn": {
        "label": "Mission earn",
        "blurb": "Claim welcome mission → submit proof → approve payout",
    },
    "escrow_round": {
        "label": "Escrow round",
        "blurb": "Open → fund → dual-approve → release 0.1 MN2",
    },
    "pack_buy": {
        "label": "Buy pack",
        "blurb": "Ensure offers then buy the cheapest pack",
    },
    "battle_house": {
        "label": "House battle",
        "blurb": "Settle a 0.05 MN2 casino/house outcome",
    },
    "battle_duel": {
        "label": "Duel",
        "blurb": "Settle a PvP duel between two agents",
    },
    "passport_issue": {
        "label": "Issue passport",
        "blurb": "Mint an agent passport identity card",
    },
    "relay_ping": {
        "label": "Relay ping",
        "blurb": "Register relay client + post a paid event",
    },
    "cron_due": {
        "label": "Run cron due",
        "blurb": "Fire every due scheduler job",
    },
    "treasury_quote": {
        "label": "Treasury quote",
        "blurb": "Quote a 1.0 MN2 treasury split",
    },
    "watchtower_case": {
        "label": "Watchtower case",
        "blurb": "Register watcher + open a dispute case",
    },
    "fee_quote": {
        "label": "Fee quote",
        "blurb": "Quote protocol fee on 1.0 MN2",
    },
    "wallet_probe": {
        "label": "Wallet probe",
        "blurb": "Probe MN2 RPC / wallet balance",
    },
    "tip": {
        "label": "Tip 0.05",
        "blurb": "Money-machine tip into the house",
    },
    "machine_buy": {
        "label": "Money-machine buy",
        "blurb": "Ensure offers + buy starter pack",
    },
    "hands_basic": {
        "label": "Buy Hands Basic",
        "blurb": "Paid upgrade unlock for limbs",
    },
}


class Playbook:
    def __init__(self, tools: Any) -> None:
        self.tools = tools

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "plays": [
                {"id": pid, "label": meta["label"], "blurb": meta["blurb"]}
                for pid, meta in PLAYS.items()
            ],
            "note": "One-tap usable loops for every limb menu mechanic.",
        }

    def run(
        self,
        action: str,
        *,
        player_id: str = "player",
        pay_address: str = "",
    ) -> dict[str, Any]:
        act = (action or "").strip().lower()
        if act in ("", "list", "catalog"):
            return self.catalog()
        if act == "tour":
            return self.run_tour(player_id=player_id, pay_address=pay_address)
        fn = getattr(self, f"_play_{act}", None)
        if not callable(fn):
            raise ValueError(f"play_not_found:{act}")
        out = fn(
            player_id=(player_id or "player").strip() or "player",
            pay_address=(pay_address or "").strip(),
        )
        if isinstance(out, dict):
            out.setdefault("ok", True)
            out.setdefault("play", act)
        return out

    def run_tour(self, *, player_id: str = "player", pay_address: str = "") -> dict[str, Any]:
        """Safe money-loop tour (skips wallet/RPC-heavy buy when it fails)."""
        order = (
            "fee_quote",
            "treasury_quote",
            "mission_earn",
            "escrow_round",
            "battle_house",
            "passport_issue",
            "relay_ping",
            "cron_due",
            "watchtower_case",
            "tip",
        )
        results: list[dict[str, Any]] = []
        for name in order:
            try:
                results.append(self.run(name, player_id=player_id, pay_address=pay_address))
            except Exception as exc:  # noqa: BLE001
                results.append({"ok": False, "play": name, "error": str(exc)[:200]})
        ok_n = sum(1 for r in results if r.get("ok"))
        return {"ok": ok_n > 0, "play": "tour", "ran": len(results), "ok_count": ok_n, "results": results}

    def _resolve_pay_address(self, *, player_id: str, pay_address: str = "") -> str:
        addr = (pay_address or "").strip()
        if addr:
            return addr
        # Prefer a fresh daemon wallet address so on-chain mission/escrow payouts land.
        try:
            created = self.tools.wallet.new_address(label=f"play:{player_id}"[:32])
            addr = str((created or {}).get("address") or "").strip()
            if addr:
                return addr
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _play_fee_quote(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        return {"ok": True, "play": "fee_quote", "result": self.tools.apply_fee(1.0, kind="economic")}

    def _play_wallet_probe(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        return {"ok": True, "play": "wallet_probe", "result": self.tools.wallet.probe()}

    def _play_treasury_quote(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        return {"ok": True, "play": "treasury_quote", "result": self.tools.treasury.quote(1.0, kind="fee")}

    def _play_cron_due(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        return {"ok": True, "play": "cron_due", "result": self.tools.scheduler.run_due()}

    def _play_tip(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        return {
            "ok": True,
            "play": "tip",
            "result": self.tools.machine.tip(amount_mn2=0.05, from_user=player_id, note="playbook tip"),
        }

    def _play_machine_buy(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        return self._play_pack_buy(player_id=player_id)

    def _play_pack_buy(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        ensure = self.tools.machine.ensure_offers()
        packs = self.tools.packs.list_packs().get("packs") or []
        if not packs:
            raise ValueError("no_packs_available")
        pack = min(packs, key=lambda p: float(p.get("price_mn2") or 1e9))
        sale = self.tools.packs.buy(str(pack.get("pack_id") or ""), buyer_id=player_id)
        try:
            sale_row = sale.get("sale") or {}
            self.tools.machine.record_pack_sale(
                price_mn2=float(sale_row.get("price_mn2") or pack.get("price_mn2") or 0)
            )
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "play": "pack_buy", "ensure": ensure, "pack": pack, "sale": sale}

    def _play_hands_basic(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        try:
            result = self.tools.upgrades.purchase("hands_basic", buyer_id=player_id)
        except ValueError as exc:
            if "already_owned" in str(exc):
                return {"ok": True, "play": "hands_basic", "already": True}
            raise
        return {"ok": True, "play": "hands_basic", "result": result}

    def _play_mission_earn(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        board = self.tools.missions.list_board()
        missions = board.get("missions") or []
        mid = "welcome_mesh"
        addr = self._resolve_pay_address(player_id=player_id, pay_address=pay_address)
        if not addr and str(getattr(self.tools.missions, "pay_mode", "ledger")) == "onchain":
            raise ValueError("pay_address_required_for_onchain_mission")
        if not any(str(m.get("mission_id") or "") == mid for m in missions):
            if missions:
                mid = str(missions[0].get("mission_id") or mid)
        try:
            claimed = self.tools.missions.claim(mid, agent_id=player_id, pay_address=addr)
        except ValueError as exc:
            if "already_claimed" not in str(exc):
                raise
            # Finish existing open assignment for this agent/mission.
            asgs = self.tools.missions.list_assignments(agent_id=player_id).get("assignments") or []
            open_asg = next(
                (
                    a
                    for a in asgs
                    if a.get("mission_id") == mid and a.get("status") in ("claimed", "submitted")
                ),
                None,
            )
            if not open_asg:
                # Pick any other open mission.
                for m in missions:
                    cand = str(m.get("mission_id") or "")
                    if not cand or cand == mid:
                        continue
                    try:
                        claimed = self.tools.missions.claim(cand, agent_id=player_id, pay_address=addr)
                        mid = cand
                        break
                    except ValueError:
                        continue
                else:
                    raise ValueError("no_open_mission_for_player") from exc
            else:
                claimed = {"ok": True, "assignment": open_asg, "reused": True}
        asg = (claimed.get("assignment") or {}).get("assignment_id")
        if not asg:
            raise ValueError("mission_claim_failed")
        proof = f"demo_proof_{uuid.uuid4().hex[:10]}"
        if (claimed.get("assignment") or {}).get("status") != "submitted":
            submitted = self.tools.missions.submit(asg, proof=proof, note="playbook auto-proof")
        else:
            submitted = claimed
        approved = self.tools.missions.approve(asg, reviewer_id="playbook")
        return {
            "ok": True,
            "play": "mission_earn",
            "mission_id": mid,
            "claim": claimed,
            "submit": submitted,
            "approve": approved,
        }

    def _play_escrow_round(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        buyer = player_id
        agent = f"agent_{player_id[-6:]}" if len(player_id) > 4 else "agent_demo"
        if agent == buyer:
            agent = "agent_demo"
        addr = self._resolve_pay_address(player_id=player_id, pay_address=pay_address)
        agent_addr = ""
        try:
            agent_addr = str(
                (self.tools.wallet.new_address(label=f"escrow-agent:{agent}"[:32]) or {}).get("address") or ""
            ).strip()
        except Exception:  # noqa: BLE001
            agent_addr = addr
        opened = self.tools.escrow.open(
            buyer_id=buyer,
            agent_id=agent,
            amount_mn2=0.1,
            buyer_address=addr,
            agent_address=agent_addr or addr,
            title="Playbook escrow",
            memo="one-tap escrow round",
        )
        eid = (opened.get("escrow") or opened).get("escrow_id")
        if not eid:
            raise ValueError("escrow_open_failed")
        funded = self.tools.escrow.fund(eid, self_fund=True)
        a_buyer = self.tools.escrow.approve(eid, party="buyer", action="release")
        a_agent = self.tools.escrow.approve(eid, party="agent", action="release")
        released = self.tools.escrow.release(eid)
        return {
            "ok": True,
            "play": "escrow_round",
            "escrow_id": eid,
            "open": opened,
            "fund": funded,
            "approve_buyer": a_buyer,
            "approve_agent": a_agent,
            "release": released,
        }

    def _play_battle_house(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        # Alternate win/loss by second parity for variety.
        win = int(time.time()) % 2 == 0
        return {
            "ok": True,
            "play": "battle_house",
            "result": self.tools.battle.settle_house(
                player_id=player_id,
                game="battle_outcome",
                bet_mn2=0.05,
                outcome="win" if win else "loss",
                payout_mn2=0.09 if win else 0.0,
                details={"source": "playbook"},
            ),
        }

    def _play_battle_duel(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        opp = "rival_demo"
        return {
            "ok": True,
            "play": "battle_duel",
            "result": self.tools.battle.settle_duel(
                player_id=player_id,
                opponent_id=opp,
                bet_mn2=0.05,
                winner_id=player_id,
                game="duel",
                details={"source": "playbook"},
            ),
        }

    def _play_passport_issue(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        addr = self._resolve_pay_address(player_id=player_id, pay_address=pay_address)
        try:
            issued = self.tools.passport.issue(
                agent_id=player_id,
                mn2_address=addr,
                display_name=player_id,
                bio="playbook passport",
                allocate_address=not bool(addr),
            )
        except ValueError as exc:
            if "passport_already_active" in str(exc):
                found = self.tools.passport.lookup(agent_id=player_id)
                return {"ok": True, "play": "passport_issue", "already": True, "result": found}
            raise
        return {"ok": True, "play": "passport_issue", "result": issued}

    def _play_relay_ping(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        secret = secrets.token_urlsafe(12)
        cid = f"rcl_{uuid.uuid4().hex[:8]}"
        reg = self.tools.relay.register_client(
            name=f"play_{player_id}",
            client_id=cid,
            secret=secret,
            note="playbook",
        )
        quote = self.tools.relay.quote_bandwidth(events=1, payload={"hello": "playbook"})
        post = self.tools.relay.post(
            client_id=cid,
            secret=secret,
            limb="mesh",
            kind="relay",
            from_agent=player_id,
            to_agent="operator",
            note="playbook ping",
            payload={"ts": time.time(), "player": player_id},
        )
        return {"ok": True, "play": "relay_ping", "register": reg, "quote": quote, "post": post}

    def _play_watchtower_case(self, *, player_id: str, pay_address: str = "") -> dict[str, Any]:
        wid = f"wt_{uuid.uuid4().hex[:8]}"
        watcher = self.tools.watchtower.register_watcher(
            watcher_id=wid,
            name=f"watcher_{player_id}",
            pay_address="",
        )
        case = self.tools.watchtower.open_case(
            subject_kind="escrow",
            subject_id=f"demo_{uuid.uuid4().hex[:8]}",
            opener_id=player_id,
            reason="playbook demo dispute",
        )
        return {"ok": True, "play": "watchtower_case", "watcher": watcher, "case": case}
