"""
Django settings for the ClassTracer project.

All environment-specific values come from a `.env` file in the project root,
loaded with python-dotenv. See `.env.example` for the full list of variables.
"""

import importlib.util
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


# --- Core -------------------------------------------------------------------

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]  # required: fail loudly if missing
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")


# --- Applications -----------------------------------------------------------

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

LOCAL_APPS = [
    "apps.accounts",
    "apps.activities",
    "apps.levels",
    "apps.engine",
    "apps.tutor",
    "apps.analytics",
    "apps.help",
]

INSTALLED_APPS = DJANGO_APPS + LOCAL_APPS

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "activities:home"
LOGOUT_REDIRECT_URL = "accounts:login"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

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
                "apps.help.context_processors.help_settings",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# --- Database ---------------------------------------------------------------

DATABASES = {
    "default": {
        "ENGINE": os.getenv("DB_ENGINE", "django.db.backends.sqlite3"),
        "NAME": os.getenv("DB_NAME", str(BASE_DIR / "db.sqlite3")),
        "USER": os.getenv("DB_USER", ""),
        "PASSWORD": os.getenv("DB_PASSWORD", ""),
        "HOST": os.getenv("DB_HOST", ""),
        "PORT": os.getenv("DB_PORT", ""),
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# --- Auth -------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# --- Internationalization ---------------------------------------------------

LANGUAGE_CODE = os.getenv("DJANGO_LANGUAGE_CODE", "en-us")
TIME_ZONE = os.getenv("DJANGO_TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True


# --- Static files (plain-JS frontend) ---------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"


# --- Email ------------------------------------------------------------------

MAILERS = {
    "default": {
        "BACKEND": os.getenv(
            "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
        ),
    },
}


# --- Engine (sandboxed Python execution) ------------------------------------

ENGINE_SANDBOX = {
    # False runs the interpreter in-process (still step-limited); keep True in production.
    "ENABLED": env_bool("ENGINE_SANDBOX_ENABLED", True),
    "TIMEOUT_SECONDS": float(os.getenv("ENGINE_TIMEOUT_SECONDS", "2")),
    "MEMORY_LIMIT_MB": int(os.getenv("ENGINE_MEMORY_LIMIT_MB", "128")),
    "MAX_STEPS": int(os.getenv("ENGINE_MAX_STEPS", "10000")),
    "MAX_OUTPUT_ITEMS": int(os.getenv("ENGINE_MAX_OUTPUT_ITEMS", "1000")),
}


# --- Tutor (DUM-E) ----------------------------------------------------------

TUTOR = {
    "ENABLED": env_bool("TUTOR_ENABLED", False),
    "PROVIDER": os.getenv("TUTOR_PROVIDER", ""),
    "MODEL": os.getenv("TUTOR_MODEL", ""),
    "API_KEY": os.getenv("TUTOR_API_KEY", ""),
}


# --- Teacher help (live chat) -------------------------------------------------
# "auto": WebSockets through Django Channels when it is installed, otherwise polling.
# "channels" / "polling" force one. WebSockets also need an ASGI server
# (`uvicorn config.asgi:application`); under `runserver` the browser falls back to polling.

HELP_REALTIME = os.getenv("HELP_REALTIME", "auto").strip().lower()
if HELP_REALTIME == "auto":
    HELP_REALTIME = "channels" if importlib.util.find_spec("channels") else "polling"
if HELP_REALTIME not in {"channels", "polling"}:
    raise ValueError("HELP_REALTIME must be auto, channels or polling")
HELP_POLL_SECONDS = max(1, int(os.getenv("HELP_POLL_SECONDS", "4")))

if HELP_REALTIME == "channels":
    INSTALLED_APPS.append("channels")
    _channel_redis = os.getenv("CHANNEL_REDIS_URL", "")
    CHANNEL_LAYERS = {
        # In-memory works for one server process (development). Use Redis
        # (pip install channels-redis, set CHANNEL_REDIS_URL) for several processes.
        "default": {"BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": [_channel_redis]}}
        if _channel_redis
        else {"BACKEND": "channels.layers.InMemoryChannelLayer"}
    }


# >>> contracts: shared contracts + AI settings (owner: contracts branch) >>>
# Append-only block. AI is optional: with AI_ENABLED=False (default) every AI feature
# returns its deterministic fallback (apps/tutor/ai_service.py). AI never grades.

INSTALLED_APPS.append("contracts")  # StudentProfile, ConceptStats, LevelStats

AI_ENABLED = env_bool("AI_ENABLED", False)
AI_MODEL_FAST = os.getenv("AI_MODEL_FAST", "")  # hints, short phrasing
AI_MODEL_SMART = os.getenv("AI_MODEL_SMART", "")  # teacher summaries, level proposals
AI_TIMEOUT = max(1.0, float(os.getenv("AI_TIMEOUT", "10")))  # seconds per AI call
AI_RATE_LIMIT = max(0, int(os.getenv("AI_RATE_LIMIT", "10")))  # AI calls per student per minute; 0 = none
STUDENT_PROFILE_RETENTION_DAYS = max(1, int(os.getenv("STUDENT_PROFILE_RETENTION_DAYS", "365")))
# <<< contracts <<<

# --- tutor: OpenAI provider for apps/tutor/ai_service.py (begin) -------------
import sys as _sys

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
AI_HINT_CACHE_SECONDS = max(0, int(os.getenv("AI_HINT_CACHE_SECONDS", "86400")))
AI_PRICES = env_list("AI_PRICES")  # "model=input/output" USD per 1M tokens, for cost logs
if len(_sys.argv) > 1 and _sys.argv[1] == "test":
    OPENAI_API_KEY = ""  # tests never reach the paid API, even with a key in .env

LOGGING = globals().get("LOGGING") or {"version": 1, "disable_existing_loggers": False}
LOGGING.setdefault("handlers", {}).setdefault("tutor_console", {"class": "logging.StreamHandler"})
LOGGING.setdefault("loggers", {}).setdefault(
    "apps.tutor", {"handlers": ["tutor_console"], "level": os.getenv("AI_LOG_LEVEL", "INFO"), "propagate": False}
)
# --- tutor (end) ---------------------------------------------------------------

# --- level_builder (begin) ---------------------------------------------------
INSTALLED_APPS.append("apps.level_builder")
# --- level_builder (end) -----------------------------------------------------

# --- help_ladder (begin) -----------------------------------------------------
INSTALLED_APPS.append("apps.help_ladder")
# Same-kind failed runs on a level (per session) before "ask for a hint" appears.
HELP_LADDER_HINT_AFTER = max(1, int(os.getenv("HELP_LADDER_HINT_AFTER", "3")))
# --- help_ladder (end) -------------------------------------------------------

# --- practice (begin) --------------------------------------------------------
# Reinforcement rounds + stars (apps/practice). Deterministic, no AI.
INSTALLED_APPS.append("apps.practice")
# Offer a practice round after this many failed runs on one level that blame the same Concept.
PRACTICE_OFFER_AFTER = max(1, int(os.getenv("PRACTICE_OFFER_AFTER", "3")))
# --- practice (end) ----------------------------------------------------------

# --- classroom (begin) -------------------------------------------------------
# Teacher class tools (apps/classroom): difficulty groups, announcements, help-chat history.
INSTALLED_APPS.append("apps.classroom")
# How long an announcement stays in the students' banner.
CLASSROOM_ANNOUNCEMENT_HOURS = max(1, int(os.getenv("CLASSROOM_ANNOUNCEMENT_HOURS", "12")))
# --- classroom (end) ---------------------------------------------------------
