"""Battle / casino outcome bridge — settle skill-game results as limb contracts.

Routes:
  - mesh  — player vs opponent (duels / PvP bets) as service settlements
  - sinks — house games (slots, battle_outcome, etc.) as sink_terms volume
  - auto  — mesh when opponent_id set, else sinks
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable

from mn2_limb_daemon.tools.store import JsonStore

FeeFn = Callable[[float, str], dict[str, Any]]
ALLOWED_OUTCOMES = frozenset({"win", "loss", "push", "jackpot", "payout", "draw", "forfeit"})
ALLOWED_ROUTES = frozenset({"auto", "mesh", "sinks"})


class BattleBridge:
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
        if "outcomes" not in data:
            self.store.update({"outcomes": [], "by_bet": {}, "stats": {}})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.default_route = str(settings.get("default_route") or "auto").strip().lower() or "auto"
        if self.default_route not in ALLOWED_ROUTES:
            self.default_route = "auto"
        self.house_id = str(settings.get("house_id") or "casino_house").strip() or "casino_house"
        self.min_bet_mn2 = float(settings.get("min_bet_mn2") or 0.0)
        self.pay_mode = str(settings.get("pay_mode") or "ledger").strip().lower() or "ledger"
        self.forward_to_limbs = bool(settings.get("forward_to_limbs", True))

    def bind_fee_fn(self, fee_fn: FeeFn | None) -> None:
        self.fee_fn = fee_fn

    def status(self) -> dict[str, Any]:
        data = self.store.get()
        rows = list(data.get("outcomes") or [])
        stats = dict(data.get("stats") or {})
        return {
            "enabled": self.enabled,
            "outcomes": len(rows),
            "mesh": int(stats.get("mesh") or 0),
            "sinks": int(stats.get("sinks") or 0),
            "volume_mn2": float(stats.get("volume_mn2") or 0),
            "default_route": self.default_route,
            "house_id": self.house_id,
            "note": "Skill-game outcomes → mesh (duels) or sink_terms (house) contracts.",
        }

    def list_outcomes(
        self,
        *,
        player_id: str = "",
        game: str = "",
        route: str = "",
        limit: int = 100,
    ) -> dict[str, Any]:
        rows = list(self.store.get().get("outcomes") or [])
        if player_id:
            pid = player_id.strip()
            rows = [r for r in rows if r.get("player_id") == pid or r.get("opponent_id") == pid]
        if game:
            g = game.strip().lower()
            rows = [r for r in rows if str(r.get("game") or "").lower() == g]
        if route:
            rt = route.strip().lower()
            rows = [r for r in rows if r.get("route") == rt]
        return {"ok": True, "outcomes": rows[: max(1, min(500, int(limit)))], **self.status()}

    def get(self, outcome_id: str) -> dict[str, Any] | None:
        oid = (outcome_id or "").strip()
        for row in self.store.get().get("outcomes") or []:
            if row.get("outcome_id") == oid:
                return row
        return None

    def _resolve_route(self, route: str, opponent_id: str) -> str:
        rt = (route or self.default_route or "auto").strip().lower() or "auto"
        if rt not in ALLOWED_ROUTES:
            raise ValueError(f"route_not_allowed:{rt}")
        if rt == "auto":
            return "mesh" if (opponent_id or "").strip() else "sinks"
        return rt

    def settle(
        self,
        *,
        player_id: str,
        game: str,
        bet_mn2: float,
        outcome: str,
        payout_mn2: float = 0.0,
        opponent_id: str = "",
        route: str = "auto",
        bet_id: str = "",
        details: dict[str, Any] | None = None,
        txid: str = "",
        currency: str = "mn2",
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("battle_bridge_disabled")
        pid = (player_id or "").strip()
        if not pid:
            raise ValueError("player_id_required")
        game_n = (game or "").strip() or "unknown"
        out = (outcome or "").strip().lower() or "loss"
        if out not in ALLOWED_OUTCOMES:
            raise ValueError(f"outcome_not_allowed:{out}")
        bet = round(max(0.0, float(bet_mn2 or 0)), 8)
        if bet < self.min_bet_mn2:
            raise ValueError(f"bet_below_minimum:{bet}<{self.min_bet_mn2}")
        if bet <= 0:
            raise ValueError("bet_mn2_required")
        payout = round(max(0.0, float(payout_mn2 or 0)), 8)
        net = round(payout - bet, 8)
        opp = (opponent_id or "").strip()
        resolved = self._resolve_route(route, opp)
        if resolved == "mesh" and not opp:
            raise ValueError("opponent_id_required_for_mesh")
        if resolved == "mesh" and opp == pid:
            raise ValueError("wash_or_self_transfer_forbidden")

        bid = (bet_id or "").strip()
        if bid:
            mapped = (self.store.get().get("by_bet") or {}).get(bid)
            if mapped:
                existing = self.get(str(mapped))
                if existing:
                    return {"ok": True, "outcome": existing, "deduped": True}

        fee = {"fee_mn2": 0.0, "net_mn2": bet, "waived": True, "kind": "battle_outcome"}
        if self.fee_fn is not None:
            fee = self.fee_fn(bet, "battle_outcome")

        now = time.time()
        outcome_id = f"bout_{uuid.uuid4().hex[:12]}"
        settle_txid = (txid or "").strip() or f"ledger:battle:{outcome_id}"
        house_take = round(max(0.0, bet - payout), 8) if resolved == "sinks" else 0.0

        if resolved == "mesh":
            from_agent = pid
            to_agent = opp
            contract_kind = "service"
            limb = "mesh"
            amount = bet
            terms = {
                "source": "battle_bridge",
                "game": game_n,
                "outcome": out,
                "payout_mn2": payout,
                "net_mn2": net,
                "bet_id": bid or None,
            }
        else:
            from_agent = pid
            to_agent = self.house_id
            contract_kind = "sink_terms"
            limb = "sinks"
            # House volume: bet stake; house_take is the retained edge on losses.
            amount = bet
            terms = {
                "source": "casino",
                "sku": f"battle:{game_n}",
                "game": game_n,
                "outcome": out,
                "payout_mn2": payout,
                "net_mn2": net,
                "house_take_mn2": house_take,
                "bet_id": bid or None,
            }

        row = {
            "outcome_id": outcome_id,
            "player_id": pid,
            "opponent_id": opp or None,
            "game": game_n,
            "currency": (currency or "mn2").strip().lower() or "mn2",
            "bet_mn2": bet,
            "payout_mn2": payout,
            "net_mn2": net,
            "house_take_mn2": house_take,
            "result": out,
            "route": resolved,
            "limb": limb,
            "contract_kind": contract_kind,
            "bet_id": bid or None,
            "details": dict(details or {}),
            "fee": fee,
            "txid": settle_txid,
            "from_agent": from_agent,
            "to_agent": to_agent,
            "amount_mn2": amount,
            "terms": terms,
            "settled_at": now,
        }

        def _mut(data: dict[str, Any]) -> None:
            outcomes = list(data.get("outcomes") or [])
            outcomes.insert(0, row)
            data["outcomes"] = outcomes[:2000]
            if bid:
                by_bet = dict(data.get("by_bet") or {})
                by_bet[bid] = outcome_id
                data["by_bet"] = by_bet
            stats = dict(data.get("stats") or {})
            stats[resolved] = int(stats.get(resolved) or 0) + 1
            stats["volume_mn2"] = round(float(stats.get("volume_mn2") or 0) + bet, 8)
            data["stats"] = stats

        self.store.mutate(_mut)
        return {
            "ok": True,
            "outcome": row,
            "deduped": False,
            "forward": {
                "route": resolved,
                "limb": limb,
                "kind": "battle" if resolved == "mesh" else "casino_buyin",
                "amount_mn2": amount,
                "from_agent": from_agent,
                "to_agent": to_agent,
                "txid": settle_txid,
                "note": f"battle:{game_n}:{out}",
                "sink_source": "casino" if resolved == "sinks" else None,
                "sku": f"battle:{game_n}" if resolved == "sinks" else None,
                "mesh_service": f"battle:{game_n}" if resolved == "mesh" else None,
            },
        }

    def settle_duel(
        self,
        *,
        player_id: str,
        opponent_id: str,
        bet_mn2: float,
        winner_id: str,
        game: str = "duel",
        bet_id: str = "",
        details: dict[str, Any] | None = None,
        txid: str = "",
    ) -> dict[str, Any]:
        pid = (player_id or "").strip()
        oid = (opponent_id or "").strip()
        wid = (winner_id or "").strip()
        if not wid or wid not in (pid, oid):
            raise ValueError("winner_id_must_be_player_or_opponent")
        payout = float(bet_mn2) * 2.0 if wid == pid else 0.0
        outcome = "win" if wid == pid else "loss"
        return self.settle(
            player_id=pid,
            opponent_id=oid,
            game=game,
            bet_mn2=bet_mn2,
            outcome=outcome,
            payout_mn2=payout,
            route="mesh",
            bet_id=bet_id,
            details={**(details or {}), "winner_id": wid},
            txid=txid,
        )

    def settle_house(
        self,
        *,
        player_id: str,
        game: str,
        bet_mn2: float,
        outcome: str,
        payout_mn2: float = 0.0,
        bet_id: str = "",
        details: dict[str, Any] | None = None,
        txid: str = "",
    ) -> dict[str, Any]:
        return self.settle(
            player_id=player_id,
            game=game,
            bet_mn2=bet_mn2,
            outcome=outcome,
            payout_mn2=payout_mn2,
            route="sinks",
            bet_id=bet_id,
            details=details,
            txid=txid,
        )
