"""Shared Gunicorn settings for MasterNoder (gthread).

Bind port comes from env PORT (default 5000). Primary and spillover
systemd units only differ by PORT / workers.
"""
import os

bind = f"127.0.0.1:{int(os.environ.get('PORT', '5000'))}"
worker_class = "gthread"
workers = int(os.environ.get("WEB_CONCURRENCY", "3"))
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "45"))
graceful_timeout = int(os.environ.get("GUNICORN_GRACEFUL_TIMEOUT", "20"))
keepalive = int(os.environ.get("GUNICORN_KEEPALIVE", "5"))
max_requests = int(os.environ.get("GUNICORN_MAX_REQUESTS", "1000"))
max_requests_jitter = int(os.environ.get("GUNICORN_MAX_REQUESTS_JITTER", "100"))
backlog = int(os.environ.get("GUNICORN_BACKLOG", "512"))

preload_app = False
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
capture_output = True
proc_name = os.environ.get("GUNICORN_PROC_NAME", "masternoder")

# Avoid buffering large bodies in workers more than needed
limit_request_line = 8190
limit_request_fields = 100
limit_request_field_size = 8190
