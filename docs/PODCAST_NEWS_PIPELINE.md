# Podcast and news pipeline

Twice-a-day flow that turns live MasterNoder.dk data into a written report on /news and a spoken
episode in the podcast and RSS feed. **Off by default.** Nothing is published until you turn it on.
The podcast is **free for everyone**: audio, transcript, report and RSS have no paywall.

## Schedule: two editions a day

- Morning edition 06:00 and evening edition 18:00, Europe/Copenhagen.
- One report and one episode per 12-hour slot. Ids: `report-YYYYMMDD-morning`, `briefing-YYYYMMDD-evening` and so on.
  The slot comes from the real time of the run (06:00-17:59 local = morning, 18:00-05:59 local = evening, and
  times before 06:00 count as the previous day's evening). A repeated or late run never makes a duplicate; it exits before
  collecting anything if the slot is already out.
- Scheduler: agent cron job `podcast_news_pipeline` (preset `podcast_news`, not part of daily/weekly/monthly).
  `cron/masternoder-podcast-news.cron.d` has the line `5 6,18 * * *` with `CRON_TZ=Europe/Copenhagen`, commented out.
  Even if the host ignores CRON_TZ the edition is still right, because it is derived from the actual time.

## Turning it on (Jon)

1. Put the AI key in `/var/www/html/.env` (see "AI writer" below) and `PODCAST_NEWS_PIPELINE_ENABLED=1`.
2. Reload both gunicorn units (the .env is read through systemd EnvironmentFile).
3. Uncomment the cron line.
4. Check `GET /api/podcast/news-pipeline/status`: `enabled` and `llm.mode` should read true and "llm".
   The status shows provider names only, never keys.

## AI writer

The writer calls `backend/services/llm_service.py` (same providers as the rest of the site). It uses the first configured
provider in the default chain: OpenAI, Groq, Gemini, OpenRouter, Together, Fireworks, Anthropic, Cohere, Azure, Hugging Face, Ollama.

| Variable | Meaning |
| --- | --- |
| `OPENAI_API_KEY` | Recommended. First in the chain. Model `gpt-4o-mini` unless `OPENAI_MODEL` is set |
| `ANTHROPIC_API_KEY` | Works too (Claude) |
| `GROQ_API_KEY`, `GOOGLE_AI_API_KEY` | Free-tier alternatives |
| `PODCAST_LLM_PROVIDER` | Optional. Force one provider, for example `anthropic` or `openai` |
| `PODCAST_LLM_MODEL` | Optional. Model for the forced provider |

Prompts: a warm host persona with a rotating angle for the opening, the edition (morning looks ahead, evening looks back),
the last four openings to avoid, and "colour allowed, new facts not". Temperature 0.8, 90 second timeout.
Fact-check is unchanged and strict: every number in the answer must be in the facts, and hype or advice phrases are
rejected. A rejected answer gets one retry that is told what was wrong; after that the template writer is used.

## What it does

1. **Collect** (`podcast_news_sources.py`): read-only GETs against the site's own public API plus the git merge history:
   chain, 24h history, economy aggregates, exchange, NFT, platform news, merged pull requests. Only whitelisted aggregates:
   no user names, balances, pool inventory or seller ids. Casino, profit and security news and sensitive PR titles are dropped.
   A failed source only removes its own section. Without the chain plus one other live source nothing is written.
2. **Write** (`podcast_news_writer.py`): host Nora Node, show MasterNoder Daily Briefing, fixed format (cold open, chain watch,
   under the hood, economy and exchange, NFT corner, headlines, a rotating explainer, sign-off). It remembers the last
   briefing, so it can say what changed since then and lists only PRs merged since.
3. **Voice** (`podcast_encode_service`): existing TTS and FFmpeg profiles; long scripts are chunked and joined.
4. **Publish** (`podcast_news_pipeline.py`): report, platform news item, episode with transcript and chapters, RSS.
   No audio means no episode; the report is still published.

## Readable pages (no JavaScript needed)

- `/podcast/episode/<id>`: audio player with a download link, the transcript with one heading per chapter, link to the report.
- `/podcast/report/<id>`: the written report.
Plain semantic HTML: lang attribute, skip link, landmarks, one h1, real headings, time elements, alt text on images, all text escaped.
The RSS items link to these pages and carry a podcast:transcript tag.

## Switches and API

- Dry run: `run_pipeline(publish=False, out_dir=...)`. Publishing is refused unless `PODCAST_NEWS_PIPELINE_ENABLED=1`.
- `PODCAST_NEWS_FACTS_BASE` (default `http://127.0.0.1:5000`): where facts are read from.
- Run once by hand: `POST /api/agents/cron/run?jobs=podcast_news` with the agent cron token (returns at once, runs in a background thread).
- `GET /api/podcast/news-articles`, `GET /api/podcast/news-articles/<id>`, `GET /api/podcast/news-pipeline/status`, RSS at `/api/podcast/rss.xml`.

## Samples

`docs/samples/podcast_news/`: one report, one script and the facts, generated from the live public API with the template
writer and labelled as the morning edition. Nothing was published.
