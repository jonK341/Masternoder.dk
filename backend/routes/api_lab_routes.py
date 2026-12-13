"""API Lab — categorized, ordered, tryable catalog of live API routes."""
from __future__ import annotations

import os
import re
import time
from collections import defaultdict
from typing import Iterable, Optional, Set

from flask import Blueprint, Response, current_app, jsonify, request

api_lab_bp = Blueprint("api_lab", __name__)

_PARAM = re.compile(r"<(?:[^:>]+:)?([^>]+)>")
_PARAM_SEGMENT = re.compile(r"<[^>]+>")
_FRONTEND_API_RE = re.compile(
    r"""['"`]((?:/vidgenerator)?/api/[A-Za-z0-9_./\-{}:<>=]+)""",
)

# Collapse plural / alias first-segments into one category id.
_ALIASES = {
    "agents": "agent",
    "users": "user",
    "wallets": "wallet",
    "errors": "error",
    "floor": "camgirls",
    "version": "health",
    "star-map": "starmap",
    "star_map": "starmap",
    "starmap25": "starmap",
}

# Product order for the Ops API Lab sidebar (unused / tiny groups fold into "more").
_PINNED = (
    "health",
    "mn2",
    "shop",
    "casino",
    "nft",
    "camgirls",
    "generator",
    "battle",
    "game",
    "points",
    "trophies",
    "profile",
    "user",
    "agent",
    "wallet",
    "exchange",
    "market",
    "hosting",
    "starmap",
    "quests",
    "social",
    "chat",
    "gallery",
    "podcast",
    "news",
    "stats",
    "analytics",
    "monitor",
    "monetization",
    "paypal",
    "discord",
    "lab",
    "debugger",
    "error",
    "unified",
)

_MIN_STANDALONE = 6

_LABELS = {
    "more": "More",
    "health": "Health & version",
    "version": "Health & version",
    "generator": "Video generator",
    "shop": "Shop",
    "mn2": "MN2 coin",
    "nft": "NFTs",
    "floor": "Studio",
    "camgirls": "Studio",
    "battle": "Battle",
    "points": "Points",
    "trophies": "Trophies",
    "user": "Users",
    "users": "Users",
    "paypal": "PayPal",
    "discord": "Discord",
    "agent": "Agents",
    "agents": "Agents",
    "debugger": "Debugger",
    "game": "Game",
    "gallery": "Gallery",
    "chat": "Chat",
    "social": "Social",
    "unified": "Unified",
    "monetization": "Monetization",
    "lab": "This lab",
    "star-map": "Star map",
    "starmap": "Star map",
    "profile": "Profile",
    "quests": "Quests",
    "casino": "Casino",
    "hosting": "Hosting",
    "wallet": "Wallets",
    "wallets": "Wallets",
    "exchange": "Exchange",
    "market": "Market",
    "podcast": "Podcast",
    "news": "News",
    "stats": "Stats",
    "analytics": "Analytics",
    "monitor": "Monitor",
    "error": "Errors",
    "errors": "Errors",
    "pages": "HTML pages",
    "root": "Root",
}

_FRONTEND_SCAN_DIRS = (
    "static/js",
    "static/html",
    "static/data",
    "ops",
    "profile",
    "casino",
    "shop",
    "dashboard",
    "mobile",
)

_FRONTEND_SCAN_EXTS = {".js", ".html", ".htm", ".json", ".vue", ".ts"}
_USAGE_CACHE: dict = {"ts": 0.0, "refs": set()}
_USAGE_TTL_SEC = 60.0


def category_for(path: str) -> str:
    """First meaningful segment under /api/ (or /vidgenerator/api/)."""
    raw = path or "/"
    for prefix in ("/vidgenerator/api/", "/api/"):
        if raw.startswith(prefix):
            rest = raw[len(prefix) :].strip("/")
            head = rest.split("/", 1)[0] if rest else "root"
            return head or "root"
    if raw.startswith("/vidgenerator/"):
        rest = raw[len("/vidgenerator/") :].strip("/")
        return (rest.split("/", 1)[0] if rest else "pages") or "pages"
    rest = raw.strip("/")
    return (rest.split("/", 1)[0] if rest else "root") or "root"


def label_for(category: str) -> str:
    if category in _LABELS:
        return _LABELS[category]
    return category.replace("-", " ").replace("_", " ").title()


def path_params(path: str) -> list:
    return _PARAM.findall(path or "")


def is_try_safe(method: str, path: str) -> bool:
    return method == "GET" and "<" not in (path or "")


def normalize_category(category: str) -> str:
    return _ALIASES.get(category, category)


def canonical_api_path(path: str) -> str:
    """Prefer /api/... over /vidgenerator/api/... for dedupe keys."""
    raw = (path or "").split("?", 1)[0]
    if raw.startswith("/vidgenerator/api/"):
        return "/api/" + raw[len("/vidgenerator/api/") :]
    return raw


def is_api_path(path: str) -> bool:
    raw = path or ""
    return raw.startswith("/api/") or raw.startswith("/vidgenerator/api/")


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _normalize_frontend_ref(raw: str) -> str:
    path = (raw or "").strip().split("?", 1)[0]
    if path.startswith("/vidgenerator/api/"):
        path = "/api/" + path[len("/vidgenerator/api/") :]
    # Collapse simple template literals / concat leftovers
    path = path.replace("${", "{")
    return path


def scan_frontend_api_refs(root: Optional[str] = None) -> Set[str]:
    """Collect /api/... string literals from frontend sources (best-effort)."""
    base = root or _repo_root()
    refs: Set[str] = set()
    for rel in _FRONTEND_SCAN_DIRS:
        folder = os.path.join(base, rel.replace("/", os.sep))
        if not os.path.isdir(folder):
            continue
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames[:] = [
                d
                for d in dirnames
                if d not in (".git", "__pycache__", "node_modules", ".venv")
            ]
            for name in filenames:
                ext = os.path.splitext(name)[1].lower()
                if ext not in _FRONTEND_SCAN_EXTS:
                    continue
                full = os.path.join(dirpath, name)
                try:
                    with open(full, "r", encoding="utf-8", errors="ignore") as handle:
                        text = handle.read()
                except OSError:
                    continue
                for match in _FRONTEND_API_RE.finditer(text):
                    refs.add(_normalize_frontend_ref(match.group(1)))
    # Also scan a sample of root hub pages (index.html under top-level dirs).
    try:
        for name in os.listdir(base):
            if name.startswith(".") or name in ("backend", "scripts", "tests", "docs", "external"):
                continue
            page = os.path.join(base, name, "index.html")
            if not os.path.isfile(page):
                continue
            try:
                with open(page, "r", encoding="utf-8", errors="ignore") as handle:
                    text = handle.read()
            except OSError:
                continue
            for match in _FRONTEND_API_RE.finditer(text):
                refs.add(_normalize_frontend_ref(match.group(1)))
    except OSError:
        pass
    return refs


def _cached_frontend_refs() -> Set[str]:
    now = time.time()
    if _USAGE_CACHE["refs"] and (now - float(_USAGE_CACHE["ts"])) < _USAGE_TTL_SEC:
        return _USAGE_CACHE["refs"]  # type: ignore[return-value]
    refs = scan_frontend_api_refs()
    _USAGE_CACHE["refs"] = refs
    _USAGE_CACHE["ts"] = now
    return refs


def _path_pattern(path: str) -> re.Pattern:
    """Turn a Flask rule into a regex that matches concrete frontend URLs."""
    canon = canonical_api_path(path)
    parts = []
    i = 0
    for match in _PARAM_SEGMENT.finditer(canon):
        parts.append(re.escape(canon[i : match.start()]))
        parts.append(r"[^/]+")
        i = match.end()
    parts.append(re.escape(canon[i:]))
    return re.compile("^" + "".join(parts) + "$")


def path_is_used(path: str, refs: Iterable[str]) -> bool:
    """True when any frontend API string matches this registered route."""
    pattern = _path_pattern(path)
    for ref in refs:
        if pattern.match(ref):
            return True
        # Prefix match for parameterized routes referenced without params filled.
        canon = canonical_api_path(path)
        static_prefix = _PARAM_SEGMENT.split(canon)[0].rstrip("/")
        if static_prefix and ref.startswith(static_prefix):
            return True
    return False


def build_catalog(
    rules,
    *,
    api_only: bool = True,
    prefer_canonical: bool = True,
    usage_refs: Optional[Set[str]] = None,
) -> dict:
    """Build ordered category catalog.

    rules: iterable of objects with .rule and .methods, or (path, methods) tuples.
    """
    seen = set()
    endpoints = []
    for rule in rules:
        if isinstance(rule, tuple):
            path, methods = rule
        else:
            path = str(getattr(rule, "rule", ""))
            methods = getattr(rule, "methods", []) or []
        if not path or path.startswith("/static"):
            continue
        if api_only and not is_api_path(path):
            continue
        for method in methods:
            method = str(method).upper()
            if method in ("HEAD", "OPTIONS"):
                continue
            key = (method, path)
            if key in seen:
                continue
            seen.add(key)
            category = normalize_category(category_for(path))
            endpoints.append(
                {
                    "method": method,
                    "path": path,
                    "category": category,
                    "params": path_params(path),
                    "try_safe": is_try_safe(method, path),
                }
            )

    if prefer_canonical:
        by_key = {}
        for row in endpoints:
            key = (row["method"], canonical_api_path(row["path"]))
            existing = by_key.get(key)
            if existing is None:
                by_key[key] = row
                continue
            # Prefer shorter /api/... path over /vidgenerator/api/...
            if len(row["path"]) < len(existing["path"]):
                by_key[key] = row
        endpoints = list(by_key.values())

    refs = usage_refs if usage_refs is not None else _cached_frontend_refs()
    used_count = 0
    for row in endpoints:
        used = path_is_used(row["path"], refs)
        row["used"] = used
        if used:
            used_count += 1

    counts = defaultdict(int)
    for row in endpoints:
        counts[row["category"]] += 1
    for row in endpoints:
        cat = row["category"]
        if cat not in _PINNED and counts[cat] < _MIN_STANDALONE:
            row["category"] = "more"

    counts = defaultdict(int)
    used_by_cat = defaultdict(int)
    for row in endpoints:
        counts[row["category"]] += 1
        if row.get("used"):
            used_by_cat[row["category"]] += 1

    def _cat_sort_key(key: str):
        if key == "more":
            return (10_000, 0, key)
        pinned = _PINNED.index(key) if key in _PINNED else 999
        return (pinned, -counts[key], key)

    method_order = {"GET": 0, "POST": 1, "PUT": 2, "PATCH": 3, "DELETE": 4}

    def _ep_sort_key(row: dict):
        return (
            0 if row.get("used") else 1,
            row["category"],
            method_order.get(row["method"], 9),
            row["path"],
        )

    endpoints.sort(key=_ep_sort_key)

    categories = [
        {
            "id": key,
            "label": label_for(key) if key != "more" else "More",
            "count": counts[key],
            "used_count": used_by_cat[key],
            "unused_count": counts[key] - used_by_cat[key],
        }
        for key in sorted(counts, key=_cat_sort_key)
    ]
    return {
        "success": True,
        "total": len(endpoints),
        "used_total": used_count,
        "unused_total": len(endpoints) - used_count,
        "categories": categories,
        "endpoints": endpoints,
    }


def _page_path() -> str:
    return os.path.join(_repo_root(), "api-lab", "index.html")


def _serve_page():
    path = _page_path()
    if not os.path.isfile(path):
        return Response("API Lab page missing", status=500, mimetype="text/plain")
    with open(path, encoding="utf-8") as handle:
        html = handle.read()
    response = Response(html, mimetype="text/html; charset=utf-8")
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@api_lab_bp.route("/api-lab", methods=["GET"])
@api_lab_bp.route("/api-lab/", methods=["GET"])
def api_lab_page():
    return _serve_page()


@api_lab_bp.route("/api/lab/catalog", methods=["GET"])
def api_lab_catalog():
    include_unused = (request.args.get("include_unused") or "0").strip().lower() in (
        "1",
        "true",
        "yes",
        "all",
    )
    api_only = (request.args.get("api_only") or "1").strip().lower() not in (
        "0",
        "false",
        "no",
    )
    catalog = build_catalog(
        current_app.url_map.iter_rules(),
        api_only=api_only,
    )
    query = (request.args.get("q") or "").strip().lower()
    category = (request.args.get("category") or "").strip().lower()
    rows = catalog["endpoints"]
    if not include_unused:
        rows = [row for row in rows if row.get("used")]
    if category and category != "all":
        rows = [row for row in rows if row["category"] == category]
    if query:
        rows = [
            row
            for row in rows
            if query in row["path"].lower()
            or query in row["method"].lower()
            or query in row["category"]
        ]

    # Rebuild category counts for the filtered view while preserving order.
    order = [c["id"] for c in catalog["categories"]]
    counts = defaultdict(int)
    used_by_cat = defaultdict(int)
    for row in rows:
        counts[row["category"]] += 1
        if row.get("used"):
            used_by_cat[row["category"]] += 1
    categories = [
        {
            "id": key,
            "label": label_for(key) if key != "more" else "More",
            "count": counts[key],
            "used_count": used_by_cat[key],
            "unused_count": counts[key] - used_by_cat[key],
        }
        for key in order
        if counts[key]
    ]

    filtered = dict(catalog)
    filtered["endpoints"] = rows
    filtered["total"] = len(rows)
    filtered["categories"] = categories
    filtered["include_unused"] = include_unused
    filtered["api_only"] = api_only
    filtered["filtered"] = bool(query or category or not include_unused)
    return jsonify(filtered), 200
