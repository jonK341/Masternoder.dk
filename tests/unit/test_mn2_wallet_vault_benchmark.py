"""ISO/IEC 25010 time-behaviour benchmarks for the MN2 wallet vault."""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

import pytest

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

pytestmark = [pytest.mark.performance, pytest.mark.unit]

ROOT = Path(__file__).resolve().parents[2]
ISO_MODEL = {
    "quality_model": "ISO/IEC 25010:2023",
    "characteristic": "performance efficiency",
    "subcharacteristic": "time behaviour",
    "measurement": "ISO/IEC 25023:2016",
    "test_process": "ISO/IEC/IEEE 29119",
    "crypto": {
        "aes": "ISO/IEC 18033-3",
        "authenticated_encryption": "ISO/IEC 19772",
        "sha256": "ISO/IEC 10118-3",
        "kdf": "RFC 8018 PBKDF2 / NIST SP 800-132",
    },
}

QUOTE_BUDGET_S = 0.25
LIST_BUDGET_S = 0.35
SEAL_4K_P95_BUDGET_S = 0.40
SEAL_1M_P95_BUDGET_S = 1.50
PROD_KDF_BUDGET_S = 3.00
SAMPLES = 9


def _percentile(samples, pct):
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[index]


def _time_call(fn, repeats=SAMPLES, warmup=2):
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - started)
    return {
        "samples": samples,
        "p50_s": _percentile(samples, 50),
        "p95_s": _percentile(samples, 95),
        "mean_s": statistics.fmean(samples),
        "min_s": min(samples),
        "max_s": max(samples),
    }


@pytest.fixture()
def vault_bench(tmp_path, monkeypatch):
    monkeypatch.setenv("MN2_VAULT_DIR", str(tmp_path / "vault"))
    monkeypatch.setenv("MN2_VAULT_KDF_ITERATIONS", "1200")
    from backend.services import mn2_wallet_vault_service as vault

    monkeypatch.setattr(vault, "user_mn2_balance", lambda user_id: 10.0)
    monkeypatch.setattr(vault, "charge_mn2", lambda *a, **k: {"success": True})
    monkeypatch.setattr(vault, "refund_mn2", lambda *a, **k: {"success": True})
    monkeypatch.setattr(vault, "append_entry", lambda *a, **k: None)
    return vault


def test_iso_model_is_recorded():
    assert ISO_MODEL["quality_model"].startswith("ISO/IEC 25010")
    assert ISO_MODEL["measurement"].startswith("ISO/IEC 25023")
    assert ISO_MODEL["crypto"]["aes"].startswith("ISO/IEC 18033-3")
    assert ISO_MODEL["crypto"]["sha256"].startswith("ISO/IEC 10118-3")


def test_quote_and_list_meet_iso_time_behaviour(vault_bench, tmp_path):
    vault = vault_bench
    quote_timing = _time_call(lambda: vault.quote(4096), repeats=40, warmup=3)
    vault.encrypt_for_user("bench-user", "passphrase", plaintext="seed item")
    list_timing = _time_call(lambda: vault.list_items("bench-user"), repeats=20, warmup=2)
    report = {
        "iso": ISO_MODEL,
        "quote_4096": quote_timing,
        "list_items": list_timing,
        "kdf_iterations": vault._config()["kdf_iterations"],
    }
    (tmp_path / "iso25010-quote-list.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    vault.save_iso_report(report)
    stored = vault.iso_report()
    assert stored["quote_4096"]["p95_s"] == quote_timing["p95_s"]
    assert quote_timing["p95_s"] <= QUOTE_BUDGET_S
    assert list_timing["p95_s"] <= LIST_BUDGET_S


def test_seal_open_4k_and_1m_meet_iso_time_behaviour(vault_bench, tmp_path):
    vault = vault_bench
    small = b"a" * 4096
    large = b"b" * vault.BYTES_PER_MB

    def roundtrip_small():
        package = vault.seal_bytes(small, "passphrase")
        opened = vault.open_bytes(package, "passphrase")
        assert opened == small

    def roundtrip_large():
        package = vault.seal_bytes(large, "passphrase")
        opened = vault.open_bytes(package, "passphrase")
        assert opened == large

    small_timing = _time_call(roundtrip_small, repeats=SAMPLES, warmup=2)
    large_timing = _time_call(roundtrip_large, repeats=5, warmup=1)
    throughput_mbs = (vault.BYTES_PER_MB / (1024 * 1024)) / max(large_timing["p50_s"], 1e-9)
    report = {
        "iso": ISO_MODEL,
        "kdf_iterations": 1200,
        "seal_open_4k": small_timing,
        "seal_open_1m": large_timing,
        "seal_open_1m_p50_mib_per_s": throughput_mbs,
    }
    (tmp_path / "iso25010-seal-open.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert small_timing["p95_s"] <= SEAL_4K_P95_BUDGET_S
    assert large_timing["p95_s"] <= SEAL_1M_P95_BUDGET_S
    assert throughput_mbs > 0.5


@pytest.mark.slow
def test_production_kdf_roundtrip_meets_iso_time_behaviour(vault_bench, tmp_path, monkeypatch):
    vault = vault_bench
    monkeypatch.setenv("MN2_VAULT_KDF_ITERATIONS", "200000")
    payload = b"production-kdf-sample"

    def roundtrip():
        package = vault.seal_bytes(payload, "passphrase")
        assert package["iter"] == 200000
        opened = vault.open_bytes(package, "passphrase")
        assert opened == payload

    timing = _time_call(roundtrip, repeats=5, warmup=1)
    report = {
        "iso": ISO_MODEL,
        "kdf_iterations": 200000,
        "production_roundtrip": timing,
        "config_iterations": json.loads((ROOT / "data" / "mn2_config.json").read_text(encoding="utf-8"))[
            "wallet_vault"
        ]["kdf_iterations"],
    }
    (tmp_path / "iso25010-prod-kdf.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert timing["p95_s"] <= PROD_KDF_BUDGET_S
    assert report["config_iterations"] == 200000
