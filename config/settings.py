
"""Django settings for Mare Mare General Shop POS."""

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# ENVIRONMENT
# ---------------------------------------------------------------------------

def _load_env_file(path: Path) -> None:
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        if value.startswith(("'", '"')):
            quote = value[0]
            closing_quote = value.find(quote, 1)
            value = value[1:closing_quote] if closing_quote >= 0 else value[1:]
        else:
            comment = next(
                (
                    i for i, char in enumerate(value)
                    if char == "#" and i > 0 and value[i - 1].isspace()
                ),
                None,
            )
            if comment is not None:
                value = value[:comment].rstrip()

        os.environ.setdefault(key, value)

if os.environ.get("WINESPOS_ENV_FILE"):
    _load_env_file(Path(os.environ["WINESPOS_ENV_FILE"]))

_load_env_file(BASE_DIR / ".env")

def env(name, default=None):
    return os.environ.get(name, default)

def env_bool(name, default=False):
    return str(env(name, str(default))).strip().lower() in (
        "1", "true", "yes", "on"
    )

def env_int(name, default):
    try:
        return int(env(name, default))
    except (TypeError, ValueError):
        raise ImproperlyConfigured(f"{name} must be an integer")

# ---------------------------------------------------------------------------
# EMAIL: GMAIL SMTP (credentials are read from .env, never hard-coded)
# ---------------------------------------------------------------------------

EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = env("EMAIL_HOST", "smtp.gmail.com").strip()
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "").strip()
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL",
    f"Mare Mare POS <{EMAIL_HOST_USER}>",
)
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 30)
POS_OWNER_EMAIL = env("POS_OWNER_EMAIL", "").strip()
POS_PUBLIC_URL = env("POS_PUBLIC_URL", "").strip().rstrip("/")

# ---------------------------------------------------------------------------
# GENERAL
# ---------------------------------------------------------------------------

DEBUG = env_bool("DJANGO_DEBUG", True)

SECRET_KEY = env(
    "DJANGO_SECRET_KEY",
    "dev-only-insecure-key-do-not-use-in-production",
)

ALLOWED_HOSTS = [
    host.strip()
    for host in env(
        "DJANGO_ALLOWED_HOSTS",
        default="localhost,127.0.0.1,192.168.150.237"
    ).split(",")
    if host.strip()
]



for host in env("EXTRA_ALLOWED_HOSTS", "").split(","):
    host = host.strip()
    if host and host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(host)

# ---------------------------------------------------------------------------
# AI AND BARCODE LOOKUPS
# ---------------------------------------------------------------------------

OPEN_FOOD_FACTS_ENABLED = env_bool("OPEN_FOOD_FACTS_ENABLED", True)

BARCODE_LOOKUP_API_KEY = env("BARCODE_LOOKUP_API_KEY", "").strip()

XAI_API_KEY = env("XAI_API_KEY", "").strip()

GEMINI_API_KEY = env("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.8-flash").strip()

GROQ_API_KEY = env("GROQ_API_KEY", "").strip()
GROQ_MODEL = env("GROQ_MODEL", "openai/gpt-oss-120b").strip()

EXTERNAL_LOOKUP_PROVIDERS = [
    item.strip().lower()
    for item in env(
        "EXTERNAL_LOOKUP_PROVIDERS",
        "openfoodfacts,openproductsfacts,upcitemdb",
    ).split(",")
    if item.strip()
]

# ---------------------------------------------------------------------------
# HTTPS
# ---------------------------------------------------------------------------

if env_bool("ONLINE_SERVER_HTTPS", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

CSRF_TRUSTED_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in env("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# ---------------------------------------------------------------------------
# APPLICATIONS
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    "core",
    "accounts",
    "tills",
    "catalog",
    "inventory",
    "sales",
    "accounting",
    "k8_intelligence",
]

# ---------------------------------------------------------------------------
# MIDDLEWARE
# ---------------------------------------------------------------------------

MIDDLEWARE = [
    "core.runtime.RuntimeSettingsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# ---------------------------------------------------------------------------
# URLS AND TEMPLATES
# ---------------------------------------------------------------------------

ROOT_URLCONF = "config.urls"

WSGI_APPLICATION = "config.wsgi.application"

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
                "core.context.workspace",
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# DATABASE: LOCAL SQLITE
# ---------------------------------------------------------------------------

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "dev.sqlite3",
        "OPTIONS": {
            "timeout": 30,
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# AUTHENTICATION
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = "accounts.User"

LOGIN_URL = "/app/manager/"

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

if env_bool("USE_ARGON2", False):
    PASSWORD_HASHERS.insert(
        0,
        "django.contrib.auth.hashers.Argon2PasswordHasher",
    )
    PASSWORD_HASHERS.append(
        "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    )
    PASSWORD_HASHERS = list(dict.fromkeys(PASSWORD_HASHERS))

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

if "test" in sys.argv[1:2]:
    PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.MD5PasswordHasher",
    ]

# ---------------------------------------------------------------------------
# SESSIONS AND SECURITY
# ---------------------------------------------------------------------------

SESSION_COOKIE_AGE = env_int("SESSION_IDLE_MINUTES", 30) * 60

SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"

CSRF_COOKIE_SAMESITE = "Strict"

X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True

# ---------------------------------------------------------------------------
# POS SECURITY
# ---------------------------------------------------------------------------

MAX_TILLS = env_int("MAX_TILLS", 2)

APPROVAL_TOKEN_MINUTES = env_int("APPROVAL_TOKEN_MINUTES", 2)
POS_AUTH_MINUTES = env_int("POS_AUTH_MINUTES", 5)

LOCKOUT_MAX_ATTEMPTS = env_int("LOCKOUT_MAX_ATTEMPTS", 5)
LOCKOUT_MINUTES = env_int("LOCKOUT_MINUTES", 5)

BIOMETRIC_ENABLED = env_bool("BIOMETRIC_ENABLED", False)

DESKTOP_SHELL_SECRET = env("DESKTOP_SHELL_SECRET", "")
INTEGRATION_SETTINGS_KEY = env("INTEGRATION_SETTINGS_KEY", "")

ORDINARY_DISCOUNT_MAX_PERCENT = env_int(
    "ORDINARY_DISCOUNT_MAX_PERCENT",
    5,
)

# ---------------------------------------------------------------------------
# TIME AND LANGUAGE
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-ke"
TIME_ZONE = "Africa/Nairobi"

USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# STATIC AND MEDIA
# ---------------------------------------------------------------------------

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"

MEDIA_ROOT = Path(
    env("WINESPOS_MEDIA_ROOT", str(BASE_DIR / "media"))
)

# ---------------------------------------------------------------------------
# BACKUPS
# ---------------------------------------------------------------------------

BACKUP_DIR = Path(
    env("WINESPOS_BACKUP_DIR", str(BASE_DIR / "backups"))
)

BACKUP_COPY_DIR = env("WINESPOS_BACKUP_COPY_DIR", "")

BACKUP_KEEP = env_int("BACKUP_KEEP", 30)
BACKUP_STALE_HOURS = env_int("BACKUP_STALE_HOURS", 26)

FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

# ---------------------------------------------------------------------------
# SHOP SYNCHRONIZATION
# ---------------------------------------------------------------------------

SYNC_ENABLED = env_bool("SYNC_ENABLED", False)

SYNC_SERVER_URL = env("SYNC_SERVER_URL", "")
SYNC_TOKEN = env("SYNC_TOKEN", "")

SYNC_INTERVAL_MINUTES = env_int("SYNC_INTERVAL_MINUTES", 30)
SYNC_TIMEOUT_SECONDS = env_int("SYNC_TIMEOUT_SECONDS", 120)

SYNC_PULL_MPESA = env_bool("SYNC_PULL_MPESA", True)

SYNC_MAX_UPLOAD_MB = env_int("SYNC_MAX_UPLOAD_MB", 500)

SYNC_INBOX_DIR = env(
    "SYNC_INBOX_DIR",
    str(BASE_DIR / "sync_inbox"),
)

SYNC_INBOX_KEEP = env_int("SYNC_INBOX_KEEP", 60)

SYNC_TUNNEL_AUTHORIZED_KEYS = env(
    "SYNC_TUNNEL_AUTHORIZED_KEYS",
    "",
)

SYNC_TUNNEL_PORT = env_int("SYNC_TUNNEL_PORT", 8021)

# ---------------------------------------------------------------------------
# KRA eTIMS
# ---------------------------------------------------------------------------

ETIMS_MODE = env("ETIMS_MODE", "off").strip().lower()

if ETIMS_MODE not in ("off", "sandbox", "live"):
    raise ImproperlyConfigured(
        "ETIMS_MODE must be off, sandbox or live"
    )

ETIMS_INTEGRATION = env("ETIMS_INTEGRATION", "vscu").strip().lower()

ETIMS_BASE_URL = env("ETIMS_BASE_URL", "")
ETIMS_BRANCH_ID = env("ETIMS_BRANCH_ID", "00")
ETIMS_DEVICE_SERIAL = env("ETIMS_DEVICE_SERIAL", "")
ETIMS_COMM_KEY = env("ETIMS_COMM_KEY", "")

ETIMS_TIMEOUT_SECONDS = env_int("ETIMS_TIMEOUT_SECONDS", 8)

ETIMS_QR_URL_TEMPLATE = env("ETIMS_QR_URL_TEMPLATE", "")

# ---------------------------------------------------------------------------
# M-PESA: SAFARICOM DARAJA
# ---------------------------------------------------------------------------

MPESA_ENV = env("MPESA_ENV", "sandbox").strip().lower()

if MPESA_ENV not in ("sandbox", "live"):
    raise ImproperlyConfigured(
        "MPESA_ENV must be sandbox or live"
    )

MPESA = {
    "ENV": MPESA_ENV,

    "CONSUMER_KEY": env("MPESA_CONSUMER_KEY", ""),
    "CONSUMER_SECRET": env("MPESA_CONSUMER_SECRET", ""),

    "SHORTCODE": env("MPESA_SHORTCODE", ""),
    "TILL_NUMBER": env("MPESA_TILL_NUMBER", ""),

    "PASSKEY": env("MPESA_PASSKEY", ""),

    "ACCOUNT_TYPE": env("MPESA_ACCOUNT_TYPE", "till").strip().lower(),

    "CALLBACK_BASE_URL": env("MPESA_CALLBACK_BASE_URL", ""),
    "CALLBACK_SECRET": env("MPESA_CALLBACK_SECRET", ""),

    "TIMEOUT": env_int("MPESA_TIMEOUT_SECONDS", 12),

    "INITIATOR_NAME": env("MPESA_INITIATOR_NAME", ""),
    "SECURITY_CREDENTIAL": env("MPESA_SECURITY_CREDENTIAL", ""),

    "ALLOWED_IPS": env("MPESA_ALLOWED_IPS", ""),
    "TRUST_PROXY": env_bool("MPESA_TRUST_PROXY", False),

    "RELAY_URL": env("MPESA_RELAY_URL", ""),
    "RELAY_TOKEN": env("MPESA_RELAY_TOKEN", ""),
}