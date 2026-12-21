# Deploy preparation – recheck and run

**Last recheck:** URL timing against https://masternoder.dk uses a real user id, then Gunicorn restart via `scripts/deploy.py`.  
**Goal:** Front page and profile endpoints return 200 after deploy.

---

## 1. Recheck results (latest URL timing)

Run:

```bash
python scripts/test_url_timing.py
```

Production:

```bash
BASE_URL=https://masternoder.dk python scripts/test_url_timing.py
```

The timing script binds `url_timing_probe` unless `USER_ID` is set to another real account. `default_user` is a placeholder and the money APIs correctly return 401.

Details: `logs/url_timing_results.json`.

---

## 2. Preferred deploy

Production is Gunicorn on `:5000` and `:5001`. Use `scripts/deploy.py`, which uploads over SFTP and restarts Gunicorn.

```bash
python scripts/deploy.py --files backend/register_blueprints.py backend/routes/all_page_routes.py
python scripts/deploy.py fix_404
```

Do not restart uWSGI as the primary app process. uWSGI units are rollback-only.

---

## 3. After deploy – verify

```bash
BASE_URL=https://masternoder.dk python scripts/test_url_timing.py
```

Failed count should be 0. If a used page API 404s, confirm Gunicorn was restarted and that `LITE_APP=1` still registers the used blueprint in `backend/register_blueprints.py`.
