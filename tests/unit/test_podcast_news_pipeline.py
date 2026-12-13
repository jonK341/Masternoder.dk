"""Tests for the podcast news pipeline: sources, writer, pipeline, RSS, TTS chunking, routes, scheduler."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import wave
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import pytest

from tests.unit.test_utils import ensure_project_root

ensure_project_root()

from backend.services import podcast_news_pipeline as pipe  # noqa: E402
from backend.services import podcast_news_sources as src  # noqa: E402
from backend.services import podcast_news_writer as wr  # noqa: E402

NOW = datetime(2026, 12, 13, 5, 10, tzinfo=timezone.utc)  # 06:10 Copenhagen = morning edition

CHAIN = {"block_height": 1122982, "circulating_supply": 106149009.098, "connections": 10, "difficulty": 181007.127,
         "masternode_count": 81, "mn2_usd_price": 3.9263957, "network_hashps": 12300973284235,
         "pool_apr_percent": 8.0, "pool_total_staked": 5999.9492694, "success": True,
         "daemon": {"subversion": "/MasterNoder2 Core:1.3.1.1/"}, "staking_health": {"status": "active", "mature_balance": 39174.99},
         "p2p": {"open_listings": 0, "p2p_volume_usd_24h": 0.0, "mn2_traded_24h": 0.0},
         "onramp": {"funded_orders": 0, "onramp_volume_usd_24h": 0.0, "open_orders": 0}}
HISTORY = {"history": [
    {"ts": "2026-12-12T03:20:00Z", "block_height": 1121546, "mn2_usd_price": 3.88},
    {"ts": "2026-12-12T15:20:00Z", "block_height": 1122200, "mn2_usd_price": 3.90},
    {"ts": "2026-12-13T03:00:00Z", "block_height": 1122982, "mn2_usd_price": 3.9263957},
]}
ECONOMY = {"ok": True, "users_tracked": 11, "views_total": 223, "house_revenue_mn2": 0.27, "viewers_live": 0,
           "earn_rules": {"daily_cap_mn2": 0.15, "pledge_yield_bps": 800},
           "weekly_highscore": [{"user_id": "secret_name_1", "weekly_earned_mn2": 0.071},
                                {"user_id": "secret_name_2", "weekly_earned_mn2": 0.0}],
           "activity": [{"user_id": "secret_name_3"}]}
EXCHANGE = {"success": True, "asset_count": 25, "paper_mode": False, "quote_currencies": ["MN2", "USDT"],
            "mn2_pool": {"tradeable_pairs": ["MN2/USDT"], "pool_assets": {"MN2": 123.0}, "pool_user_id": "exchange_sales_pool"}}
NFT_CAT = {"secondary_fee_percent": 5, "skus": [
    {"name": "Block Smile", "series": "Gallery", "rarity": "rare", "price_usd": 4.99, "supply": 50, "minted": 2},
    {"name": "Vault Holo", "series": "Vault", "rarity": "epic", "price_usd": 9.99, "supply": 25, "minted": 1}]}
NFT_LIST = {"listings": [{"status": "open", "price_coins": 499, "seller_id": "agent:x"}, {"status": "open", "price_coins": 199}]}
NEWS = {"news": [
    {"id": "casino-1", "title": "Tournament live", "summary": "x", "date": "2026-12-12", "channel": "casino"},
    {"id": "feat-1", "title": "New NFT gallery opens", "summary": "Browse editions.", "date": "2026-12-12", "channel": "feature"},
    {"id": "old-1", "title": "Ancient", "summary": "x", "date": "2026-01-01", "channel": "feature"}]}
CHANGES = [{"pr": 210, "title": "Portal: consolidate overlapping pages", "date": "2026-12-13"},
           {"pr": 209, "title": "economy: fix economy only working once", "date": "2026-12-13"}]


def fake_get(url: str):
    table = {"/api/mn2/network-overview": CHAIN, "/api/mn2/network-history": HISTORY, "/api/economy/monitor": ECONOMY,
             "/api/exchange/health": EXCHANGE, "/api/nft/catalog": NFT_CAT, "/api/nft/listings": NFT_LIST}
    for path, body in table.items():
        if url.endswith(path):
            return body
    if "/api/news/platform" in url:
        return NEWS
    raise RuntimeError("unexpected url " + url)


@pytest.fixture
def facts():
    return src.collect_facts("http://x", http_get=fake_get, changes_fn=lambda: list(CHANGES), now=NOW, state={})


# ------------------------------------------------------------------ sources

def test_collect_facts_whitelists_and_hides_private_data(facts):
    blob = json.dumps(facts)
    assert facts["chain"]["block_height"] == 1122982
    assert facts["history"]["blocks_in_window"] == 1436
    assert facts["economy"]["weekly_earners"] == 1
    assert facts["nft"]["total_minted"] == 3 and facts["nft"]["floor_price_coins"] == 199
    assert [n["id"] for n in facts["news"]] == ["feat-1"]  # casino and stale items dropped
    for private in ("secret_name_", "mature_balance", "pool_assets", "exchange_sales_pool", "agent:x"):
        assert private not in blob
    assert src.has_enough_facts(facts)
    assert facts["explainer"]["text"]


def test_failed_source_is_left_out_not_invented():
    def flaky(url):
        if "exchange" in url or "nft" in url:
            raise TimeoutError("slow")
        return fake_get(url)
    f = src.collect_facts("http://x", http_get=flaky, changes_fn=lambda: [], now=NOW, state={})
    assert f["sources"]["exchange"]["ok"] is False and "exchange" not in f
    assert "nft" not in f
    assert src.has_enough_facts(f)
    only_chain = src.collect_facts("http://x", http_get=lambda u: CHAIN if "overview" in u else (_ for _ in ()).throw(OSError("down")),
                                   changes_fn=lambda: (_ for _ in ()).throw(OSError("no git")), now=NOW, state={})
    assert not src.has_enough_facts(only_chain)


@pytest.mark.parametrize("title,expected", [
    ("feat(portal): consolidate overlapping pages (#210)", "Portal: consolidate overlapping pages"),
    ("limb packs: keep pack list in list_packs() response (fixes /api/economy/snapshot 500)", "limb packs: keep pack list in list packs response"),
    ("rotate deploy secret", None),
    ("fix: wallet sweep after theft", None),
    ("Add SSH key handling", None),
    ("security: harden login", None),
])
def test_public_change_title(title, expected):
    assert src.public_change_title(title) == expected


def test_collect_changes_parses_git_log_and_filters():
    class P:
        returncode = 0
        stdout = ("a1\x1f2026-12-13\x1fMerge pull request #210 from x/y\x1ffeat(portal): consolidate pages\n\x1e"
                  "a2\x1f2026-12-12\x1fMerge pull request #205 from x/z\x1fsweep stolen funds\n\x1e"
                  "a3\x1f2026-12-11\x1fMerge branch main\x1f\x1e")
    out = src.collect_changes(run=lambda *a, **k: P(), now=NOW)
    assert out == [{"pr": 210, "title": "Portal: consolidate pages", "date": "2026-12-13"}]


def test_since_last_memory(facts):
    prev = {"as_of": "2026-12-12T05:10:00Z", "block_height": 1121982, "mn2_usd_price": 3.8, "masternode_count": 80, "nft_minted": 1}
    d = src.since_last(facts, prev)
    assert d["hours"] == 24.0 and d["blocks"] == 1000 and d["masternode_delta"] == 1 and d["nft_minted_delta"] == 2
    assert src.since_last(facts, {}) == {}


def test_state_roundtrip(tmp_path, facts):
    p = str(tmp_path / "state.json")
    src.save_state(facts, p)
    assert src.load_state(p)["block_height"] == 1122982


def test_ungrounded_numbers_detects_invented_values(facts):
    assert src.ungrounded_numbers("Block 1,122,982 with 81 masternodes at $3.93", facts) == []
    assert src.ungrounded_numbers("Price will hit 12.50 and 4,242 nodes", facts) == ["12.50", "4,242"]


# ------------------------------------------------------------------ writer

def test_template_output_is_fully_grounded_for_every_explainer(facts):
    for day in range(len(src.EXPLAINERS)):
        f = dict(facts, explainer=src.EXPLAINERS[day])
        art = wr.template_article(f)
        script = wr.template_script(f, art)
        text = " ".join([art["title"], art["summary"]] + [s["text"] for s in art["sections"]] + [s["text"] for s in script["segments"]])
        assert wr.validate_text(text, f) is None, src.ungrounded_numbers(text, f)
        assert [s["id"] for s in art["sections"]] == ["chain", "changes", "money", "nft", "headlines", "explainer"]
        assert script["segments"][0]["id"] == "intro" and script["segments"][-1]["id"] == "outro"


def test_template_skips_sections_without_facts(facts):
    f = {k: v for k, v in facts.items() if k not in ("nft", "economy", "exchange", "news", "changes")}
    ids = [s["id"] for s in wr.template_article(f)["sections"]]
    assert ids == ["chain", "explainer"]


def _llm_returning(obj):
    return lambda system, prompt, max_tokens: obj if isinstance(obj, str) else json.dumps(obj)


GOOD_ARTICLE = {"title": "Quiet day on the chain", "summary": "Block 1,122,982 and 81 masternodes.",
                "sections": [{"id": "chain", "heading": "Chain", "text": "The chain is at block 1,122,982 with 81 masternodes."},
                             {"id": "nft", "heading": "NFT", "text": "There are 2 editions and 3 minted items."}]}


def test_llm_article_accepted_when_grounded(facts):
    out = wr.write_article(facts, llm=_llm_returning(GOOD_ARTICLE))
    assert out["writer"] == "llm" and out["title"] == "Quiet day on the chain"


@pytest.mark.parametrize("mutate,reason", [
    (lambda a: a["sections"][0].update(text="The chain is at block 9,999,999."), "ungrounded_numbers"),
    (lambda a: a["sections"][0].update(text="This will go to the moon with 81 masternodes."), "banned_phrase"),
])
def test_llm_article_rejected_and_falls_back(facts, mutate, reason):
    bad = json.loads(json.dumps(GOOD_ARTICLE))
    mutate(bad)
    out = wr.write_article(facts, llm=_llm_returning(bad))
    assert out["writer"] == "template" and reason in out["note"]


def test_llm_failures_fall_back(facts):
    assert wr.write_article(facts, llm=_llm_returning("not json at all"))["note"] == "llm_unusable"
    def boom(*a):
        raise RuntimeError("provider down")
    assert wr.write_article(facts, llm=boom)["writer"] == "template"
    assert wr.write_article(facts, use_llm=False)["note"] == "llm_disabled"
    assert wr.write_article(facts, llm=lambda *a: None)["writer"] == "template"


def test_llm_script_validation(facts):
    art = wr.template_article(facts)
    body = " ".join(["Welcome to the briefing for the thirteenth with 81 masternodes online."] * 25)
    good = {"segments": [{"id": "intro", "heading": "Open", "text": body},
                         {"id": "chain", "heading": "Chain", "text": body},
                         {"id": "outro", "heading": "Close", "text": body}]}
    assert wr.write_script(facts, art, llm=_llm_returning(good))["writer"] == "llm"
    short = {"segments": [{"id": "intro", "heading": "a", "text": "hi"}, {"id": "x", "heading": "b", "text": "x"}, {"id": "outro", "heading": "c", "text": "bye"}]}
    assert wr.write_script(facts, art, llm=_llm_returning(short))["writer"] == "template"
    invented = json.loads(json.dumps(good))
    invented["segments"][1]["text"] += " Revenue hit 777,123 today."
    assert "ungrounded" in wr.write_script(facts, art, llm=_llm_returning(invented))["note"]


def test_speech_and_chapters(facts):
    script = wr.template_script(facts)
    speech = wr.speech_text(script["segments"])
    assert "M N 2" in speech and "**" not in speech and "http" not in speech
    assert "M N 2 to USDT" in speech and "/USDT" not in speech
    ch = wr.chapters_for(script["segments"])
    assert ch[0]["start_sec"] == 0 and ch == sorted(ch, key=lambda c: c["start_sec"])


# ------------------------------------------------------------------ pipeline

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    from backend.services import platform_news_publish, podcast_service
    monkeypatch.setattr(podcast_service, "_EPISODES_FILE", str(tmp_path / "episodes.json"))
    monkeypatch.setattr(platform_news_publish, "_NEWS", str(tmp_path / "news.json"))
    monkeypatch.setattr(src, "_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(pipe, "_RUN_LOG", str(tmp_path / "run.jsonl"))
    monkeypatch.delenv(pipe.ENABLE_ENV, raising=False)
    return tmp_path


def _audio_ok(script, **kw):
    return {"success": True, "audio_url": "/static/audio/podcast/generated/" + kw["episode_id"] + ".mp3"}


def test_dry_run_writes_nothing_and_writes_review_files(sandbox, facts):
    out = pipe.run_pipeline(facts=facts, use_llm=False, out_dir=str(sandbox / "review"), articles_path=str(sandbox / "a.json"))
    assert out["success"] and out["dry_run"] and not out["published"]
    assert sorted(os.listdir(sandbox / "review")) == ["episode-script-20261213-morning.md", "facts-20261213-morning.json", "news-article-20261213-morning.md"]
    assert not (sandbox / "a.json").exists() and not (sandbox / "episodes.json").exists() and not (sandbox / "news.json").exists()


def test_publish_refused_while_disabled(sandbox, facts):
    out = pipe.run_pipeline(publish=True, facts=facts, use_llm=False, articles_path=str(sandbox / "a.json"))
    assert out["success"] is False and out["error"] == "pipeline_disabled"
    assert not (sandbox / "a.json").exists()


def test_publish_end_to_end_and_idempotent(sandbox, facts, monkeypatch):
    from backend.services.podcast_service import get_episode
    from backend.services.podcast_expansions_service import get_episode_transcript, get_episode_chapters
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    ap = str(sandbox / "a.json")
    out = pipe.run_pipeline(publish=True, facts=facts, use_llm=False, audio_fn=_audio_ok, articles_path=ap)
    assert out["published"] and out["episode_published"], out
    art = pipe.get_article("report-20261213-morning", ap)
    assert art["episode_id"] == "briefing-20261213-morning" and art["sections"]
    ep = get_episode("briefing-20261213-morning")
    assert ep["article_id"] == "report-20261213-morning" and ep["channel_id"] == "masternoder-main" and not ep["premium"]
    assert get_episode_transcript("briefing-20261213-morning")["auto_generated"] is False
    assert len(get_episode_chapters("briefing-20261213-morning")["chapters"]) >= 4
    news = json.load(open(sandbox / "news.json"))["items"][0]
    assert news["id"] == "report-20261213-morning" and news["channel"] == "podcast"
    assert src.load_state()["block_height"] == 1122982
    again = pipe.run_pipeline(publish=True, facts=facts, use_llm=False, audio_fn=_audio_ok, articles_path=ap)
    assert again["skipped"] == "already_published"
    assert len(json.load(open(sandbox / "episodes.json"))["episodes"]) == 1


def test_audio_failure_publishes_report_but_no_episode(sandbox, facts, monkeypatch):
    from backend.services.podcast_service import get_episode
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    ap = str(sandbox / "a.json")
    out = pipe.run_pipeline(publish=True, facts=facts, use_llm=False, articles_path=ap,
                            audio_fn=lambda *a, **k: {"success": False, "error": "tts_failed"})
    assert out["published"] and not out["episode_published"]
    assert any(w.startswith("audio_failed") for w in out["warnings"])
    assert get_episode("briefing-20261213-morning") is None
    assert pipe.get_article("report-20261213-morning", ap)["episode_id"] is None


def test_insufficient_facts_publishes_nothing(sandbox, monkeypatch):
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    f = src.collect_facts("http://x", http_get=lambda u: (_ for _ in ()).throw(OSError("down")),
                          changes_fn=lambda: [], now=NOW, state={})
    out = pipe.run_pipeline(publish=True, facts=f, articles_path=str(sandbox / "a.json"))
    assert out["error"] == "insufficient_facts" and not (sandbox / "a.json").exists()


def test_scheduler_job_is_off_by_default_and_not_in_daily(sandbox, monkeypatch):
    from backend.services.agent_cron_service import expand_preset, run_agent_cron_jobs
    assert "podcast_news_pipeline" not in expand_preset("daily") + expand_preset("weekly") + expand_preset("monthly")
    assert expand_preset("podcast_news") == ["podcast_news_pipeline"]
    res = run_agent_cron_jobs(["podcast_news_pipeline"])
    assert res["success"] and res["results"]["podcast_news_pipeline"]["skipped"] == "disabled"
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    monkeypatch.setattr(pipe, "_BASE", str(sandbox))  # keep the run-lock file out of the repo's data/
    called = {}
    monkeypatch.setattr(pipe, "run_pipeline", lambda **kw: called.setdefault("kw", kw) and {"success": True})
    assert pipe.run_scheduled(background=False)["success"]
    assert called["kw"] == {"publish": True}


def test_cron_files_ship_disabled():
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cron_d = open(os.path.join(base, "cron", "masternoder-podcast-news.cron.d"), encoding="utf-8").read()
    active = [l for l in cron_d.splitlines() if l.strip() and not l.lstrip().startswith("#") and "=" not in l.split()[0]]
    assert active == []


# ------------------------------------------------------------------ RSS

def test_rss_is_valid_rfc822_with_real_enclosure_info(sandbox, monkeypatch):
    from backend.services import podcast_service, podcast_expansions_service as ex
    audio = sandbox / "ep.m4a"
    audio.write_bytes(b"x" * 321)
    eps = [
        {"id": "e1", "title": "One & Two", "published_at": "2026-12-13T04:00:00Z", "audio_url": "/static/audio/podcast/e1.m4a", "duration_sec": 90, "channel_id": "masternoder-main"},
        {"id": "e2", "title": "Draft", "published_at": "2026-12-12T04:00:00Z", "status": "draft"},
    ]
    monkeypatch.setattr(podcast_service, "get_episodes", lambda channel_id=None: eps)
    from backend.services import podcast_audio_service
    monkeypatch.setattr(podcast_audio_service, "check_episode_audio", lambda ep: {"status": "ok", "path": str(audio)})
    root = ET.fromstring(ex.build_rss_feed())
    items = root.findall("./channel/item")
    assert len(items) == 1  # draft is not published to the feed
    enc = items[0].find("enclosure")
    assert enc.get("length") == "321" and enc.get("type") == "audio/mp4"
    assert parsedate_to_datetime(items[0].find("pubDate").text).year == 2026
    assert root.find("./channel/lastBuildDate") is not None
    assert root.find("./channel/{http://www.itunes.com/dtds/podcast-1.0.dtd}explicit").text == "false"


# ------------------------------------------------------------------ audio

def test_check_episode_audio_finds_m4a_so_it_is_not_regenerated(tmp_path, monkeypatch):
    from backend.services import podcast_audio_service as pa
    monkeypatch.setattr(pa, "_AUDIO_DIR", str(tmp_path))
    (tmp_path / "ep-x.m4a").write_bytes(b"y" * 900)
    chk = pa.check_episode_audio({"id": "ep-x", "audio_url": "/static/audio/podcast/ep-x.mp3"})
    assert chk["status"] == "ok" and chk["path"].endswith("ep-x.m4a")
    assert pa.ensure_episode_audio({"id": "ep-x", "audio_url": "/static/audio/podcast/ep-x.mp3"})["source"] == "cached"


def test_split_script_for_tts_never_truncates():
    from backend.services.podcast_encode_service import split_script_for_tts
    text = "\n\n".join(f"Paragraph {i}. " + "Sentence number one. Another sentence follows here. " * 40 for i in range(12))
    chunks = split_script_for_tts(text, limit=1000)
    assert len(chunks) > 3 and all(len(c) <= 1000 for c in chunks)
    assert re.sub(r"\s+", " ", " ".join(chunks)) == re.sub(r"\s+", " ", text.strip())
    assert split_script_for_tts("short") == ["short"] and split_script_for_tts("  ") == []
    one_long = "word " * 3000
    assert all(len(c) <= 4500 for c in split_script_for_tts(one_long))


def _ffmpeg_ok():
    try:
        from backend.services.podcast_encode_service import _ffmpeg_exe
        return subprocess.run([_ffmpeg_exe(), "-version"], capture_output=True, timeout=10).returncode == 0
    except Exception:
        return False


@pytest.mark.skipif(not _ffmpeg_ok(), reason="ffmpeg not available")
def test_long_script_is_synthesised_in_chunks_and_joined(tmp_path, monkeypatch):
    from backend.services import podcast_encode_service as enc, tts_service
    calls = []

    def fake_tts(text, dest_path=None, lang="en"):
        calls.append(len(text))
        path = str(dest_path).replace(".mp3", ".wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"\x01\x00" * 22050)  # one second
        return path

    monkeypatch.setattr(tts_service, "generate_speech", fake_tts)
    text = "\n\n".join("Sentence about the chain. " * 60 for _ in range(10))  # ~16k chars
    joined = enc.synthesize_script(text, "t-chunks")
    assert len(calls) >= 4 and max(calls) <= enc.MAX_TTS_CHARS
    with wave.open(joined, "rb") as w:
        assert w.getnframes() / w.getframerate() > len(calls)  # all chunks are in the file


# ------------------------------------------------------------------ routes / page code

@pytest.fixture
def client(sandbox, monkeypatch):
    from flask import Flask
    from backend.routes.podcast_routes import podcast_bp
    monkeypatch.setattr(pipe, "_ARTICLES_FILE", str(sandbox / "articles.json"))
    app = Flask(__name__)
    app.register_blueprint(podcast_bp)
    with app.test_client() as c:
        yield c


def test_news_article_routes_and_feed_aliases(client, sandbox):
    assert client.get("/api/podcast/news-articles").get_json()["articles"] == []
    pipe.save_article({"id": "report-20261213-morning", "title": "T", "summary": "S", "sections": [], "published_at": "2026-12-13T04:00:00Z"})
    assert client.get("/api/podcast/news-articles").get_json()["count"] == 1
    assert client.get("/api/podcast/news-articles/report-20261213-morning").get_json()["article"]["title"] == "T"
    assert client.get("/api/podcast/news-articles/nope").status_code == 404
    st = client.get("/api/podcast/news-pipeline/status").get_json()
    assert st["enabled"] is False and st["last_article"]["id"] == "report-20261213-morning"
    for path in ("/api/podcast/rss.xml", "/api/podcast/feed.xml", "/podcast/feed.xml"):
        r = client.get(path)
        assert r.status_code == 200 and r.content_type.startswith("application/rss+xml")


def test_hub_escapes_user_supplied_text():
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    js = open(os.path.join(base, "static", "js", "podcast-hub.js"), encoding="utf-8").read()
    assert "function esc(" in js
    for raw in ("$" + "{c.content}", "$" + "{c.user_id}", "$" + "{a.preview", "$" + "{n.title ||", "$" + "{row.user_id}"):
        assert raw not in js, raw


# ------------------------------------------------------------------ twice a day (12-hour slots, Copenhagen time)

@pytest.mark.parametrize("utc,slot_id", [
    ((2026, 12, 13, 4, 59), "20261212-evening"),   # 05:59 CET still belongs to yesterday's evening edition
    ((2026, 12, 13, 5, 0), "20261213-morning"),    # 06:00 CET
    ((2026, 12, 13, 16, 59), "20261213-morning"),  # 17:59 CET
    ((2026, 12, 13, 17, 0), "20261213-evening"),   # 18:00 CET
    ((2026, 12, 13, 23, 30), "20261213-evening"),
    ((2026, 7, 1, 3, 59), "20260630-evening"),     # summer time: 05:59 CEST
    ((2026, 7, 1, 4, 0), "20260701-morning"),      # 06:00 CEST
])
def test_slot_for_boundaries(utc, slot_id):
    assert src.slot_for(datetime(*utc, tzinfo=timezone.utc))["slot_id"] == slot_id


def test_two_editions_per_day_each_published_once(sandbox, monkeypatch):
    from backend.services.podcast_service import get_episodes
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    ap = str(sandbox / "a.json")
    ids = []
    for hour in (5, 17):  # 06:xx and 18:xx Copenhagen
        f = src.collect_facts("http://x", http_get=fake_get, changes_fn=lambda: list(CHANGES),
                              now=datetime(2026, 12, 13, hour, 10, tzinfo=timezone.utc), state={})
        out = pipe.run_pipeline(publish=True, facts=f, use_llm=False, audio_fn=_audio_ok, articles_path=ap)
        assert out["published"], out
        ids.append(out["episode_id"])
        assert pipe.run_pipeline(publish=True, facts=f, use_llm=False, audio_fn=_audio_ok, articles_path=ap)["skipped"] == "already_published"
    assert ids == ["briefing-20261213-morning", "briefing-20261213-evening"]
    eps = get_episodes()
    assert len(eps) == 2
    titles = " ".join(e["title"] for e in eps)
    assert "morning edition" in titles and "evening edition" in titles
    assert "Good morning" in next(e for e in eps if e["id"].endswith("morning"))["transcript"]
    assert "Good evening" in next(e for e in eps if e["id"].endswith("evening"))["transcript"]


def test_scheduled_run_exits_before_collecting_when_slot_is_done(sandbox, monkeypatch):
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    ap = str(sandbox / "a.json")
    pipe.save_article({"id": "report-20261213-morning", "title": "T", "summary": "S", "sections": [], "published_at": "x"}, ap)
    def boom(*a, **k):
        raise AssertionError("must not collect again")
    monkeypatch.setattr(src, "collect_facts", boom)
    out = pipe.run_pipeline(publish=True, now=NOW, articles_path=ap)
    assert out["skipped"] == "already_published"


def test_edition_shows_in_titles_and_changes_are_relative_to_last_briefing(sandbox):
    prev = {"as_of": "2026-12-12T17:10:00Z", "block_height": 1122200, "mn2_usd_price": 3.9, "masternode_count": 81,
            "nft_minted": 3, "last_pr": 209, "openers": ["Good evening, this is Nora Node."]}
    f = src.collect_facts("http://x", http_get=fake_get, changes_fn=lambda: list(CHANGES), now=NOW, state=prev)
    assert f["changes_new"] == [CHANGES[0]] and f["since_last"]["hours"] == 12.0
    art = wr.template_article(f)
    assert "morning report" in art["title"] and art["title"].startswith("MasterNoder")
    changes_text = next(x for x in art["sections"] if x["id"] == "changes")["text"]
    assert "1 new change merged since the last briefing" in changes_text and "Pull request 210" in changes_text and "209" not in changes_text
    assert wr.validate_text(" ".join(x["text"] for x in art["sections"]), f) is None
    assert "06:10 CET" in art["sections"][0]["text"]


def test_style_hints_never_widen_the_allowed_numbers():
    prev = {"as_of": "2026-12-12T17:10:00Z", "block_height": 1, "openers": ["Number 777888 was big."]}
    f = src.collect_facts("http://x", http_get=fake_get, changes_fn=lambda: [], now=NOW, state=prev)
    assert f["style"]["avoid_openers"] == ["Number 777888 was big."]
    assert src.ungrounded_numbers("It was 777888 today", f) == ["777888"]


# ------------------------------------------------------------------ AI writer

def test_prompts_carry_angle_edition_and_recent_openers(facts):
    f = dict(facts, style={"angle": "Open with a question.", "avoid_openers": ["Good morning, quiet chain."]})
    for prompt in (wr.article_prompt(f), wr.script_prompt(f, wr.template_article(f))):
        assert "Open with a question." in prompt and "Good morning, quiet chain." in prompt and "morning edition" in prompt
    assert "Colour is welcome" in wr.script_prompt(f, wr.template_article(f))


def test_llm_gets_one_retry_with_the_reason(facts):
    seen = []
    bad = json.loads(json.dumps(GOOD_ARTICLE))
    bad["sections"][0]["text"] = "The chain is at block 9,999,999."
    answers = [json.dumps(bad), json.dumps(GOOD_ARTICLE)]
    def llm(system, prompt, max_tokens):
        seen.append(prompt)
        return answers[len(seen) - 1]
    out = wr.write_article(facts, llm=llm)
    assert out["writer"] == "llm" and out["attempts"] == 2
    assert "previous answer was rejected" in seen[1] and "ungrounded_numbers:9,999,999" in seen[1]


def test_llm_provider_selection_reads_documented_env(monkeypatch):
    from backend.services import llm_service
    monkeypatch.setattr(llm_service, "is_available", lambda: True)
    monkeypatch.setattr(llm_service, "configured_providers", lambda: ["openai", "anthropic"])
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    calls = {}
    def fake_complete(prompt, system_prompt=None, **kw):
        calls.update(kw)
        return llm_service.LLMResponse(success=True, content="{}")
    monkeypatch.setattr(llm_service, "complete", fake_complete)
    monkeypatch.delenv(wr.LLM_PROVIDER_ENV, raising=False)
    assert wr.llm_status()["will_use"] == "openai" and wr.llm_status()["mode"] == "llm"
    assert wr._default_llm("sys", "p", 100) == "{}" and "provider" not in calls and calls["timeout"] == wr.LLM_TIMEOUT_SEC
    monkeypatch.setenv(wr.LLM_PROVIDER_ENV, "anthropic")
    monkeypatch.setenv(wr.LLM_MODEL_ENV, "some-model")
    wr._default_llm("sys", "p", 100)
    assert calls["provider"] == "anthropic" and calls["model"] == "some-model"
    assert "sk-test-not-real" not in json.dumps(wr.llm_status())


def test_no_provider_means_template_mode(monkeypatch):
    from backend.services import llm_service
    monkeypatch.setattr(llm_service, "configured_providers", lambda: [])
    assert wr.llm_status() == {"configured_providers": [], "forced_provider": None, "will_use": None, "mode": "template"}


# ------------------------------------------------------------------ free for everyone + readable pages

PREMIUM_EP = {"id": "ep-prem", "channel_id": "masternoder-main", "title": "Premium <b>legacy</b>", "premium": True,
              "shop_item_id": "podcast-pro-pass", "published_at": "2026-06-18T11:00:00Z", "duration_sec": 1200,
              "audio_url": "/static/audio/podcast/ep-prem.mp3", "description": "Old paid episode."}


def test_everything_is_free(sandbox, monkeypatch):
    from backend.services import podcast_service as ps, podcast_expansions_service as ex
    assert ps.user_has_unlock("anyone", PREMIUM_EP) is True
    row = ps.annotate_episode_access(PREMIUM_EP, "anyone")
    assert row["unlocked"] is True and row["requires_premium"] is False
    monkeypatch.setattr(ps, "get_episodes", lambda channel_id=None: [PREMIUM_EP])
    root = ET.fromstring(ex.build_rss_feed())
    assert [i.find("guid").text for i in root.findall("./channel/item")] == ["ep-prem"]


def test_episode_page_is_plain_accessible_html(sandbox, monkeypatch, client):
    from backend.services import podcast_service as ps
    monkeypatch.setenv(pipe.ENABLE_ENV, "1")
    f = src.collect_facts("http://x", http_get=fake_get, changes_fn=lambda: list(CHANGES), now=NOW, state={})
    out = pipe.run_pipeline(publish=True, facts=f, use_llm=False, audio_fn=_audio_ok, articles_path=pipe._ARTICLES_FILE)
    res = client.get("/podcast/episode/" + out["episode_id"])
    html = res.get_data(as_text=True)
    assert res.status_code == 200 and res.content_type.startswith("text/html")
    assert '<html lang="en">' in html and "<main" in html and html.count("<h1") == 1 and "<h2" in html and "<h3" in html
    assert "<audio controls" in html and 'alt="Cover art for' in html and "<time datetime=" in html
    assert 'href="#main"' in html and "<script" not in html and "Not financial advice" in html
    assert "MN2" in html and "M N 2" not in html  # the page shows the readable text, not the TTS spelling
    assert "/podcast/report/report-20261213-morning" in html
    rep = client.get("/podcast/report/" + out["article_id"])
    assert rep.status_code == 200 and "<h1" in rep.get_data(as_text=True) and "<script" not in rep.get_data(as_text=True)
    assert client.get("/podcast/episode/nope").status_code == 404 and client.get("/podcast/report/nope").status_code == 404
    ps.add_episode(PREMIUM_EP)
    legacy = client.get("/podcast/episode/ep-prem").get_data(as_text=True)
    assert "Premium &lt;b&gt;legacy&lt;/b&gt;" in legacy and "<b>legacy</b>" not in legacy
    assert "not available for this older episode" in legacy


def test_rss_points_to_the_text_page(sandbox, monkeypatch):
    from backend.services import podcast_service as ps, podcast_expansions_service as ex
    monkeypatch.setattr(ps, "get_episodes", lambda channel_id=None: [PREMIUM_EP])
    xml = ex.build_rss_feed()
    assert "https://masternoder.dk/podcast/episode/ep-prem" in xml and "podcast:transcript" in xml
