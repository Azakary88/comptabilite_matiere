# Application de comptabilite matiere DREPPNF

Application Django pour suivre les receptions, stocks, affectations, transferts, biens hors usage et rapports PDF de la DREPPNF du Yaadga.

## Demarrage rapide

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:DJANGO_DEBUG = "1"   # mode developpement (par defaut l'application demarre en mode production)
python manage.py migrate
python manage.py charger_donnees_demo
python manage.py runserver 127.0.0.1:8000
```

Depuis la version durcie, `DJANGO_DEBUG` vaut `0` par defaut. En developpement il faut
donc exporter `DJANGO_DEBUG=1`. En production, `DJANGO_SECRET_KEY` devient obligatoire
(l'application refuse de demarrer sans) et les cookies/HSTS securises sont actives
automatiquement.

Comptes demo crees par la commande:

- `admin` / `Admin@2026!`
- `gestionnaire` / `Gestionnaire@2026!`
- `directeur` / `Directeur@2026!`
- `province` / `Province@2026!`
- `auditeur` / `Auditeur@2026!`

Les donnees demo sont fictives et ne reprennent pas l'inventaire Excel fourni.

`charger_donnees_demo` ne cree le super-utilisateur `admin` qu'en mode `DJANGO_DEBUG=1`.
Hors mode debug la commande est refusee (utilisez `--force` en connaissance de cause).

## Notes fonctionnelles

- Les **receptions** (`/receptions/`) sont un registre documentaire : elles ne modifient
  pas directement le stock. Les entrees physiques se font via l'**Enregistrement** ou un
  **mouvement** d'entree. Le tableau de bord privilegie les receptions formelles pour la
  quantite recue et retombe sur les mouvements d'entree lorsqu'aucune reception n'existe,
  afin d'eviter le double comptage.
- Les fichiers justificatifs sont limites en taille (`DJANGO_MAX_UPLOAD_SIZE`, 5 Mo par
  defaut) et en extension (`DJANGO_ALLOWED_UPLOAD_EXTENSIONS`).

## Sauvegarde locale

```powershell
python manage.py sauvegarder_base
```

La commande cree un dossier `backups/` avec une copie SQLite quand l'application fonctionne en local et un export JSON des donnees. En production PostgreSQL, conservez aussi une sauvegarde planifiee au niveau serveur.

## Production

Configurez les variables de `.env.example`, utilisez `DB_ENGINE=postgres` pour PostgreSQL, desactivez `DJANGO_DEBUG`, changez `DJANGO_SECRET_KEY`, puis configurez les sauvegardes regulieres de la base de donnees au niveau serveur.
