"""Minimal MasterNoder2 JSON-RPC client (urllib only)."""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
from typing import Any


class RpcError(RuntimeError):
    pass


# Wallet spends from different limb threads are serialised process-wide.
_WALLET_SEND_LOCK = threading.RLock()


class Mn2RpcClient:
    def __init__(
        self,
        url: str = "http://127.0.0.1:9332",
        user: str = "",
        password: str = "",
        timeout_sec: float = 15.0,
    ) -> None:
        self.url = (url or "").strip() or "http://127.0.0.1:9332"
        self.user = (user or "").strip()
        self.password = (password or "").strip()
        self.timeout_sec = max(1.0, float(timeout_sec))

    def call(self, method: str, params: list[Any] | None = None) -> Any:
        payload = {
            "jsonrpc": "1.0",
            "id": "mn2-limb",
            "method": method,
            "params": params or [],
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=data,
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        if self.user or self.password:
            token = base64.b64encode(f"{self.user}:{self.password}".encode("utf-8")).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RpcError(f"http_{exc.code}:{detail[:200]}") from exc
        except urllib.error.URLError as exc:
            raise RpcError(f"unreachable:{exc.reason}") from exc
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise RpcError("invalid_json_response") from exc
        if parsed.get("error"):
            err = parsed["error"]
            if isinstance(err, dict):
                raise RpcError(str(err.get("message") or err))
            raise RpcError(str(err))
        return parsed.get("result")

    def ping(self) -> dict[str, Any]:
        height = self.call("getblockcount")
        # A daemon that is still starting can answer getblockcount with -1 (or garbage);
        # report "not ready" so callers wait and retry instead of using wallet methods.
        if not isinstance(height, int) or isinstance(height, bool) or height < 0:
            raise RpcError("daemon_starting:block height not available")
        return {"ok": True, "blockcount": height}

    def getnewaddress(self) -> str:
        addr = self.call("getnewaddress")
        if not isinstance(addr, str) or not addr:
            raise RpcError("getnewaddress_failed")
        return addr

    def sendtoaddress(self, address: str, amount: float) -> str:
        with _WALLET_SEND_LOCK:
            txid = self.call("sendtoaddress", [address, float(amount)])
        if not isinstance(txid, str) or not txid:
            raise RpcError("sendtoaddress_failed")
        return txid

    def getreceivedbyaddress(self, address: str, minconf: int = 0) -> float:
        value = self.call("getreceivedbyaddress", [address, int(minconf)])
        return float(value or 0)

    def getbalance(self) -> float:
        return float(self.call("getbalance") or 0)

    def walletpassphrase(
        self,
        passphrase: str,
        timeout_sec: int = 60,
        *,
        staking_only: bool = False,
    ) -> Any:
        """Unlock wallet for sending. staking_only=False required for sendtoaddress."""
        return self.call(
            "walletpassphrase",
            [passphrase, int(timeout_sec), bool(staking_only)],
        )
