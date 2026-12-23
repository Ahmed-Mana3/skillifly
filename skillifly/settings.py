"""
Django settings for skillifly project.

Environment variables are loaded from a .env file (python-dotenv).
Copy .env.example to .env and fill in real values before deployment.
"""

# Affiliate Program Integration
import os

from pathlib import Path
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env file if it exists (ignored in production where env vars are set
# at the OS/systemd level).
load_dotenv(BASE_DIR / ".env", override=True)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _env_bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "y", "on"}


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

# SECURITY WARNING: keep the secret key used in production secret!
# Required in production. Falls back to an insecure placeholder for local dev ONLY.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    _debug_check = _env_bool("DJANGO_DEBUG", default=True)
    if not _debug_check:
        raise RuntimeError(
            "DJANGO_SECRET_KEY environment variable is not set. "
            "This is required when DJANGO_DEBUG=False (production)."
        )
    # Local dev fallback — never use this in production.
    SECRET_KEY = "dev-insecure-placeholder-change-me"  # noqa: S105

# SECURITY WARNING: don't run with debug turned on in production!
# Set DJANGO_DEBUG=False in your .env (or environment) for production.
DEBUG = _env_bool("DJANGO_DEBUG", default=True)

# Comma-separated list of hosts/domains your site can serve.
# In production, we allow '*' so that custom domains can reach the app,
# then we validate them in CustomDomainMiddleware.
ALLOWED_HOSTS = ["*"]

SITE_ID = int(os.environ.get("DJANGO_SITE_ID", "1"))

# Vercel sets VERCEL=1 while building and while serving. There the project folder is read-only,
# there is no worker process and the site answers on <project>.vercel.app.
ON_VERCEL = bool(os.environ.get("VERCEL"))
VERCEL_HOSTS = [
    h for h in (
        os.environ.get(name, "").strip().lower()
        for name in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL", "VERCEL_BRANCH_URL")
    ) if h
]

# Hosts that are the Skillifly site itself (never a user's custom domain), in addition to the
# built-in list in core.middleware.CustomDomainMiddleware. Comma-separated in DJANGO_EXTRA_MAIN_HOSTS.
EXTRA_MAIN_HOSTS = frozenset(
    [h.strip().lower() for h in os.environ.get("DJANGO_EXTRA_MAIN_HOSTS", "").split(",") if h.strip()]
    + VERCEL_HOSTS
)

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.sitemaps',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
    'django_celery_results',
    'core',
    'django_ckeditor_5',
    'blog',
    'payments',
    'portfolios',
    'builder',
    'analytics',
    'school',
    'agent',
]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------

MIDDLEWARE = [
    'core.middleware.LocalhostRedirectMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'core.middleware.CustomDomainMiddleware',
    'core.middleware.SubdomainRoutingMiddleware',
    'core.middleware.LanguagePreferenceMiddleware',
    'django.middleware.common.CommonMiddleware',
    'core.middleware.DynamicCsrfTrustedOriginsMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.middleware.UpdateLastSeenMiddleware',
]

# Share sessions across subdomains
_cookie_domain = os.environ.get("DJANGO_COOKIE_DOMAIN")
if _cookie_domain is not None or ON_VERCEL:
    # DJANGO_COOKIE_DOMAIN=.example.com shares cookies across subdomains; empty (the default on
    # Vercel) keeps them on the exact host, which is what a *.vercel.app address needs: browsers
    # refuse a cookie for '.skillifly.cloud' there, and sign-in would silently fail.
    SESSION_COOKIE_DOMAIN = (_cookie_domain or "").strip() or None
    CSRF_COOKIE_DOMAIN = SESSION_COOKIE_DOMAIN
elif DEBUG:
    # Browsers block cross-subdomain cookies on 'localhost'.
    # To test locally, access the site via http://lvh.me:8000 instead of localhost.
    SESSION_COOKIE_DOMAIN = '.lvh.me'
    CSRF_COOKIE_DOMAIN = '.lvh.me'
else:
    SESSION_COOKIE_DOMAIN = '.skillifly.cloud'
    CSRF_COOKIE_DOMAIN = '.skillifly.cloud'

ROOT_URLCONF = 'skillifly.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.auth_providers',
                'core.context_processors.navbar_profile',
                'core.context_processors.site_globals',
                'core.context_processors.payment_funnel',
            ],
        },
    },
]

WSGI_APPLICATION = 'skillifly.wsgi.application'

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
# Chosen entirely by DATABASE_URL (no credentials in this file):
#   postgresql://user:pass@ep-xxx-pooler.region.aws.neon.tech/dbname?sslmode=require   (Neon)
#   mysql://user:pass@127.0.0.1:3306/dbname                                              (old VPS MySQL)
#   sqlite:///D:/path/to/file.sqlite3                                                    (rehearsals)
# Special characters in the password must be percent-encoded (# -> %23, @ -> %40, / -> %2F).
# No DATABASE_URL: local db.sqlite3, which is refused when DJANGO_DEBUG=False so production can
# never silently come up on an empty database.

from django.core.exceptions import ImproperlyConfigured


def _database_from_url(url: str) -> dict:
    from urllib.parse import parse_qsl, unquote, urlparse

    p = urlparse(url.strip())
    scheme = p.scheme.lower()
    if scheme in ("sqlite", "sqlite3"):
        path = unquote(p.path)
        if len(path) > 2 and path[0] == "/" and path[2] == ":":  # sqlite:///C:/x.db -> C:/x.db
            path = path[1:]
        if not path:
            raise ImproperlyConfigured("DATABASE_URL sqlite:/// needs a file path")
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": path}

    try:
        port, bad_port = p.port, False
    except ValueError:  # e.g. an unencoded ':' in the password
        port, bad_port = None, True
    name = unquote(p.path.lstrip("/"))
    if bad_port or p.fragment or not p.hostname or not name:
        raise ImproperlyConfigured(
            "DATABASE_URL is not a valid database address (it needs user, host and database name). "
            "If the password contains # @ / : or %, percent-encode them (# -> %23)."
        )
    db = {
        "NAME": name,
        "USER": unquote(p.username or ""),
        "PASSWORD": unquote(p.password or ""),
        "HOST": p.hostname,
        "PORT": str(port or ""),
        "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
    }
    if scheme in ("postgres", "postgresql", "pgsql"):
        db["ENGINE"] = "django.db.backends.postgresql"
        # libpq options from the query string (Neon gives sslmode=require&channel_binding=require).
        db["OPTIONS"] = dict(parse_qsl(p.query))
        if p.hostname not in ("localhost", "127.0.0.1", "::1"):
            db["OPTIONS"].setdefault("sslmode", "require")
        if "-pooler." in p.hostname:
            # Neon's pooled endpoint is PgBouncer in transaction mode: server-side cursors break there.
            db["DISABLE_SERVER_SIDE_CURSORS"] = True
    elif scheme == "mysql":
        db["ENGINE"] = "django.db.backends.mysql"
    else:
        raise ImproperlyConfigured(f"DATABASE_URL scheme '{scheme}' is not supported (use postgresql, mysql or sqlite)")
    return db


_db_url = os.environ.get("DATABASE_URL", "").strip()
if _db_url:
    DATABASES = {"default": _database_from_url(_db_url)}
else:
    if not DEBUG:
        raise ImproperlyConfigured("DATABASE_URL must be set when DJANGO_DEBUG=False")
    # Local development only.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# ---------------------------------------------------------------------------
# Password Validation
# ---------------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ---------------------------------------------------------------------------
# Internationalisation
# ---------------------------------------------------------------------------

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static & Media Files
# ---------------------------------------------------------------------------

# URL prefix for static files served by the web server / WhiteNoise.
STATIC_URL = '/static/'

# Absolute path where `collectstatic` writes files.
# On the VPS: sudo mkdir -p /var/www/skillifly/staticfiles && chown www-data
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')

# Additional directories to search for static files (dev source).
STATICFILES_DIRS = [
    os.path.join(BASE_DIR, 'static'),
]

# User-uploaded files. MEDIA_ROOT stays the local folder (dev, tests, and the source for
# `copy_media_to_r2`); MEDIA_URL changes to the R2 domain when MEDIA_STORAGE=r2.
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

# Where uploads live:
#   MEDIA_STORAGE=local (default) -> MEDIA_ROOT on this server, served by Nginx at /media/
#   MEDIA_STORAGE=r2              -> Cloudflare R2: public files in R2_MEDIA_BUCKET behind
#                                    R2_MEDIA_DOMAIN, payment receipts in R2_PRIVATE_BUCKET
#                                    (never public; admins get links that expire after an hour)
# The "private" storage holds payment receipts (ManualPayment.receipt_image).
# Static files keep plain StaticFilesStorage, which is what production has been using
# (the old STATICFILES_STORAGE setting was removed in Django 5.1 and had no effect).
MEDIA_STORAGE = os.environ.get("MEDIA_STORAGE", "local").strip().lower()

R2_ACCOUNT_ID = os.environ.get("R2_ACCOUNT_ID", "") or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
R2_ACCESS_KEY_ID = os.environ.get("R2_ACCESS_KEY_ID", "")
R2_SECRET_ACCESS_KEY = os.environ.get("R2_SECRET_ACCESS_KEY", "")
R2_MEDIA_BUCKET = os.environ.get("R2_MEDIA_BUCKET", "")
R2_PRIVATE_BUCKET = os.environ.get("R2_PRIVATE_BUCKET", "")
R2_MEDIA_DOMAIN = os.environ.get("R2_MEDIA_DOMAIN", "").strip().strip("/").removeprefix("https://")


def _r2_options(bucket: str, public: bool) -> dict:
    """django-storages S3 options for one R2 bucket (also used by `copy_media_to_r2`)."""
    from botocore.config import Config

    opts = {
        "bucket_name": bucket,
        "access_key": R2_ACCESS_KEY_ID,
        "secret_key": R2_SECRET_ACCESS_KEY,
        "endpoint_url": f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
        "region_name": "auto",
        "default_acl": None,          # R2 has no object ACLs; access is per bucket
        "file_overwrite": False,      # same behaviour as local storage: never replace a file
        # Only send checksums when the API requires them (R2 rejected boto3's newer default ones).
        "client_config": Config(
            signature_version="s3v4",
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            retries={"max_attempts": 5, "mode": "standard"},
        ),
    }
    if public:
        opts.update({
            "custom_domain": R2_MEDIA_DOMAIN,
            "querystring_auth": False,
            "object_parameters": {"CacheControl": "public, max-age=2592000"},
        })
    else:
        opts.update({"querystring_auth": True, "querystring_expire": 3600})
    return opts


_R2_REQUIRED = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
                "R2_MEDIA_BUCKET", "R2_PRIVATE_BUCKET", "R2_MEDIA_DOMAIN")
_r2_missing = [n for n in _R2_REQUIRED if not globals()[n]]
# Built whenever R2 is configured, even with MEDIA_STORAGE=local, so `copy_media_to_r2`
# can fill the buckets before the switch.
R2_PUBLIC_OPTIONS = None if _r2_missing else _r2_options(R2_MEDIA_BUCKET, public=True)
R2_PRIVATE_OPTIONS = None if _r2_missing else _r2_options(R2_PRIVATE_BUCKET, public=False)

if MEDIA_STORAGE == "r2":
    if _r2_missing:
        raise ImproperlyConfigured(f"MEDIA_STORAGE=r2 but these are not set: {', '.join(_r2_missing)}")
    MEDIA_URL = f"https://{R2_MEDIA_DOMAIN}/"
    STORAGES = {
        "default": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": R2_PUBLIC_OPTIONS},
        "private": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": R2_PRIVATE_OPTIONS},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
elif MEDIA_STORAGE == "local":
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "private": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
else:
    raise ImproperlyConfigured(f"MEDIA_STORAGE must be 'local' or 'r2', not '{MEDIA_STORAGE}'")


# ---------------------------------------------------------------------------
# Upload Limits (Increased for high-res portfolio media)
# ---------------------------------------------------------------------------
# Standardizes limit at 100MB for all environments.
DATA_UPLOAD_MAX_MEMORY_SIZE = 104857600  # 100 MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 104857600  # 100 MB

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = 'core.CustomUser'

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

LOGIN_URL = 'signin'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'signin'
CSRF_FAILURE_VIEW = 'core.views.csrf_failure_view'

# allauth settings
ACCOUNT_ADAPTER = "core.adapters.SkillliflyAccountAdapter"
ACCOUNT_LOGIN_METHODS = {"username", "email"}
ACCOUNT_EMAIL_VERIFICATION = "none"
ACCOUNT_LOGIN_ON_GET = True
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
ACCOUNT_EMAIL_SUBJECT_PREFIX = ""

# Usernames that would shadow a site route (portfolios live at /<username>/, and the
# portfolios URLConf is last, so a route wins over a user with the same name).
RESERVED_USERNAMES = frozenset({
    "welcome", "launch", "dashboard", "builder", "signup", "signin", "logout", "themes", "profile",
    "payment", "preview", "examples", "hire", "review", "ar", "blog", "manage", "admin",
    "accounts", "videos", "email", "static", "media", "api", "agent", "school", "affiliate",
    "contact", "terms", "privacy", "analytics", "image-thumb", "manual-pay", "fawaterk",
    "verify-email", "resend-otp", "toggle-visibility", "client_dashboard", "client_reviews",
    "school_admin_dashboard", "my-school-stats", "review-the-website", "robots.txt",
    "sitemap.xml", "llms.txt", "sw.js", "ckeditor5",
})
ACCOUNT_USERNAME_BLACKLIST = sorted(RESERVED_USERNAMES)

# Absolute base URL used in emails (nudges link back to the site).
_default_site_url = "https://skillifly.cloud"
if ON_VERCEL and os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
    _default_site_url = "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"].strip()
SITE_BASE_URL = os.environ.get("SITE_BASE_URL", _default_site_url).rstrip("/")

# Name used in the personal "quick question" nudge email ("I'm <name>, I built Skillifly").
# Leave empty to send it as "We built Skillifly".
NUDGE_FOUNDER_NAME = os.environ.get("NUDGE_FOUNDER_NAME", "")

# Optional Microsoft Clarity project id: session recordings on signup/dashboard/builder/welcome.
CLARITY_PROJECT_ID = os.environ.get("CLARITY_PROJECT_ID", "")

SOCIALACCOUNT_AUTO_SIGNUP = False
SOCIALACCOUNT_QUERY_EMAIL = True
SOCIALACCOUNT_EMAIL_REQUIRED = True
SOCIALACCOUNT_ADAPTER = "core.adapters.SkilliflySocialAccountAdapter"
# Seconds to wait for Google per attempt (default 5); the adapter retries a stalled connection.
SOCIALACCOUNT_REQUESTS_TIMEOUT = int(os.environ.get("SOCIALACCOUNT_REQUESTS_TIMEOUT", "8"))

# Google OAuth2 — credentials come exclusively from environment variables.
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    SOCIALACCOUNT_PROVIDERS = {
        "google": {
            "APP": {
                "client_id": GOOGLE_CLIENT_ID,
                "secret": GOOGLE_CLIENT_SECRET,
                "key": "",
            },
            "SCOPE": ["profile", "email"],
            "AUTH_PARAMS": {"access_type": "online"},
        }
    }



# Optional coupon code to bypass payment (e.g. for staging/testing).
# Leave empty to disable.
SKILLIFLY_COUPON_CODE = os.environ.get("SKILLIFLY_COUPON_CODE", "")

# ---------------------------------------------------------------------------
# Fawaterk Payment Gateway
# ---------------------------------------------------------------------------
FAWATERK_CLIENT_ID = os.environ.get('FAWATERK_CLIENT_ID', '')
FAWATERK_CLIENT_SECRET = os.environ.get('FAWATERK_CLIENT_SECRET', '')
FAWATERK_VENDOR_KEY = os.environ.get('FAWATERK_VENDOR_API_KEY', '')
FAWATERK_ENV = os.environ.get('FAWATERK_ENV', 'test')
FAWATERK_BASE_URL = (
    'https://app.fawaterk.com' if FAWATERK_ENV == 'live'
    else 'https://staging.fawaterk.com'
)

# ---------------------------------------------------------------------------
# Payment — Manual (InstaPay / Vodafone Cash) + Gemini AI Verification
# ---------------------------------------------------------------------------
# Gemini Vision API key used to verify receipt screenshots.
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "YOUR_GEMINI_API_KEY")

# The recipient phone number users must send money to.
MANUAL_PAYMENT_RECIPIENT = os.environ.get("MANUAL_PAYMENT_RECIPIENT", "+201020966071")


# ---------------------------------------------------------------------------
# Cloudflare Stream (video hosting / transcoding)
# ---------------------------------------------------------------------------
# Video bytes never touch this server: the browser uploads straight to
# Cloudflare with the tus protocol using a one-time URL that Django requests
# on the user's behalf. The API token stays server-side and is never sent
# to the browser.
CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "2f1db5c9cd66cff1901c30b702473c73")
CLOUDFLARE_STREAM_CUSTOMER_SUBDOMAIN = os.environ.get(
    "CLOUDFLARE_STREAM_CUSTOMER_SUBDOMAIN",
    "customer-77q2hblzjugdia3y.cloudflarestream.com",
)
# "Stream" template API token with Edit permission (My Profile -> API Tokens).
# NEVER commit this value — it is env-only.
CLOUDFLARE_STREAM_API_TOKEN = os.environ.get("CLOUDFLARE_STREAM_API_TOKEN", "")
# Returned once when the webhook is registered. See the
# `register_cloudflare_stream_webhook` management command. Env-only.
CLOUDFLARE_STREAM_WEBHOOK_SECRET = os.environ.get("CLOUDFLARE_STREAM_WEBHOOK_SECRET", "")

# Per-file ceiling enforced in the browser *and* re-checked server-side, so a
# hand-crafted request cannot bypass it. The browser compresses each upload to fit it.
VIDEO_MAX_UPLOAD_BYTES = int(os.environ.get("VIDEO_MAX_UPLOAD_BYTES", str(500 * 1024 * 1024)))
# Longest video one upload may be, in seconds.
VIDEO_MAX_DURATION_SECONDS = int(os.environ.get("VIDEO_MAX_DURATION_SECONDS", str(15 * 60)))

# New uploads go to this private R2 bucket (core/r2_video.py). The browser PUTs the file with
# signed links and visitors stream it with signed links, so the bucket is never public.
# It uses the R2_* keys above; empty = uploads are off.
R2_VIDEO_BUCKET = os.environ.get("R2_VIDEO_BUCKET", "")
R2_ENDPOINT_URL = os.environ.get("R2_ENDPOINT_URL", "") or f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"

# Uploading is part of the annual plan only, and it is counted in videos, not bytes: this many
# with the plan, plus each running StoragePack and Profile.extra_videos. See CustomUser.video_quota.
VIDEO_ANNUAL_VIDEOS = int(os.environ.get("VIDEO_ANNUAL_VIDEOS", "10"))
# Days a lapsed annual subscriber has to renew before their uploads are deleted.
VIDEO_RETENTION_DAYS = int(os.environ.get("VIDEO_RETENTION_DAYS", "60"))
# Custom domains are added to our Vercel project with this token (core/domains.py). Empty = by hand, `vercel domains add <domain> skillifly`.
# The two ids are not secret; Vercel sets VERCEL_PROJECT_ID itself.
VERCEL_API_TOKEN = os.environ.get("VERCEL_API_TOKEN", "").strip()
VERCEL_PROJECT_ID = os.environ.get("VERCEL_PROJECT_ID") or "prj_8d4j0W7idPhSxyQ80GPUK1cuss7l"
VERCEL_TEAM_ID = os.environ.get("VERCEL_TEAM_ID") or "team_klMTrlhpebqNm3S8pl1NTMni"
# Vercel Cron sends this as "Authorization: Bearer ..." to the daily cleanup URL. Empty = the URL refuses everyone.
CRON_SECRET = os.environ.get("CRON_SECRET", "")


# ---------------------------------------------------------------------------
# Celery (async tasks)
# ---------------------------------------------------------------------------

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = "django-db"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"

# In development, run tasks synchronously (no worker required).
# In production, set CELERY_TASK_ALWAYS_EAGER=0 and run a Celery worker.
# Vercel has no worker process, so tasks always run inline there.
CELERY_TASK_ALWAYS_EAGER = ON_VERCEL or _env_bool("CELERY_TASK_ALWAYS_EAGER", default=DEBUG)

# ---------------------------------------------------------------------------
# Security Hardening (always on, tightened in production)
# ---------------------------------------------------------------------------

# Safe for both dev and prod — no negative side effects.
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "SAMEORIGIN"
# YouTube requires the Referer header for embedded players; "same-origin"
# suppresses it on cross-origin requests and causes Error 153.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

if not DEBUG:
    # Cookie security — only activate when HTTPS is in use.
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    CSRF_COOKIE_HTTPONLY = False  # Required for AJAX CSRF reads

    # Trusted origins for CSRF (required when behind a reverse proxy).
    # Example: DJANGO_CSRF_TRUSTED_ORIGINS=https://skillifly.cloud,https://www.skillifly.cloud
    CSRF_TRUSTED_ORIGINS = [
        o.strip()
        for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
        if o.strip()
    ] + [f"https://{h}" for h in VERCEL_HOSTS]

    # Custom domains are added dynamically at runtime by
    # core.middleware.DynamicCsrfTrustedOriginsMiddleware so that
    # newly-verified domains work without restarting Gunicorn.

    # Required when behind a reverse proxy (Nginx) to detect HTTPS.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

    # HTTP Strict Transport Security — enable only after HTTPS is confirmed working.
    # Set DJANGO_SECURE_HSTS=True in .env to activate.
    if _env_bool("DJANGO_SECURE_HSTS", default=False):
        SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_SECURE_HSTS_SECONDS", "31536000"))
        SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True)
        SECURE_HSTS_PRELOAD = _env_bool("DJANGO_SECURE_HSTS_PRELOAD", default=True)
        SECURE_SSL_REDIRECT = True


# ---------------------------------------------------------------------------
# Email Configuration (SMTP)
# ---------------------------------------------------------------------------
# In production, uses SMTP. In development (DEBUG=True), logs to console.

# Support testing actual emails even in development if EMAIL_HOST is provided
if DEBUG and not os.environ.get("EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.hostinger.com")
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "465"))
    EMAIL_USE_SSL = _env_bool("EMAIL_USE_SSL", default=True)
    EMAIL_USE_TLS = _env_bool("EMAIL_USE_TLS", default=False)
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "social@skillifly.cloud")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
    DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Skillifly <social@skillifly.cloud>")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
# Writes INFO+ to stdout (captured by systemd/journald on the VPS)
# and WARNING+ to a rotating file for persistence.
LOGS_DIR = os.path.join(BASE_DIR, "logs")
# No log file where the project folder is read-only (Vercel): stdout goes to the platform's logs.
_LOG_TO_FILE = not ON_VERCEL
if _LOG_TO_FILE:
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
    except OSError:
        _LOG_TO_FILE = False
_APP_LOG_HANDLERS = ["console", "file"] if _LOG_TO_FILE else ["console"]
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {process:d} {thread:d} {message}",
            "style": "{",
        },
        "simple": {
            "format": "{levelname} {asctime} {message}",
            "style": "{",
        },
    },
    "filters": {
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
        "require_debug_true": {
            "()": "django.utils.log.RequireDebugTrue",
        },
    },
    "handlers": {
        "console": {
            "level": "INFO",
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "file": {
            "level": "WARNING",
            "class": "logging.handlers.RotatingFileHandler",
            "filename": os.path.join(LOGS_DIR, "django.log"),
            "maxBytes": 1024 * 1024 * 5,  # 5 MB
            "backupCount": 5,
            "formatter": "verbose",
            "filters": ["require_debug_false"],
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "WARNING",
    },
    "loggers": {
        "django": {
            "handlers": _APP_LOG_HANDLERS,
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        "django.request": {
            "handlers": _APP_LOG_HANDLERS,
            "level": "ERROR",
            "propagate": False,
        },
        "core": {
            "handlers": _APP_LOG_HANDLERS,
            "level": "INFO",
            "propagate": False,
        },
    },
}
if not _LOG_TO_FILE:
    del LOGGING["handlers"]["file"]

# ---------------------------------------------------------------------------
# CKEditor 5 Configuration
# ---------------------------------------------------------------------------
customColorPalette = [
    {
        'color': 'hsl(4, 90%, 58%)',
        'label': 'Red'
    },
    {
        'color': 'hsl(340, 82%, 52%)',
        'label': 'Pink'
    },
    {
        'color': 'hsl(291, 64%, 42%)',
        'label': 'Purple'
    },
    {
        'color': 'hsl(262, 52%, 47%)',
        'label': 'Deep Purple'
    },
    {
        'color': 'hsl(231, 48%, 48%)',
        'label': 'Indigo'
    },
    {
        'color': 'hsl(207, 90%, 54%)',
        'label': 'Blue'
    },
]

CKEDITOR_5_UPLOADS_FOLDER = 'uploads/'

CKEDITOR_5_CONFIGS = {
    'default': {
        'toolbar': ['heading', '|', 'bold', 'italic', 'link',
                    'bulletedList', 'numberedList', 'blockQuote', 'imageUpload', ],
    },
    'extends': {
        'blockToolbar': [
            'paragraph', 'heading1', 'heading2', 'heading3',
            '|',
            'bulletedList', 'numberedList',
            '|',
            'blockQuote',
        ],
        'toolbar': {
            'items': [
                'heading', '|',
                'bold', 'italic', 'underline', 'strikethrough', '|',
                'link', 'insertImage', 'imageUpload', 'mediaEmbed', '|',
                'bulletedList', 'numberedList', 'todoList', '|',
                'outdent', 'indent', 'blockQuote', '|',
                'insertTable', 'codeBlock', 'sourceEditing', '|',
                'fontSize', 'fontColor', 'fontBackgroundColor', 'removeFormat',
            ],
            'shouldNotGroupWhenFull': False,
        },
        'image': {
            'toolbar': ['imageTextAlternative', '|', 'imageStyle:alignLeft',
                        'imageStyle:alignRight', 'imageStyle:alignCenter', 'imageStyle:side',  '|'],
            'styles': [
                'full',
                'side',
                'alignLeft',
                'alignRight',
                'alignCenter',
            ]
        },
        'table': {
            'contentToolbar': [ 'tableColumn', 'tableRow', 'mergeTableCells',
            'tableProperties', 'tableCellProperties' ],
            'formatBlocks': [
                {
                    'name': 'Normal',
                    'value': 'p',
                },
                {
                    'name': 'Heading 1',
                    'value': 'h1',
                },
                {
                    'name': 'Heading 2',
                    'value': 'h2',
                },
                {
                    'name': 'Heading 3',
                    'value': 'h3',
                },
                {
                    'name': 'Heading 4',
                    'value': 'h4',
                },
                {
                    'name': 'Heading 5',
                    'value': 'h5',
                },
                {
                    'name': 'Heading 6',
                    'value': 'h6',
                }
            ]
        },
        'heading': {
            'options': [
                {'model': 'paragraph', 'title': 'Paragraph', 'class': 'ck-heading_paragraph'},
                {'model': 'heading1', 'view': 'h1', 'title': 'Heading 1', 'class': 'ck-heading_heading1'},
                {'model': 'heading2', 'view': 'h2', 'title': 'Heading 2', 'class': 'ck-heading_heading2'},
                {'model': 'heading3', 'view': 'h3', 'title': 'Heading 3', 'class': 'ck-heading_heading3'}
            ]
        }
    },
    'rtl': {
        'toolbar': {
            'items': [
                'heading', '|',
                'bold', 'italic', 'underline', 'strikethrough', '|',
                'link', 'insertImage', 'imageUpload', 'mediaEmbed', '|',
                'bulletedList', 'numberedList', 'todoList', '|',
                'outdent', 'indent', 'blockQuote', '|',
                'insertTable', 'codeBlock', 'sourceEditing', '|',
                'fontSize', 'fontColor', 'fontBackgroundColor', 'removeFormat',
            ],
            'shouldNotGroupWhenFull': False,
        },
        'language': 'ar',
    }
}
