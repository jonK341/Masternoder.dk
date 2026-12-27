import base64
import http.client
import ipaddress
import json
import os
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any


READ_ONLY_METHODS = frozenset(
    {
        "getblockchaininfo",
        "getmasternodecount",
        "getreceivedbyaddress",
        "validateaddress",
    }
)
WALLET_ADDRESS_METHODS = frozenset({"getnewaddress"})


class RPCError(RuntimeError):
    pass


class RPCConfigurationError(RPCError):
    pass


class RPCUnavailable(RPCError):
    pass


def _rpc_config():
    host = os.environ.get("RPC_HOST", "127.0.0.1").strip()
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise RPCConfigurationError("RPC_HOST must be a loopback IP address") from exc
    if not address.is_loopback:
        raise RPCConfigurationError("MN2 RPC is restricted to loopback addresses")

    try:
        port = int(os.environ.get("RPC_PORT", "17645"))
        timeout = float(os.environ.get("RPC_TIMEOUT", "1.0"))
    except (TypeError, ValueError) as exc:
        raise RPCConfigurationError("RPC_PORT and RPC_TIMEOUT must be numeric") from exc
    if not 1 <= port <= 65535:
        raise RPCConfigurationError("RPC_PORT must be between 1 and 65535")
    if not 0.1 <= timeout <= 5.0:
        raise RPCConfigurationError("RPC_TIMEOUT must be between 0.1 and 5 seconds")

    user = os.environ.get("RPC_USER", "").strip()
    password = os.environ.get("RPC_PASSWORD", "")
    if not user or not password:
        raise RPCConfigurationError("RPC_USER and RPC_PASSWORD must be configured")
    return host, port, timeout, user, password


def _json_body(payload):
    decimals = {}

    def decimal_as_number(value):
        if not value.is_finite():
            raise RPCConfigurationError("RPC amounts must be finite")
        marker = f"__MN2_DECIMAL_{secrets.token_hex(8)}__"
        decimals[marker] = format(value, "f")
        return marker

    body = json.dumps(payload, default=decimal_as_number)
    for marker, number in decimals.items():
        body = body.replace(json.dumps(marker), number)
    return body


def _rpc_call(method: str, params: list | None = None) -> Any:
    host, port, timeout, user, password = _rpc_config()
    request_id = secrets.token_hex(8)
    body = _json_body(
        {
            "jsonrpc": "1.0",
            "id": request_id,
            "method": method,
            "params": params or [],
        }
    )
    auth = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(
            "POST",
            "/",
            body=body,
            headers={
                "Authorization": f"Basic {auth}",
                "Content-Type": "application/json",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        response_body = response.read(1_048_577)
        if response.status != 200:
            raise RPCError(f"MN2 RPC returned HTTP {response.status}")
        if len(response_body) > 1_048_576:
            raise RPCError("MN2 RPC response exceeded the size limit")
        try:
            payload = json.loads(response_body, parse_float=Decimal)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RPCError("MN2 RPC returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("id") != request_id:
            raise RPCError("MN2 RPC returned an invalid response envelope")
        if payload.get("error"):
            error = payload["error"]
            if isinstance(error, dict):
                message = str(error.get("message") or "daemon rejected the RPC request")
            else:
                message = str(error)
            raise RPCError(f"MN2 RPC method failed: {message[:200]}")
        return payload.get("result")
    except (OSError, http.client.HTTPException, TimeoutError) as exc:
        raise RPCUnavailable("MN2 daemon is unreachable") from exc
    finally:
        connection.close()


def call(method: str, params: list | None = None) -> Any:
    """Call an explicitly allowlisted read-only RPC method."""
    if method not in READ_ONLY_METHODS:
        raise RPCConfigurationError("RPC method is not in the read-only allowlist")
    return _rpc_call(method, params)


def new_deposit_address(label: str) -> str:
    if not label or len(label) > 64:
        raise ValueError("A short deposit label is required")
    address = _rpc_call("getnewaddress", [label])
    if not isinstance(address, str) or not address:
        raise RPCError("MN2 RPC did not return a deposit address")
    if not validate_address(address):
        raise RPCError("MN2 RPC returned an invalid deposit address")
    return address


def validate_address(address: str) -> bool:
    result = call("validateaddress", [address])
    if not isinstance(result, dict) or not isinstance(result.get("isvalid"), bool):
        raise RPCError("MN2 RPC returned an invalid address-validation response")
    return result["isvalid"]


def received_by_address(address: str, min_confirmations: int) -> Decimal:
    if not address or not isinstance(min_confirmations, int) or min_confirmations < 0:
        raise ValueError("A valid address and nonnegative confirmation count are required")
    result = call("getreceivedbyaddress", [address, min_confirmations])
    try:
        amount = Decimal(str(result))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise RPCError("MN2 RPC returned an invalid received amount") from exc
    if not amount.is_finite() or amount < 0:
        raise RPCError("MN2 RPC returned an invalid received amount")
    return amount


def send_to_address(address: str, amount: Decimal, reference: str) -> str:
    from django.conf import settings

    if not settings.MN2_WITHDRAWALS_ENABLED:
        raise RPCConfigurationError("MN2 wallet withdrawals are disabled")
    try:
        amount = Decimal(str(amount))
        normalized_amount = amount.quantize(Decimal("0.00000001"))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Withdrawal amount must be a positive decimal") from exc
    if not amount.is_finite() or amount <= 0 or amount != normalized_amount:
        raise ValueError("Withdrawal amount must be positive with at most 8 decimal places")
    if not address or not reference or len(reference) > 64:
        raise ValueError("A valid address and short withdrawal reference are required")
    if not validate_address(address):
        raise RPCError("MN2 wallet address is invalid")
    txid = _rpc_call("sendtoaddress", [address, amount, reference, reference])
    if not isinstance(txid, str) or not txid:
        raise RPCError("MN2 RPC did not return a transaction ID")
    return txid
