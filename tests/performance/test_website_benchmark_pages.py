"""Optional live website benchmarks (network). Marked performance + slow."""

import os

import pytest

from backend.services.website_benchmark_service import benchmark_urls, default_urls, load_standards

pytestmark = [pytest.mark.performance, pytest.mark.slow]


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_WEBSITE_BENCHMARKS", "").strip().lower() not in ("1", "true", "yes"),
    reason="Set RUN_LIVE_WEBSITE_BENCHMARKS=1 to probe a live origin",
)
def test_live_default_paths_produce_scorecard():
    base = (os.environ.get("WEBSITE_BENCHMARK_BASE") or "https://masternoder.dk").rstrip("/")
    standards = load_standards()
    report = benchmark_urls(default_urls(base, standards)[:3], standards=standards, timeout=15)
    assert report["success"] is True
    assert report["count"] >= 1
    assert report["overall_score"] >= 0
    # Soft gate: keep improvable — do not fail CI on current production gaps.
    assert isinstance(report.get("improvements"), list)
