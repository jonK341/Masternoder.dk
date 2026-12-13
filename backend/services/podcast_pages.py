"""Server-rendered podcast pages (no JavaScript needed, readable with screen readers).

  /podcast/episode/<id>   audio, transcript (one headed section per chapter), link to the report
  /podcast/report/<id>    the written daily report

Plain semantic HTML: lang attribute, one h1, landmarks (header, nav, main, article, footer), a skip link,
real headings, <time>, alt text on images, and an audio element with a download link as fallback.
All dynamic text goes through html.escape.
"""
from __future__ import annotations

from html import escape
from typing import Any, Dict, List, Optional, Tuple

_SITE = "https://masternoder.dk"

_CSS = (
    "body{font-family:system-ui,Arial,sans-serif;line-height:1.6;max-width:46rem;margin:0 auto;padding:1rem;"
    "color:#111;background:#fff}a{color:#0b5cad}.skip{position:absolute;left:-999px}.skip:focus{left:0;background:#ff0;padding:.5rem}"
    "nav ul{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:1rem}audio{width:100%}img{max-width:12rem;height:auto}"
    "h2{margin-top:2rem}.meta{color:#444}"
)


def _layout(title: str, description: str, body: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape(title)} - MasterNoder</title>\n"
        f'<meta name="description" content="{escape(description[:200], quote=True)}">\n'
        f"<style>{_CSS}</style>\n</head>\n<body>\n"
        '<a class="skip" href="#main">Skip to main content</a>\n'
        "<header><p><strong>MasterNoder Podcast</strong></p>\n"
        '<nav aria-label="Site"><ul><li><a href="/">Home</a></li><li><a href="/podcast">Podcast</a></li>'
        '<li><a href="/news">News</a></li><li><a href="/api/podcast/rss.xml">RSS feed</a></li></ul></nav></header>\n'
        f'<main id="main">\n{body}\n</main>\n'
        "<footer><p>Free for everyone. Numbers in daily briefings are read from the live site when they are written. "
        "Not financial advice.</p></footer>\n</body>\n</html>\n"
    )


def _not_found(what: str) -> Tuple[str, int]:
    body = f"<h1>{escape(what)} not found</h1>\n<p><a href=\"/podcast\">Back to the podcast</a></p>"
    return _layout(f"{what} not found", what, body), 404


def _paragraphs(text: str) -> List[str]:
    return [p.strip() for p in (text or "").replace("\r", "").split("\n\n") if p.strip()]


def _fmt_duration(sec: Any) -> str:
    try:
        sec = int(sec)
    except Exception:
        return ""
    return f"{sec // 60} min {sec % 60:02d} s" if sec >= 60 else f"{sec} s"


def render_episode_page(episode_id: str) -> Tuple[str, int]:
    from backend.services.podcast_service import get_episode, get_channel
    from backend.services.podcast_expansions_service import get_episode_transcript, get_episode_chapters
    ep = get_episode(episode_id)
    if not ep:
        return _not_found("Episode")
    ch = get_channel(ep.get("channel_id") or "") or {}
    tr = get_episode_transcript(episode_id)
    chapters = (get_episode_chapters(episode_id) or {}).get("chapters") or []
    paras = _paragraphs(tr.get("transcript") or "")
    published = str(ep.get("published_at") or "")
    title = ep.get("title") or episode_id
    audio = f"/api/podcast/episodes/{episode_id}/audio"

    parts: List[str] = ["<article>", f"<header><h1>{escape(title)}</h1>"]
    meta = []
    if published:
        meta.append(f'<time datetime="{escape(published, quote=True)}">{escape(published[:10])}</time>')
    if ch.get("name"):
        meta.append(escape(ch["name"]))
    dur = _fmt_duration(ep.get("duration_sec"))
    if dur:
        meta.append(f"Length about {escape(dur)}")
    if meta:
        parts.append(f'<p class="meta">{" · ".join(meta)}</p>')
    parts.append("</header>")
    if ch.get("cover_url"):
        parts.append(f'<img src="{escape(ch["cover_url"], quote=True)}" width="192" height="192" '
                     f'alt="Cover art for {escape(ch.get("name") or "MasterNoder Podcast", quote=True)}">')
    if ep.get("description"):
        parts.append(f"<p>{escape(ep['description'])}</p>")
    parts.append('<section aria-labelledby="listen"><h2 id="listen">Listen</h2>')
    parts.append(f'<audio controls preload="none" src="{escape(audio, quote=True)}" aria-label="Audio of {escape(title, quote=True)}">'
                 f'Your browser does not play audio here. <a href="{escape(audio, quote=True)}">Download the audio</a>.</audio>')
    parts.append(f'<p><a href="{escape(audio, quote=True)}">Download the audio file</a></p></section>')

    parts.append('<section aria-labelledby="transcript"><h2 id="transcript">Transcript</h2>')
    if tr.get("auto_generated"):
        parts.append("<p><em>A full transcript is not available for this older episode. This is an automatic summary.</em></p>")
    paired = bool(chapters) and len(chapters) == len(paras) and not tr.get("auto_generated")
    for i, para in enumerate(paras):
        if paired:
            parts.append(f"<h3>{escape(str(chapters[i].get('title') or ''))}</h3>")
        parts.append(f"<p>{escape(para)}</p>")
    parts.append("</section>")
    if ep.get("article_id"):
        parts.append(f'<p><a href="/podcast/report/{escape(str(ep["article_id"]), quote=True)}">Read the written report for this episode</a></p>')
    parts.append("</article>")
    return _layout(title, ep.get("description") or title, "\n".join(parts)), 200


def render_report_page(article_id: str) -> Tuple[str, int]:
    from backend.services.podcast_news_pipeline import get_article
    art = get_article(article_id)
    if not art:
        return _not_found("Report")
    parts = ["<article>", f"<header><h1>{escape(art.get('title') or article_id)}</h1>"]
    if art.get("published_at"):
        parts.append(f'<p class="meta"><time datetime="{escape(str(art["published_at"]), quote=True)}">'
                     f'{escape(str(art["published_at"])[:10])}</time></p>')
    parts.append("</header>")
    if art.get("summary"):
        parts.append(f"<p><em>{escape(art['summary'])}</em></p>")
    for sec in art.get("sections") or []:
        parts.append(f"<section><h2>{escape(str(sec.get('heading') or ''))}</h2><p>{escape(str(sec.get('text') or ''))}</p></section>")
    if art.get("episode_id"):
        parts.append(f'<p><a href="/podcast/episode/{escape(str(art["episode_id"]), quote=True)}">Listen to the episode and read its transcript</a></p>')
    parts.append("</article>")
    return _layout(art.get("title") or "Report", art.get("summary") or "", "\n".join(parts)), 200
