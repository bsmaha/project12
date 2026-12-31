"""Project12 settings.

Every secret comes from the environment. With P12_DEBUG off, a missing secret is a start-up error,
not a silent insecure default (pattern from HashCP's account service; see docs/REUSE-AUDIT.md).
"""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return (os.environ.get(name) or ("1" if default else "0")).lower() in ("1", "true", "yes", "on")


DEBUG = env_bool("P12_DEBUG", False)
TESTING = env_bool("P12_TESTING", False) or "pytest" in os.path.basename(sys.argv[0] if sys.argv else "")
SECRET_KEY = env("P12_SECRET_KEY") or ("dev-only-insecure-key" if DEBUG or TESTING else None)
if not SECRET_KEY:
    raise RuntimeError("P12_SECRET_KEY must be set when P12_DEBUG is off")

ALLOWED_HOSTS = [h.strip() for h in (env("P12_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver") or "").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in (env("P12_CSRF_TRUSTED_ORIGINS", "") or "").split(",") if o.strip()]
PUBLIC_BASE_URL = (env("P12_PUBLIC_BASE_URL", "http://localhost:8000") or "").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "training",
    "core",
    "donations",
    "health",
    "wellness",
    "nutrition",
    "measurements",
    "alcohol",
    "supplements",
    "coach",
    "oauth2_provider",
    "connector",
    "photos",
    "community",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.NoStorePrivateMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core.context.project12",
        "core.launch.context",
    ]},
}]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("P12_DB_NAME", "project12"),
        "USER": env("P12_DB_USER", "project12"),
        "PASSWORD": env("P12_DB_PASSWORD", "dev-only-local" if DEBUG or TESTING else ""),
        "HOST": env("P12_DB_HOST", "localhost"),
        "PORT": env("P12_DB_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "today"
LOGOUT_REDIRECT_URL = "home"
PASSWORD_RESET_TIMEOUT = 60 * 60
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
if TESTING:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

STATIC_URL = "/static/"
STATIC_ROOT = env("P12_STATIC_ROOT", str(BASE_DIR / "staticfiles"))
# The Android companion APK and its release file (health/downloads.py). Outside the checkout; never under static.
P12_DOWNLOADS_DIR = env("P12_DOWNLOADS_DIR", str(BASE_DIR.parent / "project12-downloads"))
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG or TESTING
                    else "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Transport and cookies. TLS terminates at the reverse proxy, which forwards to gunicorn on loopback.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if env_bool("P12_BEHIND_TLS_PROXY") else None
# gunicorn binds to loopback only, so the forwarded host can only come from Apache
# (an .htaccess [P] rewrite cannot preserve the Host header).
USE_X_FORWARDED_HOST = env_bool("P12_BEHIND_TLS_PROXY")
SECURE_SSL_REDIRECT = not DEBUG and not TESTING and env_bool("P12_SSL_REDIRECT", True)
SECURE_REDIRECT_EXEMPT = [r"^health$"]
SESSION_COOKIE_SECURE = not DEBUG and not TESTING
CSRF_COOKIE_SECURE = not DEBUG and not TESTING
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30
SECURE_HSTS_SECONDS = int(env("P12_HSTS_SECONDS", "0") or 0)  # raise after HTTPS is verified end to end
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 512 * 1024
P12_MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # all files of one request together
FILE_UPLOAD_HANDLERS = [
    "core.uploads.BoundedUploadHandler",
    "django.core.files.uploadhandler.MemoryFileUploadHandler",
    "django.core.files.uploadhandler.TemporaryFileUploadHandler",
]

# Email: console in development; Resend over HTTPS (anymail) in production. HTTPS, not SMTP: a blocked or slow
# port 587 hangs in connect() (Dogear's production finding).
RESEND_API_KEY = env("P12_RESEND_API_KEY", "")
if RESEND_API_KEY:
    EMAIL_BACKEND = "anymail.backends.resend.EmailBackend"
    ANYMAIL = {"RESEND_API_KEY": RESEND_API_KEY}
else:
    EMAIL_BACKEND = env("P12_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = env("P12_FROM_EMAIL", "Project12 <no-reply@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
EMAIL_SUBJECT_PREFIX = "[Project12] "  # only on mail to P12_ADMIN_EMAIL

# Rate limits need a cache shared by every gunicorn worker: the database cache (no extra service).
CACHES = {"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache" if DEBUG or TESTING else "django.core.cache.backends.db.DatabaseCache",
    "LOCATION": "p12_cache",
}}

# Product settings
PROJECT12_SUPPORT_URL = env("P12_SUPPORT_URL", "")
# In-app donations via Stripe Checkout (ported from FleetLeaks). Both keys set = the support card opens our own page.
STRIPE_SECRET_KEY = env("P12_STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = env("P12_STRIPE_WEBHOOK_SECRET", "")
YOUTUBE_API_KEY = env("P12_YOUTUBE_API_KEY", "")  # optional: admin-side candidate search only
ADMINS = [("Owner", a.strip()) for a in (env("P12_ADMIN_EMAIL", "") or "").split(",") if a.strip()]
PROJECT12_IMPORT_MAX_BYTES = 64 * 1024
PROJECT12_WELLNESS_IMPORT_MAX_BYTES = 2 * 1024 * 1024  # optional features: years of meals and measurements
# Training stages members may be moved into (#12). Stage 1 is the owner's starter program; 2-5 are drafts that no
# exercise professional has reviewed (docs/TRAINING-ENGINE.md). Comma-separated, e.g. "1,2".
P12_ACTIVE_STAGES = env("P12_ACTIVE_STAGES", "1")
# Full-body training (#29) is a draft that no exercise professional has reviewed: the owner decides whether to offer it (docs/TRAINING-ENGINE.md, section 12)
P12_FULL_BODY = env_bool("P12_FULL_BODY", False)
# Build your own program (#66, docs/OWN-PROGRAM.md): off until the owner opens it. Programs already started keep running when it is off.
P12_OWN_PROGRAM = env_bool("P12_OWN_PROGRAM", False)
# Closed unless explicitly opened. Personal testing creates the owner with `manage.py create_owner` instead.
PROJECT12_SIGNUP_OPEN = env_bool("P12_SIGNUP_OPEN", DEBUG or TESTING)
# Programs members share publicly (#66). Needs P12_OWN_PROGRAM as well; until then the home page says "Coming soon".
P12_SHARED_PROGRAMS = P12_OWN_PROGRAM and env_bool("P12_SHARED_PROGRAMS", False)
# Optional AI Coach (bring your own key). Off unless enabled; saving a key also needs the encryption secret, which
# lives only in the env file (never in the database or Git): 32 random bytes, base64. See docs/AI-COACH.md.
PROJECT12_COACH_ENABLED = env_bool("P12_COACH_ENABLED", False)
COACH_SECRET = env("P12_COACH_SECRET", "")
COACH_MODEL = env("P12_COACH_MODEL", "gpt-5.4-mini")

# Progress photos (#31), only in each member's own Google Drive (docs/GOOGLE-DRIVE.md). Off unless switched on AND the
# Google client is set up; the members' tokens are encrypted with COACH_SECRET.
GOOGLE_CLIENT_ID = env("P12_GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = env("P12_GOOGLE_CLIENT_SECRET", "")
P12_PHOTOS = env_bool("P12_PHOTOS", False) and bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and COACH_SECRET)
# Alcohol journal (#79, docs/ALCOHOL.md), an optional feature: off until the owner offers it. What members recorded stays theirs when it is off.
P12_ALCOHOL = env_bool("P12_ALCOHOL", False)
# The members' community (#87, docs/COMMUNITY.md): off until the owner opens it. Leaving it, and exporting what one wrote, work also while it is off.
P12_COMMUNITY = env_bool("P12_COMMUNITY", False)
# Answering a community by email (docs/COMMUNITY.md). Works only with all three. The key and the secret are those of a Resend account that only receives.
P12_REPLY_DOMAIN = (env("P12_REPLY_DOMAIN", "") or "").strip().lower()
P12_REPLY_API_KEY = env("P12_REPLY_API_KEY", "")
P12_REPLY_WEBHOOK_SECRET = env("P12_REPLY_WEBHOOK_SECRET", "")
P12_REPLY_EMAILS_A_DAY = int(env("P12_REPLY_EMAILS_A_DAY", "") or 40)  # to everybody together, because a free plan sends 100 a day and sign-up needs them too
PROJECT12_PERSONAL_TESTING = env_bool("P12_PERSONAL_TESTING", True)

# AI apps over MCP (#6, docs/MCP.md): ChatGPT and other MCP clients read a bounded training summary and draft changes
# the member applies on the website. Needs AI on (P12_COACH_ENABLED) as well; off unless both are set.
P12_MCP_ENABLED = env_bool("P12_MCP_ENABLED", False)
# Dynamic client registration only for these exact redirect URIs (comma separated); empty switches it off.
P12_MCP_DCR_REDIRECT_URIS = [u.strip() for u in (env("P12_MCP_DCR_REDIRECT_URIS", "") or "").split(",") if u.strip()]
# Client ID Metadata Documents only from these hosts (comma separated); empty switches CIMD off.
P12_MCP_CIMD_HOSTS = [h.strip() for h in (env("P12_MCP_CIMD_HOSTS", "") or "").split(",") if h.strip()]
OAUTH2_PROVIDER_APPLICATION_MODEL = "oauth2_provider.Application"
OAUTH2_PROVIDER = {
    "SCOPES": {
        "training:read": "Read your plan, stage checks and recent training (no notes, no email or name)",
        "plan:draft": "Draft plan changes for you to review and apply in Project12",
        "health:read": "Read sleep and resting heart rate copied from your phone",
        # Optional features (#27): wellness/ai.py. Each also needs the member's own switch, and is only offered while on.
        "nutrition:read": "Read your meals, recipes and food preferences",
        "nutrition:draft": "Draft meals for you to review and add in Project12",
        "supplements:read": "Read the supplements you track and how often you took them",
        "supplements:draft": "Draft other times for supplements you already track, for you to review",
        "measurements:read": "Read your last body measurements",
        "screenings:read": "Read your last screening results",
        "photos:read": "Look at your progress photos (each one it looks at is sent to the company behind this app)",
        "meal_photos:read": "Look at your meal photos, and what you recorded for those meals (each photo it looks at is sent to the company behind this app)",
        "meal_photos:draft": "Draft what you ate from a meal photo, for you to check and correct in Project12",
        "alcohol:read": "Read your alcohol records of the last 28 days, without names, notes or context",
        "alcohol_notes:read": "Read the names, notes and context of those alcohol records (only together with the permission above)",
    },
    "DEFAULT_SCOPES": ["training:read"],
    "OAUTH2_VALIDATOR_CLASS": "connector.oauth.Project12Validator",
    "PKCE_REQUIRED": True,
    "AUTHORIZATION_CODE_EXPIRE_SECONDS": 60,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 60 * 60,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 30 * 24 * 60 * 60,
    "ROTATE_REFRESH_TOKEN": True,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "REQUEST_APPROVAL_PROMPT": "force",
    "OAUTH2_RESPONSE_TYPES_SUPPORTED": ["code"],
    "OAUTH2_GRANT_TYPES_SUPPORTED": ["authorization_code", "refresh_token"],
    "OAUTH2_TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED": ["client_secret_post", "client_secret_basic", "none"],
    "ALLOWED_REDIRECT_URI_SCHEMES": ["https", "http"],
    "ALLOW_LOCALHOST_LOOPBACK": True,
    "ALLOW_URI_WILDCARDS": False,
    "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
    "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
    "COMPLIANT_BCP_RFC9700_REFRESH_TOKEN": True,
    "COMPLIANT_BCP_RFC9700_PKCE_REQUIRED": True,
    "CIMD_ENABLED": bool(P12_MCP_CIMD_HOSTS),
    "CIMD_REGISTRATION_PERMISSION_CLASSES": ("oauth2_provider.cimd.HostAllowlistCIMDPermission",),
    "CIMD_ALLOWED_HOSTS": P12_MCP_CIMD_HOSTS,
    "DCR_ENABLED": bool(P12_MCP_DCR_REDIRECT_URIS),
    "DCR_REGISTRATION_PERMISSION_CLASSES": ("connector.oauth.AllowlistedDCRPermission",),
    "OAUTH2_PROTECTED_RESOURCE_NAME": "Project12",
    "OAUTH2_PROTECTED_RESOURCE_BEARER_METHODS_SUPPORTED": ["header"],
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact": {"()": "core.logfilters.RedactSecrets"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "filters": ["redact"]}},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING"},
        "project12": {"handlers": ["console"], "level": "INFO"},
    },
}
SILENCED_SYSTEM_CHECKS = ["security.W004", "security.W021"]  # HSTS raised by env once HTTPS is verified

# Public launch (docs/LAUNCH.md). Analytics stay off unless an ID is set, and then load only on anonymous public pages
# after the visitor opts in. A Tag Manager container takes precedence; GA4 alone is used only without one.
P12_GTM_ID = env("P12_GTM_ID", "").strip()
P12_GA4_ID = env("P12_GA4_ID", "").strip()
# Where contact-form messages go. Empty: the contact page says the form isn't open yet.
P12_CONTACT_TO = env("P12_CONTACT_TO", "").strip()
