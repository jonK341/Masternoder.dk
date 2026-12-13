# Sample output of the podcast / news pipeline

Generated 2026-12-13 for review. **Nothing here was published** and nothing was written to prod.

- news-article-2026-12-13.md - the written report (what would appear on /news)
- episode-script-2026-12-13.md - the spoken script (what Nora Node would read; it is also the transcript)
- facts-2026-12-13.json - the exact facts the two were built from (public GETs against masternoder.dk plus this repo's merge history)

Written by the deterministic template writer (no LLM key on the build box). With an LLM configured the
same facts and format go through the prompts in backend/services/podcast_news_writer.py, and the answer is
only used if every number in it is found in facts-*.json.
