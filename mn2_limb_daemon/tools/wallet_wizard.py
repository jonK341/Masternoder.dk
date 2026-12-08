"""Wallet wizard — probe MN2 RPC and allocate addresses for first-run setups."""

from __future__ import annotations

from typing import Any

from mn2_limb_daemon.rpc.client import Mn2RpcClient, RpcError


class WalletWizard:
    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self.configure(settings or {})

    def configure(self, settings: dict[str, Any]) -> None:
        self.enabled = bool(settings.get("enabled", True))
        self.rpc_url = str(settings.get("rpc_url") or "http://127.0.0.1:9332").strip()
        self.rpc_user = str(settings.get("rpc_user") or "").strip()
        self.rpc_password = str(settings.get("rpc_password") or "").strip()

    def _client(self) -> Mn2RpcClient:
        return Mn2RpcClient(
            url=self.rpc_url,
            user=self.rpc_user,
            password=self.rpc_password,
            timeout_sec=8,
        )

    def probe(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "error": "wallet_wizard_disabled"}
        try:
            client = self._client()
            ping = client.ping()
            balance = client.getbalance()
            return {
                "ok": True,
                "rpc_ok": True,
                "blockcount": ping.get("blockcount"),
                "wallet_balance": balance,
                "rpc_url": self.rpc_url,
            }
        except (RpcError, OSError, Exception) as exc:  # noqa: BLE001
            return {
                "ok": False,
                "rpc_ok": False,
                "error": str(exc),
                "rpc_url": self.rpc_url,
            }

    def new_address(self, *, label: str = "") -> dict[str, Any]:
        if not self.enabled:
            raise ValueError("wallet_wizard_disabled")
        client = self._client()
        addr = client.getnewaddress()
        return {
            "ok": True,
            "address": addr,
            "label": (label or "").strip() or None,
            "rpc_url": self.rpc_url,
        }

    def status(self) -> dict[str, Any]:
        probe = self.probe()
        return {
            "enabled": self.enabled,
            "rpc_url": self.rpc_url,
            "rpc_ok": bool(probe.get("rpc_ok")),
            "blockcount": probe.get("blockcount"),
            "wallet_balance": probe.get("wallet_balance"),
            "error": probe.get("error"),
        }
