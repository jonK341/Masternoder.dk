"""Warmup guard in mn2_rpc_client: nothing but the getblockcount probe reaches a daemon that has not loaded the chain.

masternoder2d v1.3.1.0 answers RPC before startup finishes (getblockcount == -1, getinfo "Blockchain
information not yet available") and SEGVs in a bitcoin-httpworker thread on several chain/wallet handlers
in that window. These tests replay those startup responses without any real daemon.
"""
import json
import threading
import types
import time as real_time

import pytest

from backend.services import mn2_rpc_client as rpc


def _ok(result):
    return 200, json.dumps({"result": result, "error": None, "id": "mn2"})


class FakeDaemon:
    """Scriptable stand-in for _post_json_rpc; records every method that is 'sent'."""

    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()
        self.height = -1            # getblockcount answer; -1 = starting
        self.down = False           # connection refused / reset
        self.http_error = None      # (status, body) for every call
        self.real_result = {"blocks": 1116579}

    def __call__(self, url, payload, *, user="", password="", timeout_sec=30.0):
        with self.lock:
            self.calls.append(payload["method"])
        if self.down:
            return 0, "Connection refused"
        if self.http_error:
            return self.http_error
        if payload["method"] == "getblockcount":
            return _ok(self.height)
        return _ok(self.real_result)

    def real_calls(self):
        return [m for m in self.calls if m != "getblockcount"]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def daemon(monkeypatch):
    fake = FakeDaemon()
    clock = Clock()
    monkeypatch.setattr(rpc, "_post_json_rpc", fake)
    monkeypatch.setattr(rpc, "_rpc_url", lambda: "http://127.0.0.1:17645")
    monkeypatch.setattr(rpc, "_rpc_auth", lambda: ("u", "p"))
    monkeypatch.setattr(
        rpc, "time",
        types.SimpleNamespace(monotonic=clock.monotonic, perf_counter=real_time.perf_counter, time=real_time.time),
    )
    for k in ("MN2_RPC_WARMUP_GUARD", "MN2_RPC_READY_TTL", "MN2_RPC_NOT_READY_BACKOFF"):
        monkeypatch.delenv(k, raising=False)
    rpc.reset_daemon_readiness()
    fake.clock = clock
    yield fake
    rpc.reset_daemon_readiness()


@pytest.mark.parametrize("call", [
    lambda: rpc.getblockchaininfo(),
    lambda: rpc._call("getwalletinfo"),
    lambda: rpc.getbalance(),
    lambda: rpc.listunspent(1, 9999999),
    lambda: rpc._call("getblockhash", [1]),
    lambda: rpc._call("getstakingstatus"),
])
def test_starting_daemon_gets_only_the_readiness_probe(daemon, call):
    daemon.height = -1
    r = call()
    assert r["result"] is None
    assert r["error"].startswith("daemon_starting")
    assert r.get("daemon_starting") is True
    assert daemon.calls == ["getblockcount"]
    assert daemon.real_calls() == []


def test_not_ready_verdict_is_cached_for_the_backoff_window(daemon):
    rpc.getbalance()
    rpc.getbalance()
    rpc._call("getinfo")
    assert daemon.calls == ["getblockcount"]            # one probe, three clean refusals
    daemon.clock.now += 3.5                              # default backoff is 3 s
    rpc.getbalance()
    assert daemon.calls == ["getblockcount", "getblockcount"]


def test_ready_daemon_passes_calls_and_ready_is_cached(daemon):
    daemon.height = 1116579
    assert rpc.getbalance()["error"] is None
    assert rpc._call("getwalletinfo")["error"] is None
    assert daemon.calls == ["getblockcount", "getbalance", "getwalletinfo"]   # probed once
    daemon.clock.now += 16                                                     # past the 15 s TTL
    rpc.getbalance()
    assert daemon.calls.count("getblockcount") == 2


def test_height_zero_counts_as_ready(daemon):
    daemon.height = 0
    assert rpc.getbalance()["error"] is None


def test_warmup_loading_error_28_is_not_ready(daemon):
    daemon.http_error = (500, '{"result":null,"error":{"code":-28,"message":"Loading block index..."},"id":"mn2-ready"}')
    r = rpc.getbalance()
    assert r["error"].startswith("daemon_starting")
    assert daemon.real_calls() == []


def test_connection_error_after_ready_reenters_guarded_state(daemon):
    daemon.height = 1116579
    assert rpc.getbalance()["error"] is None
    daemon.down = True                                   # daemon segfaulted / restarting
    assert rpc.getbalance()["error"]                     # real call fails, readiness dropped
    daemon.down = False
    daemon.height = -1                                   # it is back, but still loading
    daemon.clock.now += 3.5
    before = len(daemon.calls)
    r = rpc.getbalance()
    assert r["error"].startswith("daemon_starting")
    assert daemon.calls[before:] == ["getblockcount"]    # only the probe went out


def test_connection_refused_during_probe_is_daemon_starting(daemon):
    daemon.down = True
    r = rpc.getbalance()
    assert r["error"].startswith("daemon_starting")
    assert "connection error" in r["error"]


def test_auth_failure_is_reported_by_the_real_call_not_hidden(daemon):
    daemon.http_error = (401, "")
    r = rpc.getbalance()
    assert "authentication failed" in r["error"]
    assert not r["error"].startswith("daemon_starting")


def test_getblockcount_is_exempt_and_keeps_the_cache_honest(daemon):
    daemon.height = 1116579
    assert rpc.getblockcount()["result"] == 1116579
    assert rpc.getbalance()["error"] is None
    assert daemon.calls == ["getblockcount", "getbalance"]   # the real getblockcount seeded readiness
    daemon.height = -1                                       # daemon restarted underneath us
    assert rpc.getblockcount()["result"] == -1               # health checks still see the raw value
    daemon.clock.now += 3.5
    assert rpc.getbalance()["error"].startswith("daemon_starting")


def test_guard_can_be_disabled(daemon, monkeypatch):
    monkeypatch.setenv("MN2_RPC_WARMUP_GUARD", "0")
    daemon.height = -1
    assert rpc.getbalance()["error"] is None
    assert daemon.calls == ["getbalance"]


def test_concurrent_callers_share_one_probe_and_none_reach_a_starting_daemon(daemon):
    daemon.height = -1
    results, start = [], threading.Barrier(12)

    def worker():
        start.wait()
        results.append(rpc.getblockchaininfo())

    threads = [threading.Thread(target=worker) for _ in range(12)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(results) == 12
    assert all(r["error"].startswith("daemon_starting") for r in results)
    assert daemon.calls == ["getblockcount"]