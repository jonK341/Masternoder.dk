"""OAuth token default-on, wallet display name, password/username achievements, hard-delete ops."""
from datetime import datetime, timedelta, timezone

import pytest


def test_oauth_token_storage_defaults_on(monkeypatch):
    monkeypatch.delenv("SOCIAL_AUTH_STORE_TOKENS", raising=False)
    from backend.services.social_auth_service import oauth_token_storage_enabled
    assert oauth_token_storage_enabled() is True
    monkeypatch.setenv("SOCIAL_AUTH_STORE_TOKENS", "0")
    assert oauth_token_storage_enabled() is False
    monkeypatch.setenv("SOCIAL_AUTH_STORE_TOKENS", "false")
    assert oauth_token_storage_enabled() is False


def test_wallet_display_name_until_customized(monkeypatch, tmp_path):
    from backend.services import account_identity_service as ais
    from backend.services import user_engagement as ue

    store = {
        "user_id": "wallet_user_1",
        "username": "Player_abc",
        "preferences": {},
    }

    class FakeOnboarding:
        def get_user_profile(self, user_id):
            return dict(store) if user_id == store["user_id"] else None

        def update_user_profile(self, user_id, update_data):
            if user_id != store["user_id"]:
                return {"success": False, "error": "not found"}
            if "username" in update_data:
                store["username"] = update_data["username"]
            if "preferences" in update_data:
                store["preferences"] = dict(update_data["preferences"])
            return {"success": True, "profile": dict(store)}

    monkeypatch.setattr(ais, "resolve_wallet_address", lambda user_id: "MN2WalletAddrXYZ123")
    monkeypatch.setattr("backend.services.user_onboarding.user_onboarding", FakeOnboarding())
    monkeypatch.setattr(ue, "award_event_achievement", lambda uid, aid: {
        "success": True, "newly_unlocked": True, "achievement_id": aid
    })

    applied = ais.apply_wallet_as_display_name("wallet_user_1")
    assert applied.get("success")
    assert applied.get("display_name") == "MN2WalletAddrXYZ123"
    assert store["username"] == "MN2WalletAddrXYZ123"
    assert ais.is_username_customized("wallet_user_1") is False

    marked = ais.mark_username_customized("wallet_user_1", "CoolNoder")
    assert marked.get("success")
    assert store["username"] == "CoolNoder"
    assert ais.is_username_customized("wallet_user_1") is True
    assert (marked.get("achievement") or {}).get("achievement_id") == "username_changed"


def test_password_set_awards_achievement(monkeypatch):
    import backend.services.password_protection_service as pps

    monkeypatch.setattr(pps, "can_set_password", lambda user_id: True)
    monkeypatch.setattr(pps, "unlock_password_protection", lambda user_id: {"success": True})
    monkeypatch.setattr(pps, "_load_protection", lambda: {"users": {}, "reward_on_set": {}})
    saved = {}
    monkeypatch.setattr(pps, "_save_protection", lambda data: saved.update(data))
    monkeypatch.setattr(pps, "_hash_password", lambda p: f"hash:{p}")
    monkeypatch.setattr(
        "backend.services.user_engagement.award_event_achievement",
        lambda uid, aid: {"success": True, "newly_unlocked": True, "achievement_id": aid},
    )

    result = pps.set_password("pw_user_1", "secret12")
    assert result.get("success")
    ach = result.get("achievement") or {}
    assert ach.get("success")
    assert ach.get("achievement_id") == "password_set"


def test_hard_delete_ops_execute(monkeypatch, tmp_path):
    from backend.services import account_hard_delete_service as hds

    profiles = tmp_path / "logs" / "user_profiles"
    profiles.mkdir(parents=True)
    uid = "del_user_1"
    old = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
    store = {
        "user_id": uid,
        "username": uid,
        "preferences": {
            "account_deleted": True,
            "deleted_at": old,
            "profile_visibility": "private",
        },
    }
    (profiles / f"{uid}.json").write_text("{}", encoding="utf-8")

    class FakeOnboarding:
        base_dir = str(tmp_path)

        def get_user_profile(self, user_id):
            return dict(store) if user_id == uid else None

        def update_user_profile(self, user_id, update_data):
            if "username" in update_data:
                store["username"] = update_data["username"]
            if "preferences" in update_data:
                store["preferences"] = dict(update_data["preferences"])
            return {"success": True, "profile": dict(store)}

    monkeypatch.setattr(hds, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr("backend.services.user_onboarding.user_onboarding", FakeOnboarding())

    listed = hds.list_expired_soft_deletes(limit=50)
    assert listed.get("success")
    assert any(a.get("user_id") == uid for a in listed.get("accounts") or [])

    executed = hds.execute_hard_delete(user_ids=[uid], dry_run=False)
    assert executed.get("success")
    assert any(r.get("user_id") == uid for r in executed.get("purged") or [])
    assert store["preferences"].get("hard_delete_status") == "completed"


def test_backfill_wallet_display_names(monkeypatch, tmp_path):
    from backend.services import account_identity_service as ais

    profiles = tmp_path / "logs" / "user_profiles"
    profiles.mkdir(parents=True)
    uid = "bf_user_1"
    store = {"user_id": uid, "username": "Player_x", "preferences": {}}
    (profiles / f"{uid}.json").write_text("{}", encoding="utf-8")

    class FakeOnboarding:
        base_dir = str(tmp_path)

        def get_user_profile(self, user_id):
            return dict(store) if user_id == uid else None

        def update_user_profile(self, user_id, update_data):
            if "username" in update_data:
                store["username"] = update_data["username"]
            if "preferences" in update_data:
                store["preferences"] = dict(update_data["preferences"])
            return {"success": True, "profile": dict(store)}

    monkeypatch.setattr(ais, "_BASE", str(tmp_path))
    monkeypatch.setattr("backend.services.user_onboarding.user_onboarding", FakeOnboarding())
    monkeypatch.setattr(ais, "resolve_wallet_address", lambda user_id: "MN2BackfillAddr")

    result = ais.backfill_wallet_display_names(limit=10, dry_run=False)
    assert result.get("applied_count") == 1
    assert store["username"] == "MN2BackfillAddr"
