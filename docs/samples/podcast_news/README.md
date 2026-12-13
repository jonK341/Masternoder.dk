# Sample output of the podcast / news pipeline

Generated for review on 2026-12-13. **Nothing here was published** and nothing was written to prod.

- news-article-*.md: the written report (what would appear on /news)
- episode-script-*.md: the spoken script (also the transcript shown on the episode page)
- facts-*.json: the exact facts both were built from (public GETs against masternoder.dk plus this repo's merge history)

Written by the deterministic template writer (no AI key on the build box). The run happened before 06:00 Copenhagen time, so it is
labelled as the morning edition with the slot forced; the data is real and current. With an AI key set, the same facts and format go
through the prompts in backend/services/podcast_news_writer.py, and the answer is used only if every number in it is found in the facts.
