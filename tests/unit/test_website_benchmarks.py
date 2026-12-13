"""Website benchmarks vs international standards (CWV / SEO / news / WCAG HTML)."""

from backend.services.website_benchmark_service import (
    PageProbe,
    band_for_lower_better,
    load_standards,
    merge_unit_tests_into_site_report,
    parse_html,
    score_html,
    score_page,
    score_unit_tests,
)


NEWS_READY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>MasterNoder launches newsroom benchmarks</title>
  <meta name="description" content="MasterNoder publishes Core Web Vitals and news-readiness benchmarks aligned with web.dev, WCAG 2.2, and schema.org NewsArticle.">
  <link rel="canonical" href="https://masternoder.dk/news/benchmarks">
  <meta property="og:title" content="MasterNoder launches newsroom benchmarks">
  <meta property="og:description" content="Core Web Vitals and publisher-ready metadata for getting into major news surfaces.">
  <meta property="og:image" content="https://masternoder.dk/static/img/news-benchmark-1200.png">
  <meta property="og:type" content="article">
  <meta property="og:url" content="https://masternoder.dk/news/benchmarks">
  <meta property="article:published_time" content="2026-03-22T09:00:00Z">
  <meta name="author" content="MasterNoder Newsroom">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    "headline": "MasterNoder launches newsroom benchmarks",
    "datePublished": "2026-03-22T09:00:00Z",
    "author": {"@type": "Organization", "name": "MasterNoder"},
    "image": ["https://masternoder.dk/static/img/news-benchmark-1200.png"],
    "mainEntityOfPage": "https://masternoder.dk/news/benchmarks"
  }
  </script>
</head>
<body>
  <a href="#main">Skip to content</a>
  <main id="main">
    <h1>MasterNoder launches newsroom benchmarks</h1>
    <img src="/static/img/news-benchmark-1200.png" alt="Benchmark scorecard">
    <p>Standards-aligned scores for performance, SEO, and news eligibility.</p>
  </main>
</body>
</html>
"""


WEAK_HTML = """<!DOCTYPE html>
<html>
<head>
  <title>x</title>
</head>
<body>
  <h1>One</h1>
  <h1>Two</h1>
  <img src="/a.png">
</body>
</html>
"""


def test_standards_file_loads_and_is_versioned():
    standards = load_standards()
    assert standards.get("version")
    assert standards.get("ambition") in ("good", "needs_improvement")
    assert "core_web_vitals" in standards
    assert "news_readiness" in standards
    assert "unit_tests" in standards
    assert standards["weights"].get("unit_tests", 0) > 0
    suites = (standards.get("unit_tests") or {}).get("suites") or []
    assert any(s.get("id") == "website_benchmarks" for s in suites)
    assert any(s.get("id") == "user_create_login" for s in suites)
    sources = standards.get("sources") or []
    ids = {s.get("id") for s in sources}
    assert "web_vitals" in ids
    assert "wcag22" in ids
    assert "schema_news" in ids
    assert "iso_25010" in ids


def test_cwv_bands_match_web_dev_thresholds():
    assert band_for_lower_better(2400, 2500, 4000) == "good"
    assert band_for_lower_better(3000, 2500, 4000) == "needs_improvement"
    assert band_for_lower_better(5000, 2500, 4000) == "poor"
    assert band_for_lower_better(0.05, 0.1, 0.25) == "good"


def test_parse_html_extracts_news_signals():
    parsed = parse_html(NEWS_READY_HTML)
    assert parsed["html_lang"] == "en"
    assert parsed["title_len"] >= 15
    assert parsed["og_type"] == "article"
    assert parsed["canonical"].startswith("https://")
    assert parsed["h1_count"] == 1
    assert parsed["img_alt_ratio"] == 1.0
    assert parsed["json_ld"]


def test_news_ready_page_scores_high_with_good_lab_metrics():
    report = score_html(
        NEWS_READY_HTML,
        url="https://masternoder.dk/news/benchmarks",
        lab_metrics={"lcp_ms": 1800, "inp_ms": 120, "cls": 0.04, "ttfb_ms": 220},
    )
    assert report["success"] is True
    assert report["overall_score"] >= 90
    assert report["news_ready"] is True
    assert report["categories"]["seo"]["failed"] == 0
    assert report["categories"]["news_readiness"]["failed"] == 0
    assert report["standards_version"]


def test_weak_page_produces_improvable_checklist():
    report = score_html(
        WEAK_HTML,
        url="http://example.test/weak",
        lab_metrics={"lcp_ms": 6000, "inp_ms": 700, "cls": 0.4, "ttfb_ms": 2500},
        headers={},
    )
    assert report["overall_score"] < 70
    assert report["news_ready"] is False
    assert report["improvements"]
    ids = {item["id"] for item in report["improvements"]}
    assert "meta_description" in ids or "og_title" in ids
    assert any(item.get("how_to_improve") for item in report["improvements"])


def test_missing_lab_metrics_are_marked_not_hard_fail_only():
    report = score_html(NEWS_READY_HTML, url="https://masternoder.dk/news")
    cwv = [c for c in report["checks"] if c["category"] == "core_web_vitals"]
    assert cwv
    # TTFB may be supplied from probe; LCP/INP/CLS stay missing without lab data.
    missing = [c for c in cwv if c["status"] == "missing" and c["id"] != "cwv_ttfb_ms"]
    assert missing
    assert all(c["score"] == 0 for c in missing)


def test_score_page_probe_error_surfaces_http_fail():
    probe = PageProbe(url="https://masternoder.dk/down", error="timed out")
    report = score_page(probe)
    assert any(c["id"] == "probe_error" and c["status"] == "fail" for c in report["checks"])


def test_unit_tests_missing_when_not_run():
    standards = load_standards()
    checks = score_unit_tests(None, standards)
    assert checks
    assert any(c.status == "missing" for c in checks)
    assert all(c.category == "unit_tests" for c in checks)


def test_unit_tests_green_results_score_good():
    standards = load_standards()
    suites = [
        {"id": s["id"], "passed": 3, "failed": 0, "skipped": 0, "missing": False}
        for s in (standards.get("unit_tests") or {}).get("suites") or []
    ]
    results = {"passed": 18, "failed": 0, "skipped": 0, "suites": suites}
    checks = score_unit_tests(results, standards)
    assert checks
    assert all(c.status in ("good", "pass") for c in checks)
    page = score_html(
        NEWS_READY_HTML,
        url="https://masternoder.dk/news/benchmarks",
        lab_metrics={"lcp_ms": 1800, "inp_ms": 120, "cls": 0.04, "ttfb_ms": 220},
    )
    site = {
        "success": True,
        "overall_score": page["overall_score"],
        "pages": [page],
        "improvements": page.get("improvements") or [],
        "news_ready_pages": 1,
        "count": 1,
    }
    merged = merge_unit_tests_into_site_report(site, results, standards)
    assert merged["categories"]["unit_tests"]["score"] >= 90
    assert merged["unit_tests"]["score"] >= 90
    assert merged["overall_score"] >= 85

