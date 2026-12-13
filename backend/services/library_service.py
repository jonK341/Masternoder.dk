"""Knowledge Library: loads Markdown articles from content/library and renders them.

Articles are plain Markdown files with a simple front-matter header:

    ---
    title: ...
    summary: ...
    category: mn2-basics
    tags: a, b, c
    date: 2026-12-13
    featured: true
    related_links: Label|/path/ ; Other|/other/
    related_articles: slug-one, slug-two
    sources: text ; more text
    ---
    Markdown body

The content lives in the repository (content/library), not in data/. Everything here is read-only:
pages never write to disk. The Markdown renderer is a small, dependency-free subset
(headings, paragraphs, lists, tables, blockquotes, bold/italic, inline code, links) and escapes all
HTML in the source first, so article text cannot inject markup.
"""
from __future__ import annotations

import html
import os
import re
import threading
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

CATEGORIES: List[Dict[str, str]] = [
    {"id": "mn2-basics", "name": "MN2 & masternodes basics", "icon": "🪙",
     "description": "What MN2 is, how masternodes work, and where to see the network."},
    {"id": "wallets-security", "name": "Wallets & security", "icon": "🔐",
     "description": "Wallets, keys, deposits, withdrawals and staying safe from scams."},
    {"id": "staking", "name": "Staking", "icon": "⚡",
     "description": "How staking works and how the MN2 staking pool pays rewards."},
    {"id": "using-the-site", "name": "Using the site", "icon": "🧭",
     "description": "Guides to the explorer, exchange, points, profile and other features."},
    {"id": "crypto-concepts", "name": "Crypto concepts", "icon": "⛓️",
     "description": "Blockchain basics, consensus and the ideas behind crypto."},
    {"id": "wisdom", "name": "Wisdom & clear thinking", "icon": "🦉",
     "description": "How to judge information, weigh risk and keep learning."},
]
CATEGORY_IDS = {c["id"] for c in CATEGORIES}
NEW_DAYS = 30
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")

_cache_lock = threading.Lock()
_cache: Dict[str, Any] = {"sig": None, "articles": []}


def content_dir() -> str:
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "content", "library")


# ---------------------------------------------------------------- parsing

def _split_front_matter(text: str):
    text = text.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    meta: Dict[str, str] = {}
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
        if ":" in lines[i]:
            k, v = lines[i].split(":", 1)
            meta[k.strip().lower()] = v.strip()
    if end is None:
        return {}, text
    return meta, "\n".join(lines[end + 1:])


def _csv(value: str) -> List[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _links(value: str) -> List[Dict[str, str]]:
    out = []
    for part in (value or "").split(";"):
        if "|" in part:
            label, href = part.split("|", 1)
            href = href.strip()
            if href.startswith("/") or href.startswith("https://"):
                out.append({"label": label.strip(), "href": href})
    return out


def _truthy(v: str) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "y")


def _plain_text(md: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", md)
    s = re.sub(r"[#>*_`|-]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _load_file(path: str) -> Optional[Dict[str, Any]]:
    slug = os.path.splitext(os.path.basename(path))[0]
    if not _SLUG_RE.match(slug):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return None
    meta, body = _split_front_matter(raw)
    category = meta.get("category", "using-the-site")
    if category not in CATEGORY_IDS:
        category = "using-the-site"
    words = len(_plain_text(body).split())
    return {
        "slug": slug,
        "url": f"/library/{slug}",
        "title": meta.get("title") or slug.replace("-", " ").title(),
        "summary": meta.get("summary", ""),
        "category": category,
        "tags": _csv(meta.get("tags", "")),
        "date": meta.get("date", ""),
        "updated": meta.get("updated", "") or meta.get("date", ""),
        "featured": _truthy(meta.get("featured", "")),
        "new_flag": _truthy(meta.get("new", "")),
        "related_links": _links(meta.get("related_links", "")),
        "related_articles": _csv(meta.get("related_articles", "")),
        "sources": [s.strip() for s in meta.get("sources", "").split(" ; ") if s.strip()],
        "body_md": body.strip(),
        "reading_minutes": max(1, round(words / 200)),
    }


def _signature(d: str):
    sig = []
    try:
        for name in sorted(os.listdir(d)):
            if name.endswith(".md"):
                st = os.stat(os.path.join(d, name))
                sig.append((name, st.st_mtime_ns, st.st_size))
    except OSError:
        pass
    return tuple(sig)


def load_articles(force: bool = False) -> List[Dict[str, Any]]:
    d = content_dir()
    sig = _signature(d)
    with _cache_lock:
        if not force and _cache["sig"] == sig:
            return list(_cache["articles"])
    articles = []
    for name, _, _ in sig:
        a = _load_file(os.path.join(d, name))
        if a:
            articles.append(a)
    articles.sort(key=lambda a: (a["date"], a["title"]), reverse=True)
    with _cache_lock:
        _cache["sig"] = sig
        _cache["articles"] = articles
    return list(articles)


def _is_new(a: Dict[str, Any], today: Optional[date] = None) -> bool:
    if a.get("new_flag"):
        return True
    try:
        d = date.fromisoformat(a.get("date", ""))
    except ValueError:
        return False
    today = today or date.today()
    return timedelta(0) <= today - d <= timedelta(days=NEW_DAYS)


def public_meta(a: Dict[str, Any]) -> Dict[str, Any]:
    cat = next((c for c in CATEGORIES if c["id"] == a["category"]), None)
    return {
        "slug": a["slug"], "url": a["url"], "title": a["title"], "summary": a["summary"],
        "category": a["category"], "category_name": cat["name"] if cat else a["category"],
        "category_icon": cat["icon"] if cat else "📖",
        "tags": a["tags"], "date": a["date"], "updated": a["updated"],
        "featured": a["featured"], "new": _is_new(a), "reading_minutes": a["reading_minutes"],
    }


def get_article(slug: str) -> Optional[Dict[str, Any]]:
    if not _SLUG_RE.match(slug or ""):
        return None
    for a in load_articles():
        if a["slug"] == slug:
            return a
    return None


def search(q: str = "", category: str = "", tag: str = "") -> List[Dict[str, Any]]:
    terms = [t for t in re.split(r"\s+", (q or "").lower().strip()) if t]
    tag = (tag or "").lower().strip()
    out = []
    for a in load_articles():
        if category and a["category"] != category:
            continue
        if tag and tag not in [t.lower() for t in a["tags"]]:
            continue
        if terms:
            hay_title = (a["title"] + " " + " ".join(a["tags"])).lower()
            hay_all = (hay_title + " " + a["summary"] + " " + _plain_text(a["body_md"])).lower()
            if not all(t in hay_all for t in terms):
                continue
            score = sum(3 if t in hay_title else 1 for t in terms)
        else:
            score = 0
        m = public_meta(a)
        m["_score"] = score
        out.append(m)
    if terms:
        out.sort(key=lambda m: m["_score"], reverse=True)
    for m in out:
        m.pop("_score", None)
    return out


def categories_with_counts() -> List[Dict[str, Any]]:
    arts = load_articles()
    res = []
    for c in CATEGORIES:
        res.append(dict(c, count=sum(1 for a in arts if a["category"] == c["id"])))
    return res


def related_for(a: Dict[str, Any], limit: int = 4) -> List[Dict[str, Any]]:
    by_slug = {x["slug"]: x for x in load_articles()}
    picked: List[Dict[str, Any]] = []
    for s in a["related_articles"]:
        if s in by_slug and s != a["slug"] and by_slug[s] not in picked:
            picked.append(by_slug[s])
    if len(picked) < limit:
        tags = {t.lower() for t in a["tags"]}
        scored = []
        for x in by_slug.values():
            if x["slug"] == a["slug"] or x in picked:
                continue
            score = len(tags & {t.lower() for t in x["tags"]}) + (2 if x["category"] == a["category"] else 0)
            if score:
                scored.append((score, x["title"], x))
        scored.sort(key=lambda t: (-t[0], t[1]))
        for _, _, x in scored:
            if len(picked) >= limit:
                break
            picked.append(x)
    return [public_meta(x) for x in picked[:limit]]


def neighbours(a: Dict[str, Any]):
    """Previous/next article within the same category, ordered by title."""
    same = sorted([x for x in load_articles() if x["category"] == a["category"]], key=lambda x: x["title"])
    idx = next((i for i, x in enumerate(same) if x["slug"] == a["slug"]), None)
    if idx is None:
        return None, None
    prev_ = public_meta(same[idx - 1]) if idx > 0 else None
    next_ = public_meta(same[idx + 1]) if idx < len(same) - 1 else None
    return prev_, next_


# ---------------------------------------------------------------- markdown

_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def _safe_href(href: str) -> Optional[str]:
    h = href.strip()
    if h.startswith("/") and not h.startswith("//"):
        return h
    if h.startswith("#"):
        return h
    if re.match(r"^https?://", h, re.I) or h.startswith("mailto:"):
        return h
    return None


def _inline(text: str) -> str:
    s = html.escape(text, quote=False)
    codes: List[str] = []

    def _code(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"

    s = re.sub(r"`([^`]+)`", _code, s)

    def _link(m):
        label, href = m.group(1), html.unescape(m.group(2))
        safe = _safe_href(href)
        if not safe:
            return label
        ext = ' target="_blank" rel="noopener noreferrer"' if safe.lower().startswith("http") else ""
        return f'<a href="{html.escape(safe, quote=True)}"{ext}>{label}</a>'

    s = _LINK_RE.sub(_link, s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"\x00(\d+)\x00", lambda m: f"<code>{codes[int(m.group(1))]}</code>", s)
    return s


def _slugify_heading(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def render_markdown(md: str):
    """Return (html, toc) where toc is a list of {id, text, level} for h2/h3 headings."""
    lines = (md or "").splitlines()
    out: List[str] = []
    toc: List[Dict[str, Any]] = []
    para: List[str] = []
    i = 0
    used_ids: Dict[str, int] = {}

    def flush_para():
        if para:
            out.append("<p>" + _inline(" ".join(x.strip() for x in para)) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            flush_para()
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            flush_para()
            level = max(2, min(len(m.group(1)), 4))  # article title is the h1
            text = m.group(2).strip()
            hid = _slugify_heading(text)
            if hid in used_ids:
                used_ids[hid] += 1
                hid = f"{hid}-{used_ids[hid]}"
            else:
                used_ids[hid] = 0
            out.append(f'<h{level} id="{hid}">{_inline(text)}</h{level}>')
            if level in (2, 3):
                toc.append({"id": hid, "text": text, "level": level})
            i += 1
            continue
        if stripped.startswith(">"):
            flush_para()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out.append("<blockquote><p>" + _inline(" ".join(quote)) + "</p></blockquote>")
            continue
        if re.match(r"^[-*]\s+", stripped):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^[-*]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*]\s+", "", lines[i].strip()))
                i += 1
            out.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + "</ul>")
            continue
        if re.match(r"^\d+[.)]\s+", stripped):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^\d+[.)]\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+[.)]\s+", "", lines[i].strip()))
                i += 1
            out.append("<ol>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + "</ol>")
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?[\s:|-]+\|?$", lines[i + 1].strip()) and "-" in lines[i + 1]:
            flush_para()
            def cells(row):
                row = row.strip()
                if row.startswith("|"):
                    row = row[1:]
                if row.endswith("|"):
                    row = row[:-1]
                return [c.strip() for c in row.split("|")]
            head = cells(stripped)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            t = ['<div class="lib-table-wrap"><table><thead><tr>']
            t += [f"<th>{_inline(c)}</th>" for c in head]
            t.append("</tr></thead><tbody>")
            for r in rows:
                t.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table></div>")
            out.append("".join(t))
            continue
        if re.match(r"^(-{3,}|\*{3,})$", stripped):
            flush_para()
            out.append("<hr>")
            i += 1
            continue
        para.append(line)
        i += 1
    flush_para()
    return "\n".join(out), toc
