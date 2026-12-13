"""Per-account MN2 deposit addresses: the exchange hands out the caller's own address, and MN2 never uses
shared-address intent matching (the on-chain scanner credits by address -> user map)."""
import backend.services.exchange_multi_wallet_service as mw
import backend.services.mn2_wallet_service as w


def test_mn2_deposit_uses_per_user_address(monkeypatch):
    monkeypatch.setattr(w, "get_or_create_deposit_address",
                        lambda uid: {"success": True, "address": "addr-" + uid})
    a = mw.get_deposit_instructions("alice", "MN2")
    b = mw.get_deposit_instructions("bob", "MN2")
    assert a.get("rail") == "mn2_onchain" and b.get("rail") == "mn2_onchain"
    assert "addr-alice" in str(a) and "addr-bob" in str(b) and "addr-alice" not in str(b)


def test_mn2_has_no_intent_or_txid_claim():
    assert mw.create_deposit_intent("alice", "MN2", 5).get("error") == "mn2_uses_onchain_scanner"
    assert mw.confirm_deposit_txid("alice", "MN2", "abc").get("error") == "mn2_uses_onchain_scanner"


def test_address_map_resolves_owner(monkeypatch):
    monkeypatch.setattr(w, "_load_addresses", lambda: {"alice": "A1", "bob": {"primary": "B1", "addresses": ["B1", "B0"]}})
    m = w.get_address_to_user_map()
    assert m.get("A1") == "alice" and m.get("B1") == "bob"
