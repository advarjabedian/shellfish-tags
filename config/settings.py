"""Settings for the shellfish tag app. Everything deployment-specific comes from the environment."""

import importlib.util
import os
import sys
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path):
    """Read KEY=VALUE lines from a local .env file. Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


DEBUG = env_bool("DJANGO_DEBUG", False)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("Set DJANGO_SECRET_KEY (or DJANGO_DEBUG=1 for local work).")
    SECRET_KEY = "local-development-only"

ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
# Render sets the service's own address; accept it whatever name the service ended up with.
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "tags",
    "recalls",
    "watch",
]
# The sales funnel (leads/) is the founder's own tool and is left out of the public copy of the
# code; the app runs the same without it.
LEADS_ENABLED = importlib.util.find_spec("leads") is not None
if LEADS_ENABLED:
    INSTALLED_APPS.append("leads")

MIDDLEWARE = [
    "config.health.HealthCheckMiddleware",   # first: answers the host's health check, see health.py
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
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
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Sign-in goes through a backend that refuses further attempts after repeated failures.
AUTHENTICATION_BACKENDS = ["accounts.throttle.ThrottledModelBackend"]
# The admin lives at a path set per deployment, so it is not where every scanner looks.
ADMIN_URL = os.environ.get("ADMIN_URL", "admin/").strip("/") + "/"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "tags:dashboard"
LOGOUT_REDIRECT_URL = "login"

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("TIME_ZONE", "America/Los_Angeles")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# Tag photos. Locally they go in media/; in production in Cloudflare R2 (S3-compatible) when the
# R2_* settings are present, under R2_PREFIX in the bucket. Either way photos are private: they are
# never given a public URL, and the app serves them only to logged-in users of the same business.
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))
R2_ACCOUNT_ID = os.environ.get("R2_ACCOUNT_ID", "")
R2_BUCKET = os.environ.get("R2_BUCKET", "")
R2_PREFIX = os.environ.get("R2_PREFIX", "shellfish-tags").strip("/")
if R2_ACCOUNT_ID and R2_BUCKET and "test" not in sys.argv[1:2]:
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "access_key": os.environ.get("R2_ACCESS_KEY_ID", ""),
            "secret_key": os.environ.get("R2_SECRET_ACCESS_KEY", ""),
            "bucket_name": R2_BUCKET,
            "endpoint_url": f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
            "region_name": "auto",
            "signature_version": "s3v4",
            "location": R2_PREFIX,
            "default_acl": None,
            "querystring_auth": True,
            "file_overwrite": False,
        },
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Uploads: a phone photo can be 10 MB or more before it is shrunk for the reader.
DATA_UPLOAD_MAX_MEMORY_SIZE = 60 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
MAX_TAG_PHOTO_BYTES = 25 * 1024 * 1024
MAX_TAG_PHOTOS_PER_UPLOAD = 20

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    # Browsers that have visited once refuse plain http for a year.
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", str(365 * 24 * 3600)))

# --- The tag reader -------------------------------------------------------------------------

# The model that reads tag photos. The accuracy test (manage.py read_tags / score_tags) exists so
# this choice is made on measured numbers; see docs/reader.md.
TAG_READER_MODEL = os.environ.get("TAG_READER_MODEL", "claude-opus-5-5")
TAG_READER_EFFORT = os.environ.get("TAG_READER_EFFORT", "medium")
# "fake" returns a canned reading without calling the API (tests, and trying the screens with no key).
TAG_READER_BACKEND = os.environ.get("TAG_READER_BACKEND", "claude")

# Reading a tag takes a few seconds, so it runs in a background thread and the page polls.
# Tests set this so the read finishes inside the request.
RUN_JOBS_INLINE = env_bool("RUN_JOBS_INLINE", False)

# A tag is kept this many days after its container is emptied (NSSP Model Ordinance, Chapter X .05).
TAG_RETENTION_DAYS = 90

# Mapbox public token (pk.), for the closure maps. Without it the state pages show no map.
MAPBOX_TOKEN = os.environ.get("MAPBOX_TOKEN", "")

# --- Billing (Stripe) -----------------------------------------------------------------------
# A card is needed to get into the app (visitors get the free scans on the front page instead);
# the first charge comes after this many free days (one trial per business). Staff are never
# asked for a card and have no monthly limit, so the founder can demo freely.
TRIAL_DAYS = int(os.environ.get("TRIAL_DAYS", "30"))
# Tags a business can have read while in its free trial (no card charged yet).
TRIAL_TAG_LIMIT = int(os.environ.get("TRIAL_TAG_LIMIT", "300"))

# Free scans on the front page for people not signed in: one photo at a time, nothing stored.
# Each is a paid read (about 2 cents), so they are capped per browser, per network and per day.
DEMO_SCANS_PER_BROWSER = int(os.environ.get("DEMO_SCANS_PER_BROWSER", "30"))
DEMO_SCANS_PER_NETWORK_PER_DAY = int(os.environ.get("DEMO_SCANS_PER_NETWORK_PER_DAY", "60"))
DEMO_SCANS_PER_DAY = int(os.environ.get("DEMO_SCANS_PER_DAY", "150"))
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRICE_RESTAURANT = os.environ.get("STRIPE_PRICE_RESTAURANT", "")   # no longer offered
STRIPE_PRICE_DEALER = os.environ.get("STRIPE_PRICE_DEALER", "")
# Starter, $49 a month (live price; price IDs are not secret, they appear in every checkout).
STRIPE_PRICE_STARTER = os.environ.get("STRIPE_PRICE_STARTER", "price_1UeQJPEZblqI44z0n21ipvJ6")

# --- Email ----------------------------------------------------------------------------------
# Without EMAIL_HOST, mail is printed to the console (local work) instead of sent.
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_TIMEOUT = 20
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST
    else "django.core.mail.backends.console.EmailBackend"
)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Shellfish tags <alerts@localhost>")
# The full address of the site, for links in emails (no trailing slash).
SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8000").rstrip("/")
# Commercial email must carry a postal address (CAN-SPAM). Alerts are not sent without it.
MAIL_POSTAL_ADDRESS = os.environ.get("MAIL_POSTAL_ADDRESS", "")
