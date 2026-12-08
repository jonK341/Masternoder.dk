"""Live relay — register client, quote bandwidth, post with fee + rate limit."""

from __future__ import annotations

from copy import deepcopy

from mn2_limb_daemon.tools import ToolsCore
from mn2_limb_daemon.tools.relay import LiveRelay
from mn2_limb_daemon.tools.store import JsonStore


def test_register_quote_post_and_rate_limit(tmp_path):
    fees = []

    def fee_fn(amount: float, kind: str):
        q = {
            "ok": True,
            "fee_mn2": round(amount * 0.1, 8),
            "net_mn2": round(amount * 0.9, 8),
            "kind": kind,
            "waived": False,
        }
        fees.append(q)
        return q

    relay = LiveRelay(
        JsonStore(tmp_path / "relay.json"),
        {
            "enabled": True,
            "price_per_event_mn2": 0.01,
            "price_per_kb_mn2": 0.001,
            "max_posts_per_minute": 2,
            "require_secret": True,
            "operator_id": "ops",
        },
        fee_fn=fee_fn,
    )
    reg = relay.register_client(name="Remote A", client_id="rcl_a", secret="secret-secret-1")
    assert reg["ok"] is True
    assert reg["secret"] == "secret-secret-1"
    cid = reg["client"]["client_id"]

    quote = relay.quote_bandwidth(payload={"hello": "world" * 2000}, events=1)
    assert quote["gross_mn2"] > 0.01
    assert quote["fee"]["kind"] == "relay_bandwidth"

    posted = relay.post(
        client_id=cid,
        secret="secret-secret-1",
        limb="mesh",
        kind="service",
        amount_mn2=0.5,
        from_agent="remote_a",
        to_agent="ops",
        note="ping",
        payload={"msg": "hi"},
    )
    assert posted["ok"] is True
    assert posted["post"]["txid"].startswith("ledger:relay:")
    assert posted["forward"]["limb"] == "mesh"
    assert fees

    try:
        relay.post(client_id=cid, secret="wrong", limb="mesh", from_agent="a", to_agent="b")
        assert False, "expected bad secret"
    except ValueError as exc:
        assert "invalid_client_secret" in str(exc)

    relay.post(
        client_id=cid,
        secret="secret-secret-1",
        limb="place",
        kind="job",
        from_agent="remote_a",
        to_agent="ops",
    )
    try:
        relay.post(
            client_id=cid,
            secret="secret-secret-1",
            limb="mesh",
            from_agent="remote_a",
            to_agent="ops",
        )
        assert False, "expected rate limit"
    except ValueError as exc:
        assert "relay_rate_limited" in str(exc)

    clients = relay.list_clients()
    assert clients["clients"][0]["posts"] == 2
    assert "secret_hash" not in clients["clients"][0]


def test_tools_core_and_api_relay(tmp_path):
    from mn2_limb_daemon.head.config import DEFAULT_CONFIG
    from mn2_limb_daemon.head.controller import ControllerApp
    from mn2_limb_daemon.head import tools_api

    cfg = {
        "mn2_rpc_url": "http://127.0.0.1:9332",
        "tools": {
            "fee": {"enabled": True, "fee_bps": 100, "min_fee_mn2": 0.0001},
            "relay": {
                "enabled": True,
                "price_per_event_mn2": 0.002,
                "max_posts_per_minute": 50,
                "require_secret": True,
            },
            "rate_limit": {"enabled": True, "max_per_minute": 100},
        },
    }
    core = ToolsCore(tmp_path / "tools", cfg)
    assert any(t["id"] == "live_relay" for t in core.catalog()["installed"])
    assert core.catalog()["relay"]["enabled"] is True

    app_cfg = deepcopy(DEFAULT_CONFIG)
    app_cfg["bind_host"] = "127.0.0.1"
    app_cfg["bind_port"] = 18781
    app_cfg["auto_tick"] = False
    app_cfg["persist_events"] = False
    app_cfg["limbs"] = {
        name: {"enabled": False, "mode": "dry_run", "data_dir": str(tmp_path), "auto_progress": False}
        for name in ("place", "mesh", "reputation", "referral", "sinks")
    }
    app = ControllerApp(app_cfg)
    app.tools = ToolsCore(tmp_path / "tools_api", cfg)

    code, reg = tools_api.handle_post(
        app,
        "/api/tools/relay/register",
        {"name": "API Head", "client_id": "rcl_api", "secret": "api-secret-12"},
    )
    assert code == 200
    assert reg["ok"] is True

    code, posted = tools_api.handle_post(
        app,
        "/api/tools/relay/post",
        {
            "client_id": "rcl_api",
            "secret": "api-secret-12",
            "limb": "mesh",
            "kind": "service",
            "from_agent": "api_remote",
            "to_agent": "operator",
            "amount_mn2": 0.05,
            "payload": {"ok": True},
        },
    )
    assert code == 200
    assert posted["ok"] is True
    assert posted.get("forwarded") is True
    assert app.state.summary()["real_event_count"] >= 1

    code, status = tools_api.handle_get(app, "/api/tools/relay")
    assert code == 200
    assert status["posts"] >= 1
