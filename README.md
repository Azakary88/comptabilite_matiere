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

Pour charger vos **vraies donnees** (inventaire Excel) au lieu des donnees
demo, sautez `charger_donnees_demo` : la base reste vierge et vous utilisez
la rubrique **Import Excel** (voir plus bas).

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

## Import des vraies donnees Excel

Rubrique **Import Excel** du menu (roles gestionnaire regional et superutilisateur),
ou `/import-excel/`.

1. Telechargez le **modele Excel** depuis la page d'import (ou reorganisez votre
   classeur existant avec les memes noms de feuilles).
2. Remplissez vos donnees reelles puis enregistrez en `.xlsx` (les fichiers
   `.csv` qui sont en realite des classeurs Excel sont aussi acceptes).
3. Televersez le fichier : l'application affiche un **apercu** (lignes valides,
   erreurs ligne par ligne, estimation des creations) sans rien ecrire.
4. **Confirmez** : structures, categories, materiels, biens, stocks et
   mouvements sont crees dans une transaction unique, avec journal d'audit.

Feuilles reconnues (le nom aide la detection, les colonnes font foi) :

- `Structures` : Nom, Type, Province, Commune, Responsable, Parent.
- `Materiels` : Nature (Fongible / Non fongible), Désignation, Catégorie,
  Quantité + Magasin (stock), Code matricule (obligatoire pour les biens non
  fongibles), modèle, serie, immatriculation, date et valeur d'acquisition,
  etat, statut, structure, detenteur, observation.
- `Mouvements` : Date, Type (Entree magasin, Sortie magasin, Affectation,
  Transfert, Retour, Reception, Hors usage, Reforme), Designation, Quantite,
  Provenance, Destination, Responsable.

Les intitules de colonnes sont souples (accents, majuscules, synonymes) ; les
colonnes inconnues sont ignorees. Les lignes en erreur sont signalees et
n'empechent pas l'import des lignes valides. Un **re-import du meme fichier**
est sans effet double : stocks deja renseignes, codes matricules presents et
mouvements identiques sont ignores. Les anciens fichiers `.xls` doivent d'abord
etre enregistres au format `.xlsx`.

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

## Deploiement local (reseau du bureau)

Pour faire tourner l'application en conditions reelles sur un poste Windows,
accessible aux autres machines du reseau local, avec `DJANGO_DEBUG=0` :

```powershell
.\.venv\Scripts\Activate.ps1
.\run-local.ps1
```

`run-local.ps1` :

- genere une cle secrete la premiere fois et la conserve dans `.secret_key`
  (non versionne) ;
- detecte l'IP LAN, configure `DJANGO_ALLOWED_HOSTS` / `DJANGO_CSRF_TRUSTED_ORIGINS` ;
- applique les migrations et `collectstatic` ;
- sert l'application avec **Waitress** (serveur WSGI) sur le port 8080, les
  fichiers statiques etant servis par **WhiteNoise** (aucun nginx requis).

Ouvrez le port 8080 dans le Pare-feu Windows pour l'acces depuis les autres
postes. Au premier lancement, creez un compte : `python manage.py createsuperuser`.

Pour un usage multi-utilisateurs durable : passez sur PostgreSQL
(`DB_ENGINE=postgres`), lancez Waitress comme service Windows (NSSM) et planifiez
`sauvegarder_base`.

## Sauvegarde locale

```powershell
python manage.py sauvegarder_base
```

La commande cree un dossier `backups/` avec une copie SQLite quand l'application fonctionne en local et un export JSON des donnees. En production PostgreSQL, conservez aussi une sauvegarde planifiee au niveau serveur.

## Production

Configurez les variables de `.env.example`, utilisez `DB_ENGINE=postgres` pour PostgreSQL, desactivez `DJANGO_DEBUG`, changez `DJANGO_SECRET_KEY`, puis configurez les sauvegardes regulieres de la base de donnees au niveau serveur.
