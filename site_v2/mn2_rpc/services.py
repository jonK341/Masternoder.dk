from mn2_rpc.client import RPCError, call


def _integer(value):
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result >= 0 else None


def _masternode_total(value):
    if isinstance(value, dict):
        for key in ("total", "enabled", "count"):
            result = _integer(value.get(key))
            if result is not None:
                return result
        return None
    return _integer(value)


def get_network_stats():
    """Return display-safe local chain stats without preventing the site from loading."""
    blockchain = None
    masternodes = None
    try:
        result = call("getblockchaininfo")
        if isinstance(result, dict):
            blockchain = result
    except RPCError:
        pass
    try:
        masternodes = _masternode_total(call("getmasternodecount"))
    except RPCError:
        pass

    height = _integer((blockchain or {}).get("blocks"))
    difficulty = (blockchain or {}).get("difficulty")
    try:
        difficulty = float(difficulty) if difficulty is not None else None
        if difficulty is not None and (difficulty < 0 or difficulty == float("inf") or difficulty != difficulty):
            difficulty = None
    except (TypeError, ValueError, OverflowError):
        difficulty = None

    if blockchain:
        chain = str(blockchain.get("chain") or "Unknown")
        syncing = bool(blockchain.get("initialblockdownload"))
        status = "Syncing" if syncing else "Online"
    elif masternodes is not None:
        chain = "Unknown"
        syncing = False
        status = "Partially available"
    else:
        chain = "Unavailable"
        syncing = False
        status = "Offline"

    return {
        "available": bool(blockchain) or masternodes is not None,
        "status": status,
        "chain": chain,
        "block_height": height,
        "masternode_count": masternodes,
        "difficulty": difficulty,
    }
