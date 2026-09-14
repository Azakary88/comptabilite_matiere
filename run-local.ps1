# run-local.ps1 - Deploiement local "comme en production" (DEBUG=0) sous Windows.
#
# Usage :
#   .\.venv\Scripts\Activate.ps1
#   .\run-local.ps1
#
# Sert l'application avec Waitress + WhiteNoise sur le reseau local.
# La cle secrete est generee une fois et conservee dans .secret_key (non versionne).

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

# --- Interpreteur Python (venv de preference) ---------------------------------
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

# --- Cle secrete persistante -------------------------------------------------
$secretFile = Join-Path $PSScriptRoot ".secret_key"
if (-not (Test-Path $secretFile)) {
    Write-Host "Generation d'une nouvelle cle secrete -> .secret_key"
    & $python -c "from django.core.management.utils import get_random_secret_key as k; print(k())" `
        | Out-File -FilePath $secretFile -Encoding ascii -NoNewline
}
$env:DJANGO_SECRET_KEY = (Get-Content -Raw $secretFile).Trim()

# --- Parametres (adapter a votre reseau) ------------------------------------
$Port = "8080"
$LanIp = (Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp,Manual -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "169.254.*" } |
    Select-Object -First 1 -ExpandProperty IPAddress)
if (-not $LanIp) { $LanIp = "127.0.0.1" }

$env:DJANGO_DEBUG = "0"
$env:DJANGO_ALLOWED_HOSTS = "127.0.0.1,localhost,$LanIp"
$env:DJANGO_CSRF_TRUSTED_ORIGINS = "http://$LanIp`:$Port,http://localhost:$Port"
# Pas de HTTPS en LAN : un cookie "Secure" ne serait jamais envoye par le
# navigateur sur les autres postes (localhost/127.0.0.1 font exception, d'ou
# une connexion qui semble marcher en local puis echoue en reseau).
$env:DJANGO_SECURE_SSL_REDIRECT = "0"
$env:DJANGO_SESSION_COOKIE_SECURE = "0"
$env:DJANGO_CSRF_COOKIE_SECURE = "0"

# --- Base de donnees / statiques -------------------------------------------
& $python manage.py migrate --noinput
& $python manage.py collectstatic --noinput

# Premier lancement : creer un compte admin si aucun n'existe.
$hasAdmin = & $python manage.py shell -c "from django.contrib.auth.models import User; print(User.objects.filter(is_superuser=True).exists())"
if ($hasAdmin.Trim() -eq "False") {
    Write-Host "`nAucun super-utilisateur. Lancez : python manage.py createsuperuser`n" -ForegroundColor Yellow
}

# --- Serveur ---------------------------------------------------------------
Write-Host "`nApplication disponible sur http://$LanIp`:$Port  (Ctrl+C pour arreter)`n" -ForegroundColor Green
& $python -m waitress --host=0.0.0.0 --port=$Port comptabilite_matiere.wsgi:application
