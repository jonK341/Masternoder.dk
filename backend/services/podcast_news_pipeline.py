"""Podcast / news pipeline — orchestration.

collect facts -> write report -> write episode script -> TTS audio -> publish
(news page, platform news feed, podcast episode list, RSS).

Safety:
  * run_pipeline() is a dry run by default: nothing is written or published.
  * publish=True is refused unless PODCAST_NEWS_PIPELINE_ENABLED is set to 1/true/yes.
    It is OFF by default, so the scheduler entry (agent cron job "podcast_news_pipeline")
    does nothing until someone turns it on.
  * One report and one episode per 12-hour edition: 06:00 and 18:00 Europe/Copenhagen
    (ids report-YYYYMMDD-morning|evening / briefing-YYYYMMDD-morning|evening).
  * No audio -> no episode. The report is still published and the problem is returned in "warnings".
  * Too few live sources -> nothing is written. The pipeline never fills gaps with invented facts.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from backend.services import podcast_news_sources as sources
from backend.services import podcast_news_writer as writer

try:  # advisory cross-process lock; absent on Windows
    import fcntl  # type: ignore
except Exception:  # pragma: no cover
    fcntl = None  # type: ignore

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ARTICLES_FILE = os.path.join(_BASE, "data", "podcast_news_articles.json")
_RUN_LOG = os.path.join(_BASE, "logs", "podcast_news_pipeline.jsonl")
_LOCK = threading.RLock()
MAX_ARTICLES = 90
EPISODE_CHANNEL = "masternoder-main"
ENABLE_ENV = "PODCAST_NEWS_PIPELINE_ENABLED"


def pipeline_enabled() -> bool:
    return str(os.environ.get(ENABLE_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


def _iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- article store

class _FileLock:
    def __init__(self, path: str):
        self.path = path + ".lock"
        self.fh = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        if fcntl:
            self.fh = open(self.path, "w")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()


def _read_articles(path: Optional[str] = None) -> List[Dict[str, Any]]:
    try:
        with open(path or _ARTICLES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        arts = data.get("articles") if isinstance(data, dict) else None
        return list(arts) if isinstance(arts, list) else []
    except Exception:
        return []


def _write_articles(arts: List[Dict[str, Any]], path: Optional[str] = None) -> None:
    p = path or _ARTICLES_FILE
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"articles": arts[:MAX_ARTICLES], "updated_at": _iso()}, f, indent=2)
    os.replace(tmp, p)


def list_articles(limit: int = 10, path: Optional[str] = None) -> List[Dict[str, Any]]:
    arts = sorted(_read_articles(path), key=lambda a: a.get("published_at") or "", reverse=True)
    return arts[: max(1, min(int(limit or 10), MAX_ARTICLES))]


def get_article(article_id: str, path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    return next((a for a in _read_articles(path) if a.get("id") == article_id), None)


def save_article(article: Dict[str, Any], path: Optional[str] = None) -> None:
    p = path or _ARTICLES_FILE
    with _LOCK, _FileLock(p):
        arts = [a for a in _read_articles(p) if a.get("id") != article["id"]]
        arts.insert(0, article)
        arts.sort(key=lambda a: a.get("published_at") or "", reverse=True)
        _write_articles(arts, p)


# --------------------------------------------------------------------------- run

def _log(record: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_RUN_LOG), exist_ok=True)
        with open(_RUN_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except Exception:
        pass


def build_artifacts(facts: Dict[str, Any], *, use_llm: bool = True, llm: Optional[Callable] = None) -> Dict[str, Any]:
    """Facts -> article + script + speech text (no side effects)."""
    article = writer.write_article(facts, llm=llm, use_llm=use_llm)
    script = writer.write_script(facts, article, llm=llm, use_llm=use_llm)
    sid = facts.get("slot_id") or facts["date"].replace("-", "")
    return {
        "slot_id": sid,
        "article_id": f"report-{sid}",
        "episode_id": f"briefing-{sid}",
        "article": article,
        "script": script,
        "speech_text": writer.speech_text(script["segments"]),
        "chapters": writer.chapters_for(script["segments"]),
        "duration_sec": writer.estimate_duration_sec(script["segments"]),
    }


def write_review_files(out_dir: str, facts: Dict[str, Any], art: Dict[str, Any]) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    date = art["slot_id"]
    files = {
        f"news-article-{date}.md": writer.article_markdown(art["article"], facts),
        f"episode-script-{date}.md": writer.script_markdown(art["script"], art["article"]["title"]),
        f"facts-{date}.json": json.dumps(
            {k: v for k, v in facts.items() if k != "digest"} | {"digest": facts.get("digest")}, indent=2, sort_keys=True),
    }
    paths = []
    for name, body in files.items():
        p = os.path.join(out_dir, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        paths.append(p)
    return paths


def run_pipeline(
    *,
    publish: bool = False,
    with_audio: bool = True,
    force: bool = False,
    use_llm: bool = True,
    llm: Optional[Callable] = None,
    facts: Optional[Dict[str, Any]] = None,
    base_url: Optional[str] = None,
    http_get: Optional[Callable[[str], Any]] = None,
    changes_fn: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    audio_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    encode_profile: str = "premium",
    out_dir: Optional[str] = None,
    articles_path: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    if publish and not pipeline_enabled():
        return {"success": False, "error": "pipeline_disabled",
                "hint": f"set {ENABLE_ENV}=1 to allow publishing; dry runs (publish=False) always work"}

    if facts is None:
        if publish and not force:  # cheap exit: this 12-hour edition is already out, do not even collect
            cur = sources.slot_for(now or datetime.now(timezone.utc))
            if get_article(f"report-{cur['slot_id']}", articles_path):
                return {"success": True, "published": False, "skipped": "already_published", "slot_id": cur["slot_id"]}
        facts = sources.collect_facts(base_url, http_get=http_get, changes_fn=changes_fn, now=now)
    if not sources.has_enough_facts(facts):
        res = {"success": False, "error": "insufficient_facts", "sources": facts.get("sources")}
        _log({"at": _iso(), "publish": publish, **res})
        return res

    art = build_artifacts(facts, use_llm=use_llm, llm=llm)
    result: Dict[str, Any] = {
        "success": True, "published": False, "dry_run": not publish,
        "article_id": art["article_id"], "episode_id": art["episode_id"],
        "title": art["article"]["title"], "article_writer": art["article"]["writer"],
        "script_writer": art["script"]["writer"], "duration_sec_estimate": art["duration_sec"],
        "sources": facts.get("sources"), "warnings": [],
    }
    for k in ("article", "script"):
        if art[k].get("note"):
            result["warnings"].append(f"{k}:{art[k]['note']}")
    if out_dir:
        result["files"] = write_review_files(out_dir, facts, art)
    if not publish:
        return result

    if get_article(art["article_id"], articles_path) and not force:
        result.update(skipped="already_published")
        return result

    published_at = _iso()
    episode: Optional[Dict[str, Any]] = None
    if with_audio:
        try:
            if audio_fn is None:
                from backend.services.podcast_encode_service import generate_episode_audio as audio_fn  # type: ignore
            audio = audio_fn(art["speech_text"], profile=encode_profile, episode_id=art["episode_id"])
        except Exception as exc:
            audio = {"success": False, "error": str(exc)[:120]}
        if audio.get("success") and audio.get("audio_url"):
            episode = {
                "id": art["episode_id"], "channel_id": EPISODE_CHANNEL,
                "title": f"{writer.SHOW_NAME}, {writer.edition_name(facts)} edition: {writer.pretty_date(facts['date'])}",
                "description": art["article"]["summary"],
                "duration_sec": art["duration_sec"], "audio_url": audio["audio_url"],
                "published_at": published_at, "view_count": 0, "play_count": 0, "share_count": 0,
                "premium": False, "shop_item_id": None, "generator_intelligence": True,
                "encode_profile": encode_profile, "assigned_agent": "reporter_agent",
                "tags": ["news", "daily-briefing", "mn2", "platform", writer.edition_name(facts)],
                "platform_links": {}, "article_id": art["article_id"],
                "transcript": "\n\n".join(seg["text"] for seg in art["script"]["segments"]),  # readable text, not the TTS spelling
                "chapters": art["chapters"],
                "source_digest": facts.get("digest"), "writer": art["script"]["writer"],
            }
        else:
            result["warnings"].append("audio_failed:" + str(audio.get("error"))[:80] + " (report published without an episode)")
    else:
        result["warnings"].append("audio_skipped")

    article_rec = {
        "id": art["article_id"], "title": art["article"]["title"], "summary": art["article"]["summary"],
        "sections": art["article"]["sections"], "date": facts["date"], "published_at": published_at,
        "episode_id": episode["id"] if episode else None, "writer": art["article"]["writer"],
        "source_digest": facts.get("digest"), "sources_ok": facts.get("source_ok"),
        "as_of": facts.get("as_of"), "slot": facts.get("slot"), "slot_id": art["slot_id"],
    }
    save_article(article_rec, articles_path)
    if episode:
        from backend.services.podcast_service import add_episode
        add_episode(episode)
    try:
        from backend.services.platform_news_publish import publish as publish_news
        publish_news(item_id=art["article_id"], title=article_rec["title"], summary=article_rec["summary"],
                     channel="podcast", href=f"/news#{art['article_id']}")
    except Exception as exc:
        result["warnings"].append(f"platform_news_failed:{str(exc)[:80]}")
    try:
        opener = (art["script"]["segments"][0]["text"].split(". ")[0] + ".")[:200]
        sources.save_state(facts, opener=opener)
    except Exception as exc:
        result["warnings"].append(f"state_not_saved:{str(exc)[:80]}")

    result.update(published=True, episode_published=bool(episode), audio_url=(episode or {}).get("audio_url"))
    _log({"at": published_at, "article_id": art["article_id"], "episode": bool(episode),
          "writer": art["article"]["writer"], "digest": facts.get("digest"), "warnings": result["warnings"]})
    return result


def _run_locked() -> Dict[str, Any]:
    """Run once; skip if another process is already running the pipeline."""
    lock_path = os.path.join(_BASE, "data", "podcast_news_pipeline.run")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    fh = open(lock_path, "w")
    try:
        if fcntl:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return {"success": True, "skipped": "already_running"}
        try:
            res = run_pipeline(publish=True)
        except Exception as exc:  # never let the background thread die silently
            res = {"success": False, "error": f"pipeline_crashed:{str(exc)[:120]}"}
        _log({"at": _iso(), "scheduled": True, "result": {k: res.get(k) for k in ("success", "error", "skipped", "published", "article_id")}})
        return res
    finally:
        fh.close()


def run_scheduled(background: bool = True) -> Dict[str, Any]:
    """Entry point for the agent cron job. Does nothing while the pipeline is disabled.

    The run (LLM + TTS + encode) can take minutes, longer than a web request should, so by default
    it runs in a background thread and the cron request returns at once.
    """
    if not pipeline_enabled():
        return {"success": True, "skipped": "disabled", "hint": f"{ENABLE_ENV}=1 enables it"}
    if not background:
        return _run_locked()
    threading.Thread(target=_run_locked, name="podcast-news-pipeline", daemon=True).start()
    return {"success": True, "started": True, "check": "/api/podcast/news-pipeline/status"}


def status() -> Dict[str, Any]:
    arts = list_articles(1)
    last = arts[0] if arts else None
    return {
        "success": True, "enabled": pipeline_enabled(), "schedule": "agent cron job podcast_news_pipeline",
        "cadence": "every 12 hours: 06:00 and 18:00 Europe/Copenhagen", "llm": writer.llm_status(),
        "articles": len(_read_articles()),
        "last_article": {k: last.get(k) for k in ("id", "title", "published_at", "episode_id", "writer")} if last else None,
    }
