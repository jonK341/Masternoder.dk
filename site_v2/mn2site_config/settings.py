import os
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent


def _decimal_setting(name, default=None):
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise RuntimeError(f"{name} must be a decimal number") from exc
    if not parsed.is_finite() or parsed < 0:
        raise RuntimeError(f"{name} must be a finite nonnegative decimal")
    return parsed


def _bool_setting(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


# Test-client defaults stay convenient; every non-test process is production-safe by default.
DEBUG = _bool_setting("DJANGO_DEBUG", "test" in sys.argv)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("DJANGO_SECRET_KEY must be configured when DJANGO_DEBUG is disabled")
    SECRET_KEY = "local-development-only-change-before-deploy"
if not DEBUG and len(SECRET_KEY) < 50:
    raise RuntimeError("DJANGO_SECRET_KEY must contain at least 50 characters in production")

_default_allowed_hosts = "masternoder.dk,www.masternoder.dk,localhost,127.0.0.1"
if "test" in sys.argv:
    _default_allowed_hosts += ",testserver"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", _default_allowed_hosts).split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "mn2_user_auth",
    "mn2_rpc",
    "mn2_shop",
    "mn2_game",
    "mn2_ai_tools",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "mn2site_config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
WSGI_APPLICATION = "mn2site_config.wsgi.application"

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL.startswith(("postgres://", "postgresql://")):
    parsed_database_url = urlparse(DATABASE_URL)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed_database_url.path.lstrip("/")),
            "USER": unquote(parsed_database_url.username or ""),
            "PASSWORD": unquote(parsed_database_url.password or ""),
            "HOST": parsed_database_url.hostname or "",
            "PORT": parsed_database_url.port or "",
            "OPTIONS": {
                key: values[-1]
                for key, values in parse_qs(parsed_database_url.query).items()
            },
        }
    }
elif DATABASE_URL:
    raise RuntimeError("DATABASE_URL must use postgresql://")
else:
    sqlite_path = Path(
        os.environ.get("DJANGO_SQLITE_PATH", str(BASE_DIR / "db.sqlite3"))
    ).expanduser()
    if not sqlite_path.is_absolute():
        raise RuntimeError("DJANGO_SQLITE_PATH must be an absolute path")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_path,
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en"
TIME_ZONE = "Europe/Copenhagen"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = Path(
    os.environ.get("DJANGO_STATIC_ROOT", str(BASE_DIR / "staticfiles"))
).expanduser()
if not STATIC_ROOT.is_absolute():
    raise RuntimeError("DJANGO_STATIC_ROOT must be an absolute path")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "mn2_user_auth.User"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "profile"
LOGOUT_REDIRECT_URL = "home"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = _bool_setting("DJANGO_SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = _bool_setting("DJANGO_CSRF_COOKIE_SECURE", not DEBUG)
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = int(
    os.environ.get("DJANGO_SECURE_HSTS_SECONDS", "0" if DEBUG else "31536000")
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = _bool_setting("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = _bool_setting("DJANGO_SECURE_HSTS_PRELOAD")
SECURE_SSL_REDIRECT = _bool_setting("DJANGO_SECURE_SSL_REDIRECT", not DEBUG)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "https://masternoder.dk,https://www.masternoder.dk",
    ).split(",")
    if origin.strip()
]

POINTS_PER_MN2 = _decimal_setting("POINTS_PER_MN2")
MN2_WITHDRAWALS_ENABLED = _bool_setting("MN2_WITHDRAWALS_ENABLED")
MN2_PAYMENTS_ENABLED = _bool_setting("MN2_PAYMENTS_ENABLED")
MN2_MIN_WITHDRAWAL = _decimal_setting("MN2_MIN_WITHDRAWAL", Decimal("1"))
MN2_DAILY_WITHDRAWAL_LIMIT = _decimal_setting("MN2_DAILY_WITHDRAWAL_LIMIT", Decimal("100"))
MN2_LARGE_WITHDRAWAL_THRESHOLD = _decimal_setting("MN2_LARGE_WITHDRAWAL_THRESHOLD", Decimal("25"))
MN2_WITHDRAWAL_COOLDOWN_SECONDS = int(os.environ.get("MN2_WITHDRAWAL_COOLDOWN_SECONDS", "86400"))
MN2_REQUIRED_CONFIRMATIONS = int(os.environ.get("MN2_REQUIRED_CONFIRMATIONS", "6"))
MN2_PAYMENT_EXPIRY_MINUTES = int(os.environ.get("MN2_PAYMENT_EXPIRY_MINUTES", "30"))
if MN2_REQUIRED_CONFIRMATIONS < 1 or MN2_PAYMENT_EXPIRY_MINUTES < 1:
    raise RuntimeError("MN2 confirmation count and payment expiry must be positive")
if MN2_WITHDRAWAL_COOLDOWN_SECONDS < 1:
    raise RuntimeError("MN2 withdrawal cooldown must be positive")

GAME_MAX_CLICKS_PER_SECOND = int(os.environ.get("GAME_MAX_CLICKS_PER_SECOND", "5"))
GAME_MAX_CLAIM_SIZE = int(os.environ.get("GAME_MAX_CLAIM_SIZE", "50"))
GAME_POINTS_PER_CLICK = _decimal_setting("GAME_POINTS_PER_CLICK", Decimal("0.000001"))
GAME_MAX_DAILY_POINTS = _decimal_setting("GAME_MAX_DAILY_POINTS", Decimal("1"))
if GAME_MAX_CLICKS_PER_SECOND < 1 or GAME_MAX_CLAIM_SIZE < 1:
    raise RuntimeError("Game click rate and batch size must be positive")
if GAME_POINTS_PER_CLICK is None or GAME_POINTS_PER_CLICK <= 0 or GAME_MAX_DAILY_POINTS <= 0:
    raise RuntimeError("Game reward and daily reward limit must be positive")

AI_PROVIDER = os.environ.get("AI_PROVIDER", "mock").strip().lower()
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "").strip() or None
