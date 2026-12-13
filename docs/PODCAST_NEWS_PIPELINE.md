# Podcast and news pipeline

Daily flow that turns live MasterNoder.dk data into a written report on /news and a spoken
episode in the podcast and RSS feed. **Off by default.** Nothing is published until you turn it on.

## What it does

1. **Collect** (`backend/services/podcast_news_sources.py`)
   Read-only GETs against the site's own public API, plus the git merge history:
   chain (`/api/mn2/network-overview`, `/api/mn2/network-history`), economy aggregates
   (`/api/economy/monitor`), exchange (`/api/exchange/health`), NFT (`/api/nft/catalog`, `/api/nft/listings`),
   platform news, and merged pull requests from the last 7 days.
   Only whitelisted aggregate fields are kept: no user names, balances, pool inventory or seller ids.
   Casino, profit and security news and PR titles that mention secrets, theft, SSH, sweeps and the like are dropped.
   A failed source only removes its own section. With fewer than the chain plus one other live source, nothing is written.
2. **Write** (`podcast_news_writer.py`)
   Host persona **Nora Node**, show **MasterNoder Daily Briefing**, fixed format:
   Cold open, Chain watch, Under the hood, Economy and exchange, NFT corner, Headlines, a rotating explainer, Sign-off.
   If an LLM provider is configured (`llm_service`) it writes the report and script from the facts. The answer is
   accepted only if every number in it appears in the facts and it has no hype or advice phrases.
   Otherwise, or on any failure, a deterministic template writer produces the same structure from the same facts.
3. **Voice** (`podcast_encode_service.generate_episode_audio`)
   Existing TTS (Piper, then gTTS, then pyttsx3) and the existing FFmpeg encode profiles. Long scripts are now split into
   chunks and joined, because TTS used to cut everything after 5000 characters.
4. **Publish** (`podcast_news_pipeline.py`)
   - report: `data/podcast_news_articles.json`, shown on /news and in the podcast News tab, listed in the platform news feed
   - episode: `briefing-YYYYMMDD` in `data/podcast_episodes.json` (transcript and chapters included), so it appears in the podcast page and RSS
   - memory: `data/podcast_news_state.json` keeps the last briefing's numbers so the next one can say what changed
   - one report and one episode per UTC day. No audio means no episode. The report is still published.

## Switches

| What | How |
| --- | --- |
| Dry run (nothing written except optional review files) | `run_pipeline(publish=False, out_dir=...)` |
| Allow publishing | `PODCAST_NEWS_PIPELINE_ENABLED=1` in the app environment. Without it `publish=True` is refused |
| Where facts come from | `PODCAST_NEWS_FACTS_BASE` (default `http://127.0.0.1:5000`) |
| Scheduler | agent cron job `podcast_news_pipeline`, preset `podcast_news` (not part of daily, weekly or monthly) |
| Cron | `cron/podcast_news_pipeline.sh` and `cron/masternoder-podcast-news.cron.d` (schedule line is commented out) |

To enable: set `PODCAST_NEWS_PIPELINE_ENABLED=1`, reload gunicorn, uncomment the cron line.
To run once by hand: `POST /api/agents/cron/run?jobs=podcast_news` with the agent cron token. It returns at once and runs in a background thread.
Status: `GET /api/podcast/news-pipeline/status`.

## API

- `GET /api/podcast/news-articles?limit=`, `GET /api/podcast/news-articles/<id>`
- `GET /api/podcast/news-pipeline/status`
- RSS: `/api/podcast/rss.xml` (aliases `/api/podcast/feed.xml`, `/podcast/feed.xml`)

## Samples

`docs/samples/podcast_news/` holds one report, one episode script and the facts they were built from, generated
from the live public API on 2026-12-13 with the template writer. Nothing in there was published.
