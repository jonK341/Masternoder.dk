"""
MN2 wallet service (Phase 2): per-user deposit addresses and in-app balance.
Uses mn2_rpc_client for getnewaddress; unified_points_db for mn2_balance.
See docs/MASTERNODER2_CRYPTO_INTEGRATION_EXPANDED.md Phase 2.
"""
import hashlib
import os
import json
import threading
from typing import Dict, Any, Optional, List

_ADDRESSES_LOCK = threading.Lock()
_ADDRESSES_FILENAME = "mn2_user_addresses.json"


def _data_dir() -> str:
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "data")


def _addresses_path() -> str:
    return os.path.join(_data_dir(), _ADDRESSES_FILENAME)


def _load_addresses() -> Dict[str, str]:
    path = _addresses_path()
    with _ADDRESSES_LOCK:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass
        return {}


def _save_addresses(addresses: Dict[str, str]) -> None:
    path = _addresses_path()
    try:
        os.makedirs(_data_dir(), exist_ok=True)
        with _ADDRESSES_LOCK:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(addresses, f, indent=2)
    except OSError as exc:
        raise OSError(
            f"Cannot write deposit address map at {path}: {exc}. "
            "Fix ownership/permissions so the app user (e.g. www-data) can write data/."
        ) from exc


def _address_validity(addr: str) -> Optional[bool]:
    """Ask the daemon whether `addr` is usable as one of OUR deposit addresses.

    Returns:
      - False when the daemon definitively says it's malformed (`isvalid: false`)
        OR well-formed but not owned by the current wallet (`ismine: false`) —
        deposits to a not-owned address are invisible/unrecoverable, so it must
        be regenerated.
      - True when the daemon confirms it's valid (and owned, when reported).
      - None when validation is unavailable (RPC error / daemon down / method
        unimplemented). Per the daemon-is-source-of-truth policy we must NOT
        treat an RPC outage as "invalid" — that would wrongly discard good
        addresses when the node is offline.
    """
    if not addr or not isinstance(addr, str):
        return False
    try:
        from backend.services.mn2_rpc_client import validateaddress
        r = validateaddress(addr.strip())
    except Exception:
        return None
    if r.get("error"):
        return None
    res = r.get("result")
    if not isinstance(res, dict) or "isvalid" not in res:
        return None
    if not res.get("isvalid"):
        return False
    # Well-formed. If the daemon reports ownership, require it to be ours.
    if "ismine" in res and res.get("ismine") is False:
        if not _wallet_info_ready():
            return None
        return False
    return True


def _wallet_info_ready() -> bool:
    """False when getwalletinfo is missing or the daemon cannot answer."""
    try:
        from backend.services.mn2_rpc_client import getwalletinfo
        info = getwalletinfo()
    except Exception:
        return False
    if not isinstance(info, dict) or info.get("error"):
        return False
    return isinstance(info.get("result"), dict)


_UNLOCK_MARKERS = (
    "wallet is locked",
    "wallet locked",
    "please enter the wallet passphrase",
    "walletpassphrase",
    "unlock needed",
    "wallet unlock",
)


def _rpc_needs_unlock(err: str) -> bool:
    text = (err or "").lower()
    return any(marker in text for marker in _UNLOCK_MARKERS)


def _extract_rpc_address(result: Any) -> Optional[str]:
    if isinstance(result, str):
        return result.strip() or None
    if isinstance(result, dict):
        for key in ("address", "addr"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _unlock_daemon_wallet_for_keys() -> Dict[str, Any]:
    """Full unlock (not staking-only) so getnewaddress can refill the keypool."""
    passphrase = (os.environ.get("MN2_WALLET_PASSPHRASE") or "").strip()
    if not passphrase:
        return {
            "success": False,
            "code": "wallet_unlock_needed",
            "error": "Wallet is locked. Set MN2_WALLET_PASSPHRASE so a new address can be created.",
        }
    from backend.services.mn2_rpc_client import walletpassphrase

    unlocked = walletpassphrase(passphrase, 120, False)
    if unlocked.get("error"):
        return {"success": False, "code": "wallet_unlock_failed", "error": unlocked["error"]}
    return {"success": True}


def generate_daemon_address(*, timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Create one receive address on the site daemon wallet.

    This is the only application path that calls RPC ``getnewaddress``.
    Deposit addresses, shop revenue labels, order payments, encoder orders,
    masternode collateral, hosting quotes, and the agent treasury all use it.
    """
    from backend.services.mn2_rpc_client import getnewaddress

    last_err = None
    code = "address_failed"
    tried_unlock = False
    for _ in range(3):
        try:
            rpc_result = getnewaddress(timeout_sec=timeout_sec)
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc),
                "code": "rpc_error",
                "deposit_address": None,
                "address": None,
            }
        if not isinstance(rpc_result, dict):
            last_err = "RPC getnewaddress returned an unexpected payload"
            code = "rpc_error"
            continue
        err = rpc_result.get("error")
        if err:
            last_err = str(err)
            code = rpc_result.get("code") or "rpc_error"
            if code == "rpc_unconfigured" or "rpc_unconfigured" in last_err.lower():
                return {
                    "success": False,
                    "error": last_err,
                    "code": "rpc_unconfigured",
                    "deposit_address": None,
                    "address": None,
                }
            if not tried_unlock and _rpc_needs_unlock(last_err):
                tried_unlock = True
                unlock = _unlock_daemon_wallet_for_keys()
                if not unlock.get("success"):
                    return {
                        "success": False,
                        "error": unlock.get("error"),
                        "code": unlock.get("code") or "wallet_unlock_needed",
                        "deposit_address": None,
                        "address": None,
                    }
                continue
            break
        addr = _extract_rpc_address(rpc_result.get("result"))
        if not addr:
            last_err = "RPC getnewaddress returned no address"
            code = "no_address"
            continue
        if _address_validity(addr) is False:
            last_err = "getnewaddress returned an address the daemon rejected"
            code = "address_rejected"
            continue
        return {"success": True, "deposit_address": addr, "address": addr, "code": None}
    return {
        "success": False,
        "error": last_err or "could not generate a valid address",
        "code": code,
        "deposit_address": None,
        "address": None,
    }


def _generate_valid_address(max_attempts: int = 3, *, timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    """Generate a fresh address via getnewaddress, skipping any the daemon rejects."""
    del max_attempts  # retries and unlock live in generate_daemon_address
    return generate_daemon_address(timeout_sec=timeout_sec)


def _wallet_mode() -> str:
    try:
        from backend.services.mn2_onchain_wallet import wallet_mode
        return wallet_mode()
    except Exception:
        return "ledger"


def _ledger_receive_id(user_id: str) -> str:
    """Deterministic site-local receive id when the daemon cannot mint a chain address.

    Hex digits include ``0``, so this never matches ``looks_like_chain_address``.
    On-chain deposits must not be sent here — it is an in-app ledger identity only.
    """
    digest = hashlib.sha256(f"mn2-ledger-receive:{user_id}".encode("utf-8")).hexdigest()
    return f"LGR{digest[:34]}"


def _assign_ledger_receive_address(user_id: str, addresses: Dict[str, Any]) -> Dict[str, Any]:
    """Persist a ledger-only receive id for the user and return the standard deposit payload."""
    uid = str(user_id).strip()
    addr = _ledger_receive_id(uid)
    addresses[uid] = {
        "primary": addr,
        "wallet_type": "ledger",
        "ledger_only": True,
        "addresses": [{
            "label": "primary",
            "address": addr,
            "type": "ledger",
            "active": True,
            "ledger_only": True,
        }],
    }
    _save_addresses(addresses)
    return {
        "success": True,
        "deposit_address": addr,
        "user_id": uid,
        "ledger_only": True,
        "code": "ledger_receive",
        "address_warning": (
            "In-app ledger receive id (daemon offline or unconfigured). "
            "Do not send on-chain MN2 here — use peer transfer or wait for wallet RPC."
        ),
    }


def _is_rpc_unavailable_error(err: Any) -> bool:
    text = str(err or "").lower()
    if not text:
        return False
    markers = (
        "rpc_unconfigured",
        "connection refused",
        "failed to establish",
        "timed out",
        "timeout",
        "unreachable",
        "name or service not known",
        "nodename nor servname",
        "network is unreachable",
        "http 401",
        "401",
        "403",
    )
    return any(m in text for m in markers)


def _is_ledger_only_entry(entry: Any, primary: Optional[str] = None) -> bool:
    addr = primary if primary is not None else _entry_primary(entry)
    if isinstance(entry, dict) and entry.get("ledger_only"):
        return True
    return str(addr or "").startswith("LGR")


def _is_ledger_only_address(addr: str) -> bool:
    text = str(addr or "").strip()
    return text.startswith("LGR")


def _promote_to_chain_address(
    user_id: str,
    addresses: Dict[str, Any],
    *,
    old_entry: Any = None,
) -> Optional[Dict[str, Any]]:
    """Try pool / getnewaddress and replace a ledger-only entry with a real chain address.

    Returns the success payload when upgraded, else None (caller keeps ledger id).
    """
    uid = str(user_id).strip()
    old_primary = _entry_primary(old_entry) if old_entry is not None else None

    while True:
        pool_key = _first_pool_key(addresses)
        if not pool_key:
            break
        addr = addresses.pop(pool_key)
        if _is_ledger_only_address(str(addr)):
            continue
        if _address_validity(addr) is False:
            continue
        new_addr = addr if isinstance(addr, str) else _entry_primary(addr)
        if not new_addr or _is_ledger_only_address(new_addr):
            continue
        return _store_chain_primary(uid, addresses, new_addr, old_primary=old_primary)

    gen = _generate_valid_address()
    if not gen.get("success"):
        return None
    new_addr = gen.get("deposit_address")
    if not new_addr or _is_ledger_only_address(str(new_addr)):
        return None
    return _store_chain_primary(uid, addresses, str(new_addr), old_primary=old_primary)


def _store_chain_primary(
    user_id: str,
    addresses: Dict[str, Any],
    new_addr: str,
    *,
    old_primary: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist a daemon deposit address and clear ledger_only flags."""
    uid = str(user_id).strip()
    rows: List[Dict[str, Any]] = []
    if old_primary and old_primary != new_addr:
        rows.append({
            "label": "ledger_legacy",
            "address": old_primary,
            "type": "ledger",
            "active": False,
            "ledger_only": True,
        })
    rows.append({
        "label": "primary",
        "address": new_addr,
        "type": "core",
        "active": True,
    })
    addresses[uid] = {
        "primary": new_addr,
        "wallet_type": "core",
        "ledger_only": False,
        "framed": True,
        "addresses": rows,
    }
    _save_addresses(addresses)
    return {
        "success": True,
        "deposit_address": new_addr,
        "user_id": uid,
        "ledger_only": False,
        "upgraded_from_ledger": bool(old_primary and str(old_primary).startswith("LGR")),
    }


def _first_pool_key(addresses: Dict[str, str]) -> Optional[str]:
    """Return the first pool_N key (smallest N) if any."""
    pool_keys = [k for k in addresses if isinstance(k, str) and k.startswith("pool_")]
    if not pool_keys:
        return None
    def num(s):
        try:
            return int(s.replace("pool_", ""))
        except ValueError:
            return 999999
    pool_keys.sort(key=num)
    return pool_keys[0]


def get_or_create_deposit_address(user_id: str, *, quick: bool = False) -> Dict[str, Any]:
    """
    Return the deposit address for the user. If none exists, use an existing pool address
    if available, else call RPC getnewaddress, store user_id -> address, and return it. Thread-safe.

    quick=True trusts a stored address without validateaddress (chrome / lag-sensitive paths).
    """
    if not (user_id or "").strip():
        return {"success": False, "error": "user_id required", "deposit_address": None}

    user_id = str(user_id).strip()
    addresses = _load_addresses()

    # Return the user's existing address, but self-heal if the daemon says it's
    # invalid (e.g. generated by a previous/different wallet). Only regenerate on
    # a *definitive* invalid; an RPC outage (None) must keep the existing address.
    if user_id in addresses:
        entry = addresses[user_id]
        existing = _entry_primary(entry)
        if existing and _is_ledger_only_entry(entry, existing) and not quick:
            # Daemon may have come online — upgrade LGR → real deposit address.
            upgraded = _promote_to_chain_address(user_id, addresses, old_entry=entry)
            if upgraded and upgraded.get("success"):
                return upgraded
        if quick and existing:
            payload = {
                "success": True,
                "deposit_address": existing,
                "user_id": user_id,
                "quick": True,
            }
            if _is_ledger_only_entry(entry, existing):
                payload.update({
                    "ledger_only": True,  # pragma: allowlist secret
                    "code": "ledger_receive",
                    "address_warning": (
                        "In-app ledger receive id. Do not send on-chain MN2 here — "
                        "request a new address when the wallet node is online."
                    ),
                })
            else:
                payload["ledger_only"] = False  # pragma: allowlist secret
            return payload
        validity = _address_validity(existing) if existing else False
        if existing and validity is not False:
            payload = {
                "success": True,
                "deposit_address": existing,
                "user_id": user_id,

                "ledger_only": False,

            }
            if validity is None and not _wallet_info_ready():
                payload["address_warning"] = (
                    "Wallet is not ready to confirm ownership; kept the existing deposit address."
                )
            return payload
        addresses.pop(user_id, None)

    # Use a pre-created pool address if available (reassign to this user),
    # skipping any pool entries the daemon rejects as invalid.

    try:
        while True:
            pool_key = _first_pool_key(addresses)
            if not pool_key:
                break
            pool_entry = addresses.pop(pool_key)
            addr = _entry_primary(pool_entry) if not isinstance(pool_entry, str) else pool_entry.strip()
            if not quick and (not addr or _address_validity(addr) is False):  # pragma: allowlist secret
                continue  # discard invalid pool address, try the next one
            if quick and not addr:
                continue
            addresses[user_id] = {
                "primary": addr,
                "wallet_type": "core",
                "ledger_only": False,
                "addresses": [{"label": "primary", "address": addr, "type": "core", "active": True}],
            }
            _save_addresses(addresses)
            return {"success": True, "deposit_address": addr, "user_id": user_id, "ledger_only": False}

        gen = _generate_valid_address()
        if not gen.get("success"):
            # Ledger mode (default shop/rewards path) must still give every user a
            # stable receive identity when the daemon is down or unconfigured.
            if _wallet_mode() == "ledger" and _is_rpc_unavailable_error(gen.get("error") or gen.get("code")):
                return _assign_ledger_receive_address(user_id, addresses)
            _save_addresses(addresses)
            return {
                "success": False,
                "error": gen.get("error"),
                "code": gen.get("code"),
                "deposit_address": None,
            }

        new_addr = gen["deposit_address"]
        addresses[user_id] = {
            "primary": new_addr,
            "wallet_type": "core",
            "ledger_only": False,
            "addresses": [{"label": "primary", "address": new_addr, "type": "core", "active": True}],
        }
        _save_addresses(addresses)
        return {"success": True, "deposit_address": new_addr, "user_id": user_id, "ledger_only": False}
    except OSError as exc:
        return {
            "success": False,
            "error": str(exc),
            "code": "address_store_unwritable",
            "deposit_address": None,
        }



def create_deposit_addresses(count: int) -> Dict[str, Any]:
    """
    Ask the daemon to create count new deposit addresses and store them as pool_1, pool_2, ...
    Returns created addresses. Thread-safe. Use for pre-creating addresses (e.g. ops endpoint).
    """
    count = max(1, min(int(count), 100))
    addresses = _load_addresses()
    existing_pool = [k for k in addresses if isinstance(k, str) and k.startswith("pool_")]
    next_n = 1
    if existing_pool:
        def num(s):
            try:
                return int(s.replace("pool_", ""))
            except ValueError:
                return 0
        next_n = max(num(k) for k in existing_pool) + 1
    created = []
    errors = []
    for i in range(count):
        generated = generate_daemon_address()
        if not generated.get("success"):
            errors.append(generated.get("error") or "RPC returned no address")
            break
        key = f"pool_{next_n + i}"
        addresses[key] = generated["deposit_address"]
        created.append({"user_id": key, "deposit_address": addresses[key]})
    if created:
        _save_addresses(addresses)
    return {
        "success": len(errors) == 0 and len(created) == count,
        "created": created,
        "count": len(created),
        "error": errors[0] if errors else None,
    }


def _entry_primary(entry: Any) -> Optional[str]:
    """Resolve primary address from legacy string or multi-address dict."""
    if isinstance(entry, str):
        return entry.strip() or None
    if isinstance(entry, dict):
        primary = (entry.get("primary") or "").strip()
        if primary:
            return primary
        addrs = entry.get("addresses")
        if isinstance(addrs, list) and addrs:
            first = addrs[0]
            if isinstance(first, dict):
                return (first.get("address") or "").strip() or None
            if isinstance(first, str):
                return first.strip() or None
    return None


def _all_addresses_for_entry(entry: Any) -> list:
    out = []
    if isinstance(entry, str) and entry.strip():
        out.append(entry.strip())
    elif isinstance(entry, dict):
        addrs = entry.get("addresses")
        if isinstance(addrs, list):
            for row in addrs:
                if isinstance(row, dict) and row.get("address"):
                    out.append(str(row["address"]).strip())
                elif isinstance(row, str) and row.strip():
                    out.append(row.strip())
        primary = (entry.get("primary") or "").strip()
        if primary and primary not in out:
            out.insert(0, primary)
    return [a for a in out if a]


def list_user_addresses(user_id: str) -> Dict[str, Any]:
    """Return all labeled deposit addresses for a user."""
    if not (user_id or "").strip():
        return {"success": False, "error": "user_id required"}
    uid = str(user_id).strip()
    addresses = _load_addresses()
    entry = addresses.get(uid)
    if not entry:
        created = get_or_create_deposit_address(uid)
        if not created.get("success"):
            return created
        entry = addresses.get(uid) or created.get("deposit_address")
    rows = []
    if isinstance(entry, dict) and isinstance(entry.get("addresses"), list):
        rows = [r for r in entry["addresses"] if isinstance(r, dict)]
    else:
        addr = _entry_primary(entry)
        if addr:
            rows = [{"label": "primary", "address": addr, "type": "core", "active": True}]
    return {"success": True, "user_id": uid, "addresses": rows, "wallet_type": (entry or {}).get("wallet_type") if isinstance(entry, dict) else "core"}


def refresh_deposit_address(user_id: str) -> Dict[str, Any]:
    """Rotate primary deposit address (Phase 2 multi-address).

    Always clears ``ledger_only`` when a real chain address is minted so the
    profile wallet stops warning users not to deposit on-chain.
    """
    if not (user_id or "").strip():
        return {"success": False, "error": "user_id required"}
    uid = str(user_id).strip()
    gen = _generate_valid_address()
    if not gen.get("success"):
        return gen
    new_addr = gen["deposit_address"]
    addresses = _load_addresses()
    entry = addresses.get(uid)
    old_primary = _entry_primary(entry)
    was_ledger = _is_ledger_only_entry(entry, old_primary)
    if isinstance(entry, dict):
        rows = entry.setdefault("addresses", [])
        if not isinstance(rows, list):
            rows = []
            entry["addresses"] = rows
        for row in rows:
            if isinstance(row, dict):
                row["active"] = False
        rows.append({
            "label": f"rotated_{len(rows)+1}",
            "address": new_addr,
            "type": "core",
            "active": True,
            "created_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
        })
        entry["primary"] = new_addr
        entry["wallet_type"] = "core"
        entry["ledger_only"] = False
        entry["framed"] = True
        addresses[uid] = entry
    else:
        addresses[uid] = {
            "primary": new_addr,
            "wallet_type": "core",
            "ledger_only": False,
            "framed": True,
            "addresses": [
                {"label": "legacy", "address": old_primary, "type": "ledger" if was_ledger else "core", "active": False, "ledger_only": was_ledger} if old_primary else None,
                {"label": "primary", "address": new_addr, "type": "core", "active": True},
            ],
        }
        addresses[uid]["addresses"] = [r for r in addresses[uid]["addresses"] if r]
    _save_addresses(addresses)
    return {
        "success": True,
        "user_id": uid,
        "deposit_address": new_addr,
        "ledger_only": False,
        "upgraded_from_ledger": was_ledger,
    }


def connect_external_wallet(user_id: str, address: str, wallet_type: str = "watch") -> Dict[str, Any]:
    """Register an external/watch address (extension/hardware stubs). Does not custody keys."""
    if not (user_id or "").strip():
        return {"success": False, "error": "user_id required"}
    addr = (address or "").strip()
    if not addr:
        return {"success": False, "error": "address required"}
    wtype = (wallet_type or "watch").strip().lower()
    if wtype not in ("watch", "extension", "hardware", "web"):
        return {"success": False, "error": "unsupported wallet_type"}
    validity = _address_validity(addr)
    if validity is False:
        return {"success": False, "error": "invalid_address"}
    uid = str(user_id).strip()
    addresses = _load_addresses()
    entry = addresses.get(uid)
    if not isinstance(entry, dict):
        primary = _entry_primary(entry)
        entry = {"primary": primary, "wallet_type": wtype, "addresses": []}
        if primary:
            entry["addresses"].append({"label": "primary", "address": primary, "type": "core", "active": True})
    entry["wallet_type"] = wtype
    entry.setdefault("addresses", []).append({"label": wtype, "address": addr, "type": wtype, "active": True, "external": True})
    addresses[uid] = entry
    _save_addresses(addresses)
    return {"success": True, "user_id": uid, "address": addr, "wallet_type": wtype}


def get_address_to_user_map(*, include_ledger: bool = False) -> Dict[str, str]:
    """Return dict address -> user_id for assigned deposit addresses.

    By default ledger-only ``LGR…`` ids are excluded (scanner must never credit them).
    Pass ``include_ledger=True`` for gift/transfer recipient resolution.
    """
    addresses = _load_addresses()
    out: Dict[str, str] = {}
    for uid, entry in addresses.items():
        if not uid or uid.startswith("pool_"):
            continue
        for addr in _all_addresses_for_entry(entry):
            if not include_ledger and _is_ledger_only_address(addr):
                continue
            out[addr] = uid
    try:
        from backend.services.agent_wallet_service import get_treasury
        treasury = get_treasury()
        taddr = (treasury.get("address") or "").strip()
        if taddr:
            out[taddr] = "@agent_treasury"
    except Exception:
        pass
    return out


def _coins_per_mn2() -> float:
    try:
        with open(os.path.join(_data_dir(), "mn2_config.json"), "r", encoding="utf-8") as handle:
            return float(json.load(handle).get("coins_per_mn2") or 100)
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return 100.0


def frame_user_mn2_wallet(user_id: str) -> Dict[str, Any]:
    """One deposit address per user, with that user's MN2 balance shown as coins.

    Creates the address through getnewaddress when the user has none. Extra
    labeled addresses stay on file but only the primary stays active.
    """
    uid = str(user_id or "").strip()
    if not uid:
        return {"success": False, "error": "user_id required", "deposit_address": None}

    addresses = _load_addresses()
    had_address = bool(_entry_primary(addresses.get(uid)))
    created = get_or_create_deposit_address(uid)
    if not created.get("success"):
        return {
            "success": False,
            "error": created.get("error") or "could not create address",
            "code": created.get("code"),
            "user_id": uid,
            "deposit_address": None,
        }

    addresses = _load_addresses()
    entry = addresses.get(uid)
    primary = _entry_primary(entry) or created.get("deposit_address")
    if isinstance(entry, dict):
        rows = entry.get("addresses")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    row["active"] = str(row.get("address") or "").strip() == primary
        entry["primary"] = primary
        entry["wallet_type"] = entry.get("wallet_type") or "core"
        entry["framed"] = True
        addresses[uid] = entry
        _save_addresses(addresses)
    elif isinstance(entry, str) and primary:
        addresses[uid] = {
            "primary": primary,
            "wallet_type": "core",
            "framed": True,
            "addresses": [{"label": "primary", "address": primary, "type": "core", "active": True}],
        }
        _save_addresses(addresses)

    bal = get_balance(uid)
    mn2 = float(bal.get("mn2_balance") or 0)
    rate = _coins_per_mn2()
    ledger_only = bool(
        created.get("ledger_only")
        or (isinstance(entry, dict) and entry.get("ledger_only"))
        or str(primary or "").startswith("LGR")
    )
    mode = _wallet_mode()
    payload = {
        "success": True,
        "user_id": uid,
        "deposit_address": primary,
        "created": not had_address,
        "framed": True,
        "wallet_count": 1,
        "mn2_balance": mn2,
        "coins_per_mn2": rate,
        "mn2_coins": int(round(mn2 * rate)),
        "ledger_only": ledger_only,
        "wallet_mode": mode,
        "upgraded_from_ledger": bool(created.get("upgraded_from_ledger")),
    }
    if created.get("address_warning"):
        payload["address_warning"] = created["address_warning"]
    elif ledger_only:
        payload["address_warning"] = (
            "In-app ledger wallet. Balance and peer transfers work without the chain daemon."
        )

    # Status badges / deposit UX addons for the profile wallet.
    try:
        from backend.services.mn2_rpc_client import _rpc_url, getblockcount
        url = (_rpc_url() or "").strip()
        if not url:
            payload["rpc_status"] = "unconfigured"
        else:
            probe = getblockcount(timeout_sec=3)
            payload["rpc_status"] = "up" if not probe.get("error") else "down"
            if probe.get("error"):
                payload["rpc_error"] = str(probe.get("error"))[:120]
            elif probe.get("result") is not None:
                payload["block_height"] = probe.get("result")
    except Exception:
        payload["rpc_status"] = "unknown"

    try:
        from backend.services.mn2_onchain_wallet import fee_payer_config
        fee = fee_payer_config()
        payload["fee_payer_configured"] = bool((fee.get("address") or "").strip())
    except Exception:
        payload["fee_payer_configured"] = False

    try:
        from backend.services.mn2_deposit_scanner import last_scanner_run, pending_deposits_for_user
        last = last_scanner_run()
        if last:
            payload["last_scan"] = {
                "end": last.get("end"),
                "credits_applied": last.get("credits_applied"),
                "txs_checked": last.get("txs_checked"),
                "error": last.get("error"),
            }
        if not ledger_only:
            payload["pending_deposits"] = pending_deposits_for_user(uid, limit=8)
        else:
            payload["pending_deposits"] = []
    except Exception:
        payload["pending_deposits"] = []

    return payload


def get_balance_fast(user_id: str) -> Dict[str, Any]:
    """File-first MN2 balance for first paint. Same number as get_balance (one resolution rule)."""
    if not (user_id or "").strip():
        return {"success": False, "error": "user_id required", "mn2_balance": 0}
    uid = str(user_id).strip()
    try:
        from backend.services.unified_points_database import unified_points_db

        balance = unified_points_db.get_money_balance(uid, "mn2_balance")
        return {"success": True, "mn2_balance": balance, "user_id": uid, "fast": True}
    except Exception as e:
        return {"success": False, "error": str(e), "mn2_balance": 0}


def get_balance(user_id: str) -> Dict[str, Any]:
    """Return the user's in-app MN2 balance from unified points (not chain balance).

    Resolved by UnifiedPointsDatabase.get_money_balance, the same rule get_all_points, the
    exchange wallet and every debit use: file key, legacy top-level key, SQL snapshot, 0.
    """
    if not (user_id or "").strip():
        return {"success": False, "error": "user_id required", "mn2_balance": 0}
    uid = str(user_id).strip()
    try:
        from backend.services.unified_points_database import unified_points_db

        return {"success": True, "mn2_balance": unified_points_db.get_money_balance(uid, "mn2_balance"), "user_id": uid}
    except Exception as e:
        return {"success": False, "error": str(e), "mn2_balance": 0}
