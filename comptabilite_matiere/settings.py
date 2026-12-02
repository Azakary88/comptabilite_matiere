from pathlib import Path
import os


BASE_DIR = Path(__file__).resolve().parent.parent


def env_flag(name, default="0"):
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


DEBUG = env_flag("DJANGO_DEBUG", "0")

DEV_SECRET_KEY = "dev-only-change-me-comptabilite-matiere-dreppnf"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = DEV_SECRET_KEY
    else:
        raise RuntimeError(
            "DJANGO_SECRET_KEY doit être définie lorsque DJANGO_DEBUG est désactivé."
        )

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if host.strip()
]
if DEBUG and "testserver" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append("testserver")


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "materiel",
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
]

ROOT_URLCONF = "comptabilite_matiere.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "materiel.context_processors.app_permissions",
            ],
        },
    },
]

WSGI_APPLICATION = "comptabilite_matiere.wsgi.application"


if os.environ.get("DB_ENGINE", "sqlite").lower() == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "comptabilite_matiere"),
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Africa/Ouagadougou"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# WhiteNoise sert les fichiers statiques collectes (CSS/JS/images) sans nginx,
# y compris lorsque DEBUG est desactive. En dev on garde le stockage simple pour
# ne pas dependre d'un manifeste (collectstatic non requis).
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}
WHITENOISE_MAX_AGE = 31536000

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# Durcissement automatique hors mode DEBUG (déploiement derrière HTTPS).
# Les cookies "Secure" ne sont envoyés par le navigateur que sur une connexion
# chiffrée : un déploiement HTTP simple (ex. run-local.ps1 sur le LAN) doit
# désactiver DJANGO_SESSION_COOKIE_SECURE / DJANGO_CSRF_COOKIE_SECURE, sinon
# la connexion échoue avec une erreur CSRF (le cookie n'est jamais transmis).
if not DEBUG:
    SECURE_SSL_REDIRECT = env_flag("DJANGO_SECURE_SSL_REDIRECT", "1")
    SESSION_COOKIE_SECURE = env_flag("DJANGO_SESSION_COOKIE_SECURE", "1")
    CSRF_COOKIE_SECURE = env_flag("DJANGO_CSRF_COOKIE_SECURE", "1")
    SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "3600"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Cookies : en mode DEBUG, on peut forcer Secure/SameSite quand l'application
# est servi derriere un proxy HTTPS (apercu Arena). SameSite=None est requis
# pour que les cookies soient envoyes depuis une iframe externe ; sans cela
# le POST echoue avec « CSRF cookie not set ».
if env_flag("DJANGO_CSRF_COOKIE_SECURE", "0"):
    CSRF_COOKIE_SECURE = True
if env_flag("DJANGO_SESSION_COOKIE_SECURE", "0"):
    SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SAMESITE = os.environ.get("DJANGO_CSRF_COOKIE_SAMESITE", "Lax")
SESSION_COOKIE_SAMESITE = os.environ.get("DJANGO_SESSION_COOKIE_SAMESITE", "Lax")

# Taille maximale des fichiers justificatifs téléversés (5 Mo par défaut).
MAX_UPLOAD_SIZE = int(os.environ.get("DJANGO_MAX_UPLOAD_SIZE", str(5 * 1024 * 1024)))
ALLOWED_UPLOAD_EXTENSIONS = [
    ext.strip().lower()
    for ext in os.environ.get(
        "DJANGO_ALLOWED_UPLOAD_EXTENSIONS",
        "pdf,jpg,jpeg,png,webp,doc,docx,xls,xlsx,odt,ods",
    ).split(",")
    if ext.strip()
]

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
