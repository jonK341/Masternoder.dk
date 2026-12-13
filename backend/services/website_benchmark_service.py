"""
Website benchmarks aligned with public international standards.

Scores pages against versioned thresholds in data/website_benchmark_standards.json
(Core Web Vitals, HTTP, SEO, news/publisher readiness, WCAG-oriented HTML checks).

Improvable: raise `ambition` or tighten numbers in the JSON without changing code.
Lab CWV (LCP/INP/CLS) can be supplied when a Lighthouse/CrUX run is available.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STANDARDS_PATH = os.path.join(BASE_DIR, "data", "website_benchmark_standards.json")

_BAND_SCORE = {"good": 100.0, "needs_improvement": 60.0, "poor": 20.0, "missing": 0.0, "pass": 100.0, "fail": 0.0}


def load_standards(path: str = STANDARDS_PATH) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("standards file must be a JSON object")
    return data


def band_for_lower_better(value: Optional[float], good: float, needs: float) -> str:
    if value is None:
        return "missing"
    if value <= good:
        return "good"
    if value <= needs:
        return "needs_improvement"
    return "poor"


def band_for_ratio(value: Optional[float], good: float) -> str:
    if value is None:
        return "missing"
    if value >= good:
        return "good"
    if value >= good * 0.7:
        return "needs_improvement"
    return "poor"


@dataclass
class CheckResult:
    id: str
    category: str
    status: str
    score: float
    detail: str
    standard: str
    how_to_improve: str = ""
    observed: Any = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "status": self.status,
            "score": round(self.score, 1),
            "detail": self.detail,
            "standard": self.standard,
            "how_to_improve": self.how_to_improve,
            "observed": self.observed,
        }


@dataclass
class PageProbe:
    url: str
    status_code: Optional[int] = None
    ttfb_ms: Optional[float] = None
    transfer_bytes: Optional[int] = None
    headers: Dict[str, str] = field(default_factory=dict)
    html: str = ""
    error: Optional[str] = None
    lab_metrics: Dict[str, float] = field(default_factory=dict)


class _PageHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.html_lang = ""
        self.title_parts: List[str] = []
        self._in_title = False
        self._in_script = False
        self._script_type = ""
        self.meta: List[Dict[str, str]] = []
        self.links: List[Dict[str, str]] = []
        self.h1_count = 0
        self.images: List[Dict[str, str]] = []
        self.has_main = False
        self.has_skip_link = False
        self.json_ld: List[Any] = []
        self.charset = False
        self._json_buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        ad = {k: (v or "") for k, v in attrs}
        low = tag.lower()
        if low == "html":
            self.html_lang = (ad.get("lang") or "").strip()
        elif low == "title":
            self._in_title = True
        elif low == "meta":
            self.meta.append(ad)
            if (ad.get("charset") or "").strip():
                self.charset = True
            http_eq = (ad.get("http-equiv") or "").lower()
            if http_eq == "content-type" and "charset" in (ad.get("content") or "").lower():
                self.charset = True
        elif low == "link":
            self.links.append(ad)
        elif low == "h1":
            self.h1_count += 1
        elif low == "img":
            self.images.append(ad)
        elif low == "main":
            self.has_main = True
        elif low == "a":
            href = (ad.get("href") or "").strip().lower()
            if href in ("#main", "#content", "#main-content"):
                self.has_skip_link = True
        elif low == "script":
            self._in_script = True
            self._script_type = (ad.get("type") or "").strip().lower()
            self._json_buf = []

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low == "title":
            self._in_title = False
        elif low == "script" and self._in_script:
            if "ld+json" in self._script_type:
                raw = "".join(self._json_buf).strip()
                if raw:
                    try:
                        self.json_ld.append(json.loads(raw))
                    except Exception:
                        self.json_ld.append({"_parse_error": True, "raw_preview": raw[:120]})
            self._in_script = False
            self._script_type = ""
            self._json_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._in_script and "ld+json" in self._script_type:
            self._json_buf.append(data)


def parse_html(html: str) -> Dict[str, Any]:
    parser = _PageHTMLParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()

    def meta_content(*names: str) -> str:
        want = {n.lower() for n in names}
        for m in parser.meta:
            key = (m.get("name") or m.get("property") or m.get("itemprop") or "").lower()
            if key in want:
                return (m.get("content") or "").strip()
        return ""

    canonical = ""
    for link in parser.links:
        if (link.get("rel") or "").lower() == "canonical":
            canonical = (link.get("href") or "").strip()
            break

    robots = meta_content("robots").lower()
    imgs = parser.images
    with_alt = sum(1 for img in imgs if "alt" in img)
    alt_ratio = (with_alt / len(imgs)) if imgs else 1.0

    return {
        "html_lang": parser.html_lang,
        "title": title,
        "title_len": len(title),
        "meta_description": meta_content("description"),
        "meta_description_len": len(meta_content("description")),
        "viewport": meta_content("viewport"),
        "robots": robots,
        "canonical": canonical,
        "og_title": meta_content("og:title"),
        "og_description": meta_content("og:description"),
        "og_image": meta_content("og:image"),
        "og_type": meta_content("og:type"),
        "og_url": meta_content("og:url"),
        "twitter_card": meta_content("twitter:card"),
        "article_published": meta_content("article:published_time", "datePublished"),
        "article_author": meta_content("author", "article:author"),
        "h1_count": parser.h1_count,
        "image_count": len(imgs),
        "img_alt_ratio": alt_ratio,
        "has_main": parser.has_main,
        "has_skip_link": parser.has_skip_link,
        "charset": parser.charset,
        "json_ld": parser.json_ld,
    }


def _flatten_json_ld(nodes: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        if "@graph" in node:
            walk(node.get("@graph"))
        out.append(node)

    walk(nodes)
    return out


def _json_ld_types(nodes: List[Any]) -> List[str]:
    types: List[str] = []
    for node in _flatten_json_ld(nodes):
        t = node.get("@type")
        if isinstance(t, list):
            types.extend(str(x) for x in t)
        elif t:
            types.append(str(t))
    return [t.lower() for t in types]


def _json_ld_has(nodes: List[Any], *keys: str) -> bool:
    for node in _flatten_json_ld(nodes):
        for key in keys:
            if node.get(key):
                return True
    return False


def _check(
    check_id: str,
    category: str,
    status: str,
    detail: str,
    standard: str,
    how_to_improve: str = "",
    observed: Any = None,
) -> CheckResult:
    return CheckResult(
        id=check_id,
        category=category,
        status=status,
        score=_BAND_SCORE.get(status, 0.0),
        detail=detail,
        standard=standard,
        how_to_improve=how_to_improve,
        observed=observed,
    )


def score_core_web_vitals(lab: Dict[str, float], standards: Dict[str, Any]) -> List[CheckResult]:
    cfg = standards.get("core_web_vitals") or {}
    out: List[CheckResult] = []
    mapping = [
        ("LCP_ms", "lcp_ms", "Largest Contentful Paint", "Reduce hero image weight, defer non-critical JS, improve TTFB."),
        ("INP_ms", "inp_ms", "Interaction to Next Paint", "Break up long tasks; defer heavy listeners until idle."),
        ("CLS", "cls", "Cumulative Layout Shift", "Set width/height on media; reserve space for ads/embeds."),
        ("TTFB_ms", "ttfb_ms", "Time to First Byte", "Cache HTML/API at edge; reduce server work on first byte."),
    ]
    for key, lab_key, label, tip in mapping:
        rule = cfg.get(key) or {}
        value = lab.get(lab_key)
        if value is None and lab_key.upper() in lab:
            value = lab.get(lab_key.upper())
        if value is None and key.lower() in lab:
            value = lab.get(key.lower())
        status = band_for_lower_better(
            None if value is None else float(value),
            float(rule.get("good", 0)),
            float(rule.get("needs_improvement", 0)),
        )
        out.append(
            _check(
                f"cwv_{lab_key}",
                "core_web_vitals",
                status,
                f"{label}: {value if value is not None else 'not supplied (lab/CrUX)'}",
                f"web.dev Core Web Vitals · good ≤ {rule.get('good')} {rule.get('unit', '')}".strip(),
                tip if status != "good" else "",
                observed=value,
            )
        )
    return out


def score_http(probe: PageProbe, standards: Dict[str, Any]) -> List[CheckResult]:
    cfg = standards.get("http") or {}
    out: List[CheckResult] = []
    ok = probe.status_code is not None and 200 <= int(probe.status_code) < 400
    out.append(
        _check(
            "http_status",
            "http",
            "pass" if ok else "fail",
            f"HTTP status {probe.status_code}",
            "Successful document response (2xx/3xx)",
            "Fix routing/server errors before chasing CWV.",
            observed=probe.status_code,
        )
    )

    parsed = urlparse(probe.url)
    host = (parsed.hostname or "").lower()
    is_local = host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")
    https_ok = parsed.scheme == "https" or (cfg.get("https", {}).get("allow_localhost") and is_local) or parsed.scheme == "file"
    out.append(
        _check(
            "https",
            "http",
            "pass" if https_ok else "fail",
            f"Scheme {parsed.scheme or 'unknown'}",
            "HTTPS for public origins (Google ranking / News)",
            "Serve the public site on HTTPS with a valid certificate.",
            observed=parsed.scheme,
        )
    )

    ttfb_rule = cfg.get("ttfb_ms") or {}
    ttfb_status = band_for_lower_better(probe.ttfb_ms, float(ttfb_rule.get("good", 800)), float(ttfb_rule.get("needs_improvement", 1800)))
    out.append(
        _check(
            "ttfb",
            "http",
            ttfb_status,
            f"TTFB {probe.ttfb_ms} ms" if probe.ttfb_ms is not None else "TTFB not measured",
            f"Lab TTFB good ≤ {ttfb_rule.get('good')} ms",
            "Cache at CDN; slim first-byte DB work; avoid cold workers.",
            observed=probe.ttfb_ms,
        )
    )

    size_rule = cfg.get("transfer_bytes") or {}
    size_status = band_for_lower_better(
        float(probe.transfer_bytes) if probe.transfer_bytes is not None else None,
        float(size_rule.get("good", 1_500_000)),
        float(size_rule.get("needs_improvement", 3_000_000)),
    )
    out.append(
        _check(
            "transfer_size",
            "http",
            size_status,
            f"Transfer {probe.transfer_bytes} bytes" if probe.transfer_bytes is not None else "Transfer size unknown",
            f"Document transfer good ≤ {size_rule.get('good')} bytes",
            "Code-split JS/CSS; compress images; remove unused CSS.",
            observed=probe.transfer_bytes,
        )
    )

    encoding = (probe.headers.get("content-encoding") or probe.headers.get("Content-Encoding") or "").lower()
    preferred = [p.lower() for p in (cfg.get("compression", {}) or {}).get("preferred", [])]
    compressed = any(p in encoding for p in preferred) if preferred else bool(encoding)
    out.append(
        _check(
            "compression",
            "http",
            "good" if compressed else "needs_improvement",
            f"Content-Encoding: {encoding or 'none'}",
            "Brotli/gzip for text documents (Lighthouse best practices)",
            "Enable Brotli or gzip on the reverse proxy.",
            observed=encoding or None,
        )
    )
    return out


def score_seo(parsed: Dict[str, Any], standards: Dict[str, Any]) -> List[CheckResult]:
    cfg = standards.get("seo") or {}
    out: List[CheckResult] = []

    title = parsed.get("title") or ""
    tmin, tmax = int(cfg.get("title_len", {}).get("min", 15)), int(cfg.get("title_len", {}).get("max", 60))
    title_ok = tmin <= len(title) <= tmax
    out.append(
        _check(
            "title",
            "seo",
            "pass" if title_ok else ("needs_improvement" if title else "fail"),
            f"Title length {len(title)} ({title[:80]!r})",
            f"Unique title {tmin}–{tmax} chars (Lighthouse SEO)",
            "Write a clear, unique <title> with primary topic first.",
            observed=len(title),
        )
    )

    desc = parsed.get("meta_description") or ""
    dmin, dmax = int(cfg.get("meta_description_len", {}).get("min", 50)), int(cfg.get("meta_description_len", {}).get("max", 160))
    desc_ok = dmin <= len(desc) <= dmax
    out.append(
        _check(
            "meta_description",
            "seo",
            "pass" if desc_ok else ("needs_improvement" if desc else "fail"),
            f"Meta description length {len(desc)}",
            f"Meta description {dmin}–{dmax} chars",
            "Add a compelling meta description summarizing the page.",
            observed=len(desc),
        )
    )

    if cfg.get("require_viewport"):
        out.append(
            _check(
                "viewport",
                "seo",
                "pass" if parsed.get("viewport") else "fail",
                f"viewport={parsed.get('viewport') or 'missing'}",
                "meta viewport present (mobile usability)",
                "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.",
            )
        )

    if cfg.get("require_canonical"):
        out.append(
            _check(
                "canonical",
                "seo",
                "pass" if parsed.get("canonical") else "fail",
                f"canonical={parsed.get('canonical') or 'missing'}",
                "rel=canonical to prefer a single indexable URL",
                "Add <link rel=\"canonical\" href=\"https://…\">.",
            )
        )

    robots = (parsed.get("robots") or "").lower()
    indexable = "noindex" not in robots
    if cfg.get("require_robots_indexable"):
        out.append(
            _check(
                "robots_indexable",
                "seo",
                "pass" if indexable else "fail",
                f"robots={robots or '(default index,follow)'}",
                "Page must be indexable for News / Discover / search",
                "Remove noindex on public news/landing pages.",
                observed=robots or None,
            )
        )

    if cfg.get("require_h1"):
        h1 = int(parsed.get("h1_count") or 0)
        out.append(
            _check(
                "h1",
                "seo",
                "pass" if h1 == 1 else ("needs_improvement" if h1 > 1 else "fail"),
                f"h1 count={h1}",
                "Exactly one h1 (document outline / SEO)",
                "Use a single descriptive <h1> matching the page topic.",
                observed=h1,
            )
        )

    for key, label, required in (
        ("og_title", "og:title", cfg.get("require_og_title")),
        ("og_description", "og:description", cfg.get("require_og_description")),
        ("og_image", "og:image", cfg.get("require_og_image")),
        ("og_type", "og:type", cfg.get("require_og_type")),
    ):
        if not required:
            continue
        val = parsed.get(key) or ""
        out.append(
            _check(
                key,
                "seo",
                "pass" if val else "fail",
                f"{label}={'set' if val else 'missing'}",
                f"Open Graph {label} (social / news share cards)",
                f"Add <meta property=\"{label}\" content=\"…\">.",
                observed=val[:120] if val else None,
            )
        )

    if cfg.get("require_twitter_card"):
        out.append(
            _check(
                "twitter_card",
                "seo",
                "pass" if parsed.get("twitter_card") else "needs_improvement",
                f"twitter:card={parsed.get('twitter_card') or 'missing'}",
                "Twitter/X card type for share previews",
                "Add <meta name=\"twitter:card\" content=\"summary_large_image\">.",
            )
        )
    return out


def score_news_readiness(parsed: Dict[str, Any], page_url: str, standards: Dict[str, Any]) -> List[CheckResult]:
    cfg = standards.get("news_readiness") or {}
    out: List[CheckResult] = []
    types = _json_ld_types(parsed.get("json_ld") or [])
    has_json_ld = bool(parsed.get("json_ld"))
    has_news = any(t in ("newsarticle", "article", "reportagenewsarticle", "blogposting") for t in types)
    has_website = any(t in ("website", "webpage", "organization") for t in types)

    if cfg.get("require_json_ld"):
        out.append(
            _check(
                "json_ld",
                "news_readiness",
                "pass" if has_json_ld else "fail",
                f"JSON-LD blocks={len(parsed.get('json_ld') or [])} types={types[:6]}",
                "schema.org JSON-LD (Google rich results / News)",
                "Add JSON-LD NewsArticle (or WebSite on hubs) in <script type=\"application/ld+json\">.",
                observed=types,
            )
        )

    if cfg.get("prefer_news_article_schema"):
        status = "good" if has_news else ("needs_improvement" if has_website or has_json_ld else "poor")
        out.append(
            _check(
                "newsarticle_schema",
                "news_readiness",
                status,
                "NewsArticle/Article present" if has_news else "No NewsArticle schema yet",
                "schema.org/NewsArticle for news surfaces",
                "Publish article pages with @type NewsArticle, headline, datePublished, author, image.",
                observed=types,
            )
        )

    og_type = (parsed.get("og_type") or "").lower()
    if cfg.get("require_og_type_article_or_website"):
        ok = og_type in ("article", "website", "news")
        out.append(
            _check(
                "og_type_news",
                "news_readiness",
                "pass" if ok else "fail",
                f"og:type={og_type or 'missing'}",
                "og:type article|website for share/news crawlers",
                "Use og:type=article on stories and website on hubs.",
                observed=og_type or None,
            )
        )

    date_signal = bool(parsed.get("article_published")) or _json_ld_has(parsed.get("json_ld") or [], "datePublished", "dateCreated")
    if cfg.get("require_date_published_signal"):
        out.append(
            _check(
                "date_published",
                "news_readiness",
                "pass" if date_signal else "needs_improvement",
                "datePublished signal present" if date_signal else "No datePublished / article:published_time",
                "Visible publish time (Publisher Center / News)",
                "Set datePublished in JSON-LD and/or article:published_time meta.",
            )
        )

    author_signal = bool(parsed.get("article_author")) or _json_ld_has(parsed.get("json_ld") or [], "author", "creator")
    if cfg.get("require_author_signal"):
        out.append(
            _check(
                "author",
                "news_readiness",
                "pass" if author_signal else "needs_improvement",
                "author signal present" if author_signal else "No author signal",
                "Clear authorship (Google News content policies)",
                "Add author in JSON-LD Person/Organization and on-page byline.",
            )
        )

    headline_signal = bool(parsed.get("title")) or _json_ld_has(parsed.get("json_ld") or [], "headline", "name")
    if cfg.get("require_headline_signal"):
        out.append(
            _check(
                "headline",
                "news_readiness",
                "pass" if headline_signal else "fail",
                "headline/title present" if headline_signal else "Missing headline",
                "Clear headline matching schema/title",
                "Ensure <title>/h1 and JSON-LD headline agree.",
            )
        )

    canonical = parsed.get("canonical") or ""
    abs_canon = bool(canonical) and canonical.startswith(("http://", "https://"))
    if cfg.get("require_absolute_canonical"):
        out.append(
            _check(
                "absolute_canonical",
                "news_readiness",
                "pass" if abs_canon else "needs_improvement",
                f"canonical={canonical or 'missing'}",
                "Absolute canonical URL for syndication/news",
                "Use an absolute https canonical pointing at the public story URL.",
                observed=canonical or None,
            )
        )

    image = parsed.get("og_image") or ""
    if image and not image.startswith(("http://", "https://")):
        image = urljoin(page_url, image)
    out.append(
        _check(
            "share_image",
            "news_readiness",
            "pass" if image.startswith(("http://", "https://")) else "fail",
            f"og:image={'absolute' if image.startswith(('http://', 'https://')) else 'missing/relative'}",
            "Absolute share image (≥1200px wide recommended)",
            "Host a 1200×630 (or larger) social image and reference it with an absolute URL.",
            observed=image[:160] if image else None,
        )
    )
    return out


def score_accessibility(parsed: Dict[str, Any], standards: Dict[str, Any]) -> List[CheckResult]:
    cfg = standards.get("accessibility") or {}
    out: List[CheckResult] = []
    if cfg.get("require_html_lang"):
        lang = (parsed.get("html_lang") or "").strip()
        out.append(
            _check(
                "html_lang",
                "accessibility",
                "pass" if lang else "fail",
                f"html lang={lang or 'missing'}",
                "WCAG 3.1.1 Language of Page",
                "Set <html lang=\"en\"> (or the correct BCP 47 tag).",
                observed=lang or None,
            )
        )
    if cfg.get("require_charset"):
        out.append(
            _check(
                "charset",
                "accessibility",
                "pass" if parsed.get("charset") else "fail",
                "charset declared" if parsed.get("charset") else "charset missing",
                "Document encoding declared early",
                "Add <meta charset=\"utf-8\"> as early as possible in <head>.",
            )
        )

    ratio = float(parsed.get("img_alt_ratio") or 0)
    good = float(cfg.get("img_alt_coverage_good", 0.9))
    out.append(
        _check(
            "img_alt",
            "accessibility",
            band_for_ratio(ratio, good),
            f"img alt coverage {ratio:.0%} ({parsed.get('image_count')} images)",
            f"WCAG 1.1.1 Non-text Content · target ≥ {good:.0%}",
            "Give every meaningful <img> an alt text; use alt=\"\" only for decorative images.",
            observed=ratio,
        )
    )

    if cfg.get("prefer_main_landmark"):
        out.append(
            _check(
                "main_landmark",
                "accessibility",
                "good" if parsed.get("has_main") else "needs_improvement",
                "main landmark present" if parsed.get("has_main") else "No <main> landmark",
                "WCAG 1.3.1 / landmark navigation",
                "Wrap primary content in <main>.",
            )
        )
    if cfg.get("prefer_skip_link"):
        out.append(
            _check(
                "skip_link",
                "accessibility",
                "good" if parsed.get("has_skip_link") else "needs_improvement",
                "skip link present" if parsed.get("has_skip_link") else "No skip link",
                "WCAG 2.4.1 Bypass Blocks",
                "Add a skip link to #main / #content.",
            )
        )
    return out


def category_score(checks: List[CheckResult]) -> float:
    if not checks:
        return 0.0
    return sum(c.score for c in checks) / len(checks)


def aggregate_report(
    checks: List[CheckResult],
    standards: Dict[str, Any],
    *,
    url: str,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    weights = standards.get("weights") or {}
    by_cat: Dict[str, List[CheckResult]] = {}
    for check in checks:
        by_cat.setdefault(check.category, []).append(check)

    categories = {}
    weighted = 0.0
    weight_sum = 0.0
    for cat, items in by_cat.items():
        score = category_score(items)
        w = float(weights.get(cat, 0.0))
        categories[cat] = {
            "score": round(score, 1),
            "weight": w,
            "checks": len(items),
            "failed": sum(1 for c in items if c.status in ("fail", "poor")),
            "needs_improvement": sum(1 for c in items if c.status == "needs_improvement"),
        }
        if w > 0:
            weighted += score * w
            weight_sum += w

    overall = weighted / weight_sum if weight_sum else category_score(checks)
    ambition = (standards.get("ambition") or "good").lower()
    if ambition == "good":
        ready = overall >= 85 and all(
            categories.get(c, {}).get("failed", 0) == 0
            for c in ("seo", "news_readiness", "http")
            if c in categories
        )
    else:
        ready = overall >= 70

    improvements = [
        c.as_dict()
        for c in sorted(checks, key=lambda x: x.score)
        if c.status in ("fail", "poor", "needs_improvement", "missing") and c.how_to_improve
    ][:12]

    return {
        "success": True,
        "url": url,
        "overall_score": round(overall, 1),
        "news_ready": bool(ready),
        "ambition": ambition,
        "standards_version": standards.get("version"),
        "sources": standards.get("sources"),
        "categories": categories,
        "checks": [c.as_dict() for c in checks],
        "improvements": improvements,
        "meta": meta or {},
    }


def score_page(
    probe: PageProbe,
    standards: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    standards = standards or load_standards()
    parsed = parse_html(probe.html)
    lab = dict(probe.lab_metrics or {})
    if probe.ttfb_ms is not None and "ttfb_ms" not in lab:
        lab["ttfb_ms"] = float(probe.ttfb_ms)

    checks: List[CheckResult] = []
    checks.extend(score_http(probe, standards))
    checks.extend(score_seo(parsed, standards))
    checks.extend(score_news_readiness(parsed, probe.url, standards))
    checks.extend(score_accessibility(parsed, standards))
    checks.extend(score_core_web_vitals(lab, standards))

    if probe.error:
        checks.insert(
            0,
            _check(
                "probe_error",
                "http",
                "fail",
                probe.error,
                "Reachable document required for scoring",
                "Ensure the URL responds over HTTP(S) from the benchmark runner.",
            ),
        )

    return aggregate_report(
        checks,
        standards,
        url=probe.url,
        meta={
            "status_code": probe.status_code,
            "ttfb_ms": probe.ttfb_ms,
            "transfer_bytes": probe.transfer_bytes,
            "parsed": {
                "title": parsed.get("title"),
                "canonical": parsed.get("canonical"),
                "og_type": parsed.get("og_type"),
                "json_ld_types": _json_ld_types(parsed.get("json_ld") or []),
            },
        },
    )


def fetch_page(url: str, timeout: float = 12.0) -> PageProbe:
    start = time.perf_counter()
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": "MasterNoderWebsiteBenchmark/2024.1 (+https://masternoder.dk; standards=web-vitals)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ttfb_ms = (time.perf_counter() - start) * 1000.0
            headers = {k: v for k, v in resp.headers.items()}
            encoding = (headers.get("Content-Encoding") or "").lower()
            body = raw
            if encoding == "gzip":
                body = gzip.decompress(raw)
            elif encoding == "deflate":
                body = zlib.decompress(raw)
            html = body.decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
            return PageProbe(
                url=str(resp.geturl() or url),
                status_code=getattr(resp, "status", None) or resp.getcode(),
                ttfb_ms=round(ttfb_ms, 1),
                transfer_bytes=len(raw),
                headers=headers,
                html=html,
            )
    except urllib.error.HTTPError as exc:
        ttfb_ms = (time.perf_counter() - start) * 1000.0
        body = b""
        try:
            body = exc.read() or b""
        except Exception:
            body = b""
        return PageProbe(
            url=url,
            status_code=exc.code,
            ttfb_ms=round(ttfb_ms, 1),
            transfer_bytes=len(body),
            headers=dict(exc.headers.items()) if exc.headers else {},
            html=body.decode("utf-8", errors="replace"),
            error=f"HTTPError {exc.code}",
        )
    except Exception as exc:
        return PageProbe(url=url, error=str(exc))


def score_html(
    html: str,
    *,
    url: str = "https://example.test/",
    lab_metrics: Optional[Dict[str, float]] = None,
    standards: Optional[Dict[str, Any]] = None,
    status_code: int = 200,
    ttfb_ms: float = 200.0,
    transfer_bytes: Optional[int] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    probe = PageProbe(
        url=url,
        status_code=status_code,
        ttfb_ms=ttfb_ms,
        transfer_bytes=transfer_bytes if transfer_bytes is not None else len(html.encode("utf-8")),
        headers=headers or {"Content-Encoding": "gzip"},
        html=html,
        lab_metrics=lab_metrics or {},
    )
    return score_page(probe, standards=standards)


def benchmark_urls(
    urls: List[str],
    *,
    standards: Optional[Dict[str, Any]] = None,
    lab_by_url: Optional[Dict[str, Dict[str, float]]] = None,
    timeout: float = 12.0,
) -> Dict[str, Any]:
    standards = standards or load_standards()
    pages = []
    for url in urls:
        probe = fetch_page(url, timeout=timeout)
        if lab_by_url and url in lab_by_url:
            probe.lab_metrics.update(lab_by_url[url])
        pages.append(score_page(probe, standards=standards))

    overall = round(sum(p["overall_score"] for p in pages) / len(pages), 1) if pages else 0.0
    return {
        "success": True,
        "standards_version": standards.get("version"),
        "ambition": standards.get("ambition"),
        "sources": standards.get("sources"),
        "count": len(pages),
        "overall_score": overall,
        "news_ready_pages": sum(1 for p in pages if p.get("news_ready")),
        "pages": pages,
        "improvements": _site_improvements(pages),
    }


def default_urls(base: str, standards: Optional[Dict[str, Any]] = None) -> List[str]:
    standards = standards or load_standards()
    root = base.rstrip("/")
    paths = standards.get("default_paths") or ["/", "/news"]
    return [root + (p if p.startswith("/") else f"/{p}") for p in paths]


def _site_improvements(pages: List[Dict[str, Any]], limit: int = 15) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    for page in pages:
        for item in page.get("improvements") or []:
            row = dict(item)
            row["url"] = page.get("url")
            merged.append(row)
    merged.sort(key=lambda x: x.get("score", 100))
    return merged[:limit]
