"""Import des donnees reelles collectees dans un classeur Excel (.xlsx).

Le classeur est analyse sans rien ecrire : un « plan d'import » (lignes
valides, erreurs, estimation des creations) est construit puis stocke en
session. L'utilisateur verifie l'apercu et confirme ; l'application applique
alors le plan dans une transaction unique.

Feuilles reconnues (le nom aide a la detection, les colonnes font foi) :
- Structures  : Nom, Type, Province, Commune, Responsable, Parent
- Materiels   : Nature, Designation, Categorie, Quantite, Magasin,
                Code matricule, Etat, Structure, ...
- Mouvements  : Date, Type, Designation, Quantite, Provenance, Destination
"""

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .forms import (
    get_or_create_category,
    get_or_create_structure,
    parse_structure_type,
)
from .models import (
    Asset,
    AuditLog,
    Category,
    Material,
    StockItem,
    StockMovement,
    Structure,
)
from .services import audit

SESSION_KEY = "excel_import_plan"
MAX_DATA_ROWS = 5000
MAX_STORED_ERRORS = 1000
HEADER_SCAN_ROWS = 10

# Mentions qui signifient « cette ligne est un en-tete, pas des donnees ».
HEADER_DESIGNATIONS = {
    "designation",
    "designations",
    "libelle",
    "article",
    "item",
    "intitule",
    "descriptif",
}
HEADER_CODES = {
    "code matricule",
    "codes matieres",
    "code matiere",
    "matricule",
}

# Sous-tableau « code + designation + modele + qte + etat » utilise par les
# feuilles hors usage quand les colonnes sont decalees sans en-tete.
CODE_ZONE_HEADER = (
    "CODE MATRICULE",
    "DESIGNATION",
    "TYPE/MODELE",
    "QTE",
    "ETAT",
)

CODE_LIKE_RE = re.compile(r"^\d{1,3}\.\d{1,3}\s*/")


def looks_like_inventory_code(value):
    text = clean_text(value)
    if not text:
        return False
    if CODE_LIKE_RE.match(text):
        return True
    return text[:1].isdigit() and "/" in text

KIND_STRUCTURES = "structures"
KIND_MATERIELS = "materiels"
KIND_MOUVEMENTS = "mouvements"

KIND_ORDER = {KIND_STRUCTURES: 0, KIND_MATERIELS: 1, KIND_MOUVEMENTS: 2}
KIND_LABELS = {
    KIND_STRUCTURES: "Structures",
    KIND_MATERIELS: "Matériels / biens",
    KIND_MOUVEMENTS: "Mouvements",
}

DEFAULT_RESPONSABLE = "Import Excel"
DEFAULT_CATEGORY = "Non classé"

FIELD_LABELS = {
    KIND_STRUCTURES: {
        "nom": "Nom",
        "type": "Type",
        "province": "Province",
        "commune": "Commune",
        "responsable": "Responsable",
        "parent": "Parent",
    },
    KIND_MATERIELS: {
        "nature": "Nature",
        "designation": "Désignation",
        "categorie": "Catégorie",
        "unite": "Unité de mesure",
        "seuil": "Seuil minimal",
        "quantite": "Quantité",
        "reste": "Reste",
        "stock": "Stock",
        "magasin": "Magasin",
        "code_matricule": "Code matricule",
        "type_modele": "Type / modèle",
        "numero_serie": "Numéro de série",
        "immatriculation": "Immatriculation",
        "date_acquisition": "Date d'acquisition",
        "valeur_acquisition": "Valeur d'acquisition",
        "etat": "État",
        "statut": "Statut",
        "structure": "Structure",
        "detenteur": "Détenteur",
        "observation": "Observation",
        "responsable": "Responsable",
    },
    KIND_MOUVEMENTS: {
        "date": "Date",
        "type": "Type",
        "designation": "Désignation",
        "code_matricule": "Code matricule",
        "quantite": "Quantité",
        "provenance": "Provenance",
        "destination": "Destination",
        "responsable": "Responsable",
        "observation": "Observation",
    },
}

# Champs -> synonymes d'en-tetes (apres normalisation : minuscules, sans
# accents, ponctuation remplacee par des espaces).
SCHEMAS = {
    KIND_STRUCTURES: {
        "nom": ("nom", "structure", "nom structure", "intitule", "libelle"),
        "type": ("type", "type structure", "categorie structure"),
        "province": ("province",),
        "commune": ("commune", "arrondissement"),
        "responsable": ("responsable", "charge", "agent", "titulaire"),
        "parent": ("parent", "structure parente", "superieur"),
    },
    KIND_MATERIELS: {
        "nature": ("nature", "type material", "fongibilite"),
        "designation": (
            "designation",
            "designations",
            "designation materiel",
            "article",
            "libelle",
            "produit",
            "nom",
            "nom materiel",
            "intitule",
            "descriptif",
            "item",
        ),
        "categorie": ("categorie", "famille", "category", "classe"),
        "unite": ("unite", "unite mesure", "unite de mesure", "un", "uom"),
        "seuil": ("seuil", "seuil minimal", "seuil mini", "seuil minimum", "stock minimum"),
        "quantite": (
            "quantite",
            "quantite disponible",
            "qte",
            "quantity",
            "solde",
            "quantite stock",
            "stock disponible",
        ),
        "reste": ("reste", "quantite restante"),
        "stock": ("stock", "stock initial"),
        "magasin": ("magasin", "emplacement", "local", "entrepot", "lieu stockage"),
        "code_matricule": (
            "code matricule",
            "codes matieres",
            "code matiere",
            "matricule",
            "code",
            "numero inventaire",
            "n inventaire",
            "num inventaire",
            "code inventaire",
            "numero materiel",
        ),
        "type_modele": (
            "type modele",
            "type et modele",
            "modele",
            "marque",
            "marque type",
            "type",
        ),
        "numero_serie": ("numero serie", "n serie", "serie", "sn", "serial number"),
        "immatriculation": (
            "immatriculation",
            "immatriculation n serie",
            "immat",
            "plaque",
            "numero immatriculation",
        ),
        "date_acquisition": (
            "date acquisition",
            "date achat",
            "date d achat",
            "date",
            "date entree",
            "date d entree",
            "annee d acquisition",
            "date de premiere mise en circulation",
        ),
        "valeur_acquisition": (
            "valeur acquisition",
            "valeur achat",
            "valeur",
            "prix",
            "cout",
            "montant",
            "prix achat",
            "cout acquisition",
        ),
        "etat": ("etat", "etat general", "condition"),
        "statut": ("statut", "situation"),
        "structure": (
            "structure",
            "structure actuelle",
            "affectation",
            "service",
            "beneficiaire",
            "structure beneficiare",
            "lieu",
            "bureau",
            "bureau service",
            "localisation",
            "detenteur",
        ),
        "detenteur": (
            "detenteur",
            "agent detenteur",
            "occupant",
            "occupants",
            "affecte a",
            "gerant",
            "utilisateur",
            "utilisateurs",
            "nom de l utilisateur",
        ),
        "observation": (
            "observation",
            "observations",
            "remarque",
            "remarques",
            "note",
            "notes",
            "commentaire",
            "commentaires",
            "precisions",
            "description superficie type de construction nombre de pieces",
            "references du titre foncier de l acte d affectation",
        ),
        "responsable": ("responsable", "agent", "saisi par", "verificateur"),
    },
    KIND_MOUVEMENTS: {
        "date": ("date", "date mouvement", "date operation"),
        "type": ("type", "type mouvement", "nature", "nature mouvement", "operation"),
        "designation": (
            "designation",
            "materiel",
            "article",
            "bien",
            "libelle",
            "produit",
            "designation materiel",
        ),
        "code_matricule": ("code matricule", "matricule", "code"),
        "quantite": ("quantite", "qte", "quantity"),
        "provenance": ("provenance", "depart", "source", "origine"),
        "destination": (
            "destination",
            "arrivee",
            "structure destination",
            "beneficiaire",
            "structure beneficiare",
        ),
        "responsable": ("responsable", "agent", "signataire"),
        "observation": ("observation", "observations", "motif", "remarque", "commentaire"),
    },
}

TEXT_FIELDS = {
    KIND_STRUCTURES: {"nom", "province", "commune", "responsable", "parent"},
    KIND_MATERIELS: {
        "designation",
        "categorie",
        "unite",
        "magasin",
        "code_matricule",
        "type_modele",
        "numero_serie",
        "immatriculation",
        "structure",
        "detenteur",
        "observation",
        "responsable",
    },
    KIND_MOUVEMENTS: {
        "designation",
        "code_matricule",
        "provenance",
        "destination",
        "responsable",
        "observation",
    },
}
DECIMAL_FIELDS = {
    KIND_STRUCTURES: set(),
    KIND_MATERIELS: {"quantite", "reste", "stock", "seuil", "valeur_acquisition"},
    KIND_MOUVEMENTS: {"quantite"},
}
DATE_FIELDS = {
    KIND_STRUCTURES: set(),
    KIND_MATERIELS: {"date_acquisition"},
    KIND_MOUVEMENTS: {"date"},
}
CHOICE_FIELDS = {
    KIND_STRUCTURES: {"type"},
    KIND_MATERIELS: {"nature", "etat", "statut"},
    KIND_MOUVEMENTS: {"type"},
}


class ExcelImportError(Exception):
    """Erreur bloquante sur le fichier lui-même (illisible, trop gros...)."""


# ---------------------------------------------------------------------------
# Normalisation et conversions
# ---------------------------------------------------------------------------


def normalize(value):
    """Normalise un en-tete ou une mention libre : minuscules, sans accents."""
    text = str(value if value is not None else "").strip().lower()
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^0-9a-z]+", " ", text)
    return " ".join(text.split())


def clean_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def parse_decimal(value):
    """Convertit une cellule nombre (fr ou en) en Decimal, sinon leve ValueError."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("nombre invalide")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace("\u00a0", " ").replace("'", " ")
    text = re.sub(r"\s+", "", text)
    if not text:
        return None
    negative = text.startswith("-")
    text = text.lstrip("+-")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    elif "." in text and re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        # Separateur de milliers a la francaise : 1.234 -> 1234
        text = text.replace(".", "")
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        raise ValueError(f"nombre invalide ({value})")
    number = Decimal(text)
    return -number if negative else number


def parse_date_value(value):
    """Convertit une cellule date (datetime, serial Excel, texte) en date."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value == int(value) and 1900 <= value <= 2100:
            # Annee seule (2018) : on prend le 1er janvier de l'annee.
            return date(int(value), 1, 1)
        if 0 <= value < 20000:
            # Cellule quasi vide ou valeur absurde (0, 1...) : non renseigne.
            return None
        try:
            result = date(1899, 12, 30) + timedelta(days=int(value))
        except (OverflowError, ValueError) as exc:
            raise ValueError(f"date invalide ({value})") from exc
        if result.year < 1900 or result.year > 2100:
            raise ValueError(f"date invalide ({value})")
        return result
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}", text) and 1900 <= int(text) <= 2100:
        return date(int(text), 1, 1)
    for fmt in (
        "%d/%m/%Y",
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%Y/%m/%d",
        "%d/%m/%y",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        raise ValueError(f"date invalide ({text})") from None


def parse_nature(value):
    normalized = normalize(value)
    if not normalized:
        return None
    if normalized in {"f", "fong"} or "fongible" in normalized:
        if "non" in normalized or normalized in {"nf", "non fongible"}:
            return Category.Nature.NON_FONGIBLE
        return Category.Nature.FONGIBLE
    if normalized in {"nf", "non fongible", "nonfongible"} or (
        "non" in normalized and "fong" in normalized
    ):
        return Category.Nature.NON_FONGIBLE
    if "durable" in normalized or "non consommable" in normalized:
        return Category.Nature.NON_FONGIBLE
    if "consomm" in normalized or "fong" in normalized:
        return Category.Nature.FONGIBLE
    raise ValueError("nature non reconnue (Fongible ou Non fongible)")


def parse_etat(value):
    normalized = normalize(value)
    if not normalized:
        return None
    mapping = {
        "bon": Asset.Etat.BON,
        "bon etat": Asset.Etat.BON,
        "passable": Asset.Etat.PASSABLE,
        "mauvais": Asset.Etat.MAUVAIS,
        "mauvais etat": Asset.Etat.MAUVAIS,
        "hors usage": Asset.Etat.HORS_USAGE,
        "hors_usage": Asset.Etat.HORS_USAGE,
    }
    if normalized in mapping:
        return mapping[normalized]
    if "hors" in normalized and "usage" in normalized:
        return Asset.Etat.HORS_USAGE
    if "declass" in normalized:
        return Asset.Etat.HORS_USAGE
    if "mauv" in normalized:
        return Asset.Etat.MAUVAIS
    if "pass" in normalized:
        return Asset.Etat.PASSABLE
    if normalized.startswith("bon"):
        return Asset.Etat.BON
    raise ValueError(
        "état non reconnu (Bon état, Passable, Mauvais état, Hors usage)"
    )


def parse_statut(value):
    normalized = normalize(value)
    if not normalized:
        return None
    mapping = {
        "en stock": Asset.Statut.EN_STOCK,
        "stock": Asset.Statut.EN_STOCK,
        "affecte": Asset.Statut.AFFECTE,
        "affecte a une structure": Asset.Statut.AFFECTE,
        "en transit": Asset.Statut.EN_TRANSIT,
        "recu": Asset.Statut.RECU,
        "recu par la structure beneficiare": Asset.Statut.RECU,
        "hors usage": Asset.Statut.HORS_USAGE,
        "propose reforme": Asset.Statut.PROPOSE_REFORME,
        "propose a la reforme": Asset.Statut.PROPOSE_REFORME,
        "reforme": Asset.Statut.REFORME,
    }
    if normalized in mapping:
        return mapping[normalized]
    if "propose" in normalized and "reforme" in normalized:
        return Asset.Statut.PROPOSE_REFORME
    if "reforme" in normalized:
        return Asset.Statut.REFORME
    if "hors" in normalized and "usage" in normalized:
        return Asset.Statut.HORS_USAGE
    if "transit" in normalized:
        return Asset.Statut.EN_TRANSIT
    if "affect" in normalized:
        return Asset.Statut.AFFECTE
    if "recu" in normalized or "reception" in normalized:
        return Asset.Statut.RECU
    if "stock" in normalized:
        return Asset.Statut.EN_STOCK
    raise ValueError(
        "statut non reconnu (En stock, Affecté, Reçu, Hors usage, Réformé...)"
    )


def parse_movement_type(value):
    normalized = normalize(value)
    if not normalized:
        return None
    if "transit" in normalized or "confirmation" in normalized:
        raise ValueError("type de mouvement retiré de l'application (transit)")
    if "reception" in normalized or "reçu" in normalized or "recu" in normalized:
        return StockMovement.Type.RECEPTION
    if "entree" in normalized or "entree magasin" in normalized:
        return StockMovement.Type.ENTREE_MAGASIN
    if "sortie" in normalized:
        return StockMovement.Type.SORTIE_MAGASIN
    if "affect" in normalized:
        return StockMovement.Type.AFFECTATION
    if "transfert" in normalized:
        return StockMovement.Type.TRANSFERT
    if "retour" in normalized:
        return StockMovement.Type.RETOUR
    if "hors usage" in normalized or "mise hors" in normalized:
        return StockMovement.Type.HORS_USAGE
    if "reforme" in normalized:
        return StockMovement.Type.REFORME
    raise ValueError(
        "type de mouvement non reconnu (Entrée magasin, Sortie magasin, "
        "Affectation, Transfert, Retour, Réforme...)"
    )


# ---------------------------------------------------------------------------
# Detection des feuilles et des colonnes
# ---------------------------------------------------------------------------


def build_alias_map(kind):
    """Champ normalise -> champ. La premiere definition l'emporte."""
    aliases = {}
    for field, names in SCHEMAS[kind].items():
        for name in (field,) + tuple(names):
            key = normalize(name)
            if key and key not in aliases:
                aliases[key] = field
    return aliases


def kind_from_sheet_name(name):
    normalized = normalize(name)
    if not normalized:
        return None
    if "structure" in normalized or "organisation" in normalized:
        return KIND_STRUCTURES
    if "mouvement" in normalized or normalized.startswith("mvt") or " mvt" in normalized:
        return KIND_MOUVEMENTS
    for keyword in ("materiel", "inventaire", "stock", "bien", "article", "fongible", "patrimoine"):
        if keyword in normalized:
            return KIND_MATERIELS
    return None


def map_headers(cells, aliases):
    mapping = {}
    ignored = []
    for index, cell in enumerate(cells):
        header = clean_text(cell)
        if not header:
            continue
        field = aliases.get(normalize(header))
        if field:
            if field not in mapping.values():
                mapping[index] = field
        else:
            ignored.append(header)
    return mapping, ignored


def detect_header(buffer, sheet_name):
    """Choisit (type de feuille, ligne d'en-tete, colonnes) pour une feuille."""
    hint = kind_from_sheet_name(sheet_name)
    all_kinds = [KIND_STRUCTURES, KIND_MATERIELS, KIND_MOUVEMENTS]
    candidates = ([hint] if hint else []) + [
        kind for kind in all_kinds if kind != hint
    ]
    best = None
    for kind in candidates:
        aliases = build_alias_map(kind)
        for offset, (row_number, cells) in enumerate(buffer):
            mapping, ignored = map_headers(cells, aliases)
            score = len(mapping)
            if score < 2:
                continue
            if best is None or score > best[0]:
                best = (score, kind, row_number, offset, mapping, ignored)
        if best is not None and best[1] == hint:
            # Le nom de la feuille est explicite : inutile de forcer.
            break
    if best is None:
        return None
    _, kind, row_number, offset, mapping, ignored = best
    return {
        "kind": kind,
        "header_row": row_number,
        "data_offset": offset + 1,
        "mapping": mapping,
        "ignored": ignored,
    }


# ---------------------------------------------------------------------------
# Lecture des lignes
# ---------------------------------------------------------------------------


def _coerce(kind, field, raw_value):
    if field in TEXT_FIELDS[kind]:
        return clean_text(raw_value)
    if field in DECIMAL_FIELDS[kind]:
        number = parse_decimal(raw_value)
        return str(number) if number is not None else None
    if field in DATE_FIELDS[kind]:
        parsed = parse_date_value(raw_value)
        return parsed.isoformat() if parsed else None
    return clean_text(raw_value)


def parse_structure_row(raw):
    nom = clean_text(raw.get("nom"))
    if not nom:
        raise ValueError("nom de structure manquant")
    if not re.search(r"[A-Za-zÀ-ÿ]", nom):
        # Valeur sans lettre (numero, cellule parasite) : ce n'est pas un nom.
        return None
    stype = None
    if clean_text(raw.get("type")):
        stype = parse_structure_type(raw.get("type"))
    return {
        "nom": nom,
        "type": stype,
        "province": clean_text(raw.get("province")),
        "commune": clean_text(raw.get("commune")),
        "responsable": clean_text(raw.get("responsable")),
        "parent": clean_text(raw.get("parent")),
    }


def generate_hors_usage_code(designation, sheet_name, row_number):
    """Code matricule deterministic pour les biens hors usage sans code."""
    def slug(text):
        return re.sub(r"[^A-Za-z0-9]+", "-", str(text)).strip("-").upper()

    slug_designation = slug(designation)[:40] or "BIEN"
    slug_sheet = slug(sheet_name)[:24] or "SANS-FEUILLE"
    return f"HU-{slug_designation}-{slug_sheet}-{row_number}"[:120]


def parse_materiel_row(raw, seen_codes, sheet_name=None, hors_usage=False, row_number=0):
    designation = clean_text(raw.get("designation"))
    code = clean_text(raw.get("code_matricule"))
    quantite_raw = raw.get("quantite")
    if not designation:
        if code and "/" not in code:
            # Ligne de section (« 241. MATERIEL DE BUREAU... ») : on saute.
            return None
        if quantite_raw is None and not code:
            # Sous-en-tete ou ligne vide utile : rien a importer.
            return None
        raise ValueError("désignation manquante")
    if hors_usage and all(
        clean_text(value) == ""
        for field, value in raw.items()
        if field != "designation"
    ):
        # Titre de section (« Materiel déclassé ») : pas un bien.
        return None

    # Quantite : QUANTITE d'abord, puis Reste, puis Stock (colonnes suivantes).
    quantite = None
    had_candidate = False
    parsed = False
    for candidate in (quantite_raw, raw.get("reste"), raw.get("stock")):
        if candidate is None or clean_text(candidate) == "":
            continue
        had_candidate = True
        try:
            quantite = parse_decimal(candidate)
        except ValueError:
            continue
        parsed = True
        break
    if had_candidate and not parsed:
        raise ValueError(f"quantité invalide ({clean_text(quantite_raw)})")
    if quantite is not None and quantite < 0:
        raise ValueError("la quantité ne peut pas être négative")
    seuil = _coerce(KIND_MATERIELS, "seuil", raw.get("seuil"))
    valeur = _coerce(KIND_MATERIELS, "valeur_acquisition", raw.get("valeur_acquisition"))
    date_acquisition = _coerce(
        KIND_MATERIELS, "date_acquisition", raw.get("date_acquisition")
    )
    etat = parse_etat(raw.get("etat")) if clean_text(raw.get("etat")) else None
    statut = parse_statut(raw.get("statut")) if clean_text(raw.get("statut")) else None

    nature_raw = clean_text(raw.get("nature"))
    type_modele = clean_text(raw.get("type_modele"))
    nature = None
    if nature_raw:
        nature = parse_nature(nature_raw)
    elif type_modele and not code and quantite is None:
        # Colonne « Type » renseignee avec Fongible / Non fongible.
        try:
            nature = parse_nature(type_modele)
        except ValueError:
            nature = None
        if nature is not None:
            type_modele = ""
    if hors_usage:
        # Feuille « materiel hors usage » : biens non fongibles retires.
        nature = Category.Nature.NON_FONGIBLE
        if statut is None:
            statut = Asset.Statut.HORS_USAGE
        if etat is None:
            etat = Asset.Etat.HORS_USAGE
    if nature is None:
        nature = (
            Category.Nature.NON_FONGIBLE if code else Category.Nature.FONGIBLE
        )
    if nature == Category.Nature.NON_FONGIBLE and not code:
        if hors_usage:
            code = generate_hors_usage_code(
                designation, sheet_name or "", row_number
            )
        else:
            raise ValueError("code matricule manquant pour un bien non fongible")
    if code:
        code_key = normalize(code)
        if code_key in seen_codes:
            raise ValueError(
                "code matricule déjà présent dans la feuille "
                f"« {seen_codes[code_key]} »"
            )
        seen_codes[code_key] = sheet_name or ""

    categorie = clean_text(raw.get("categorie")) or clean_text(sheet_name)
    if not categorie:
        categorie = DEFAULT_CATEGORY

    return {
        "nature": nature,
        "designation": designation,
        "categorie": categorie,
        "unite": clean_text(raw.get("unite")),
        "seuil": seuil,
        "quantite": str(quantite) if quantite is not None else None,
        "magasin": clean_text(raw.get("magasin")),
        "code_matricule": code,
        "type_modele": type_modele,
        "numero_serie": clean_text(raw.get("numero_serie")),
        "immatriculation": clean_text(raw.get("immatriculation")),
        "date_acquisition": date_acquisition,
        "valeur_acquisition": valeur,
        "etat": etat,
        "statut": statut,
        "structure": clean_text(raw.get("structure")),
        "detenteur": clean_text(raw.get("detenteur")),
        "observation": clean_text(raw.get("observation")),
        "responsable": clean_text(raw.get("responsable")),
    }


def parse_mouvement_row(raw):
    designation = clean_text(raw.get("designation"))
    if not designation:
        raise ValueError("désignation manquante")
    mtype_raw = clean_text(raw.get("type"))
    if not mtype_raw:
        raise ValueError("type de mouvement manquant")
    mtype = parse_movement_type(mtype_raw)
    quantite_raw = raw.get("quantite")
    if quantite_raw is None or clean_text(quantite_raw) == "":
        quantite = Decimal("1")
    else:
        quantite = parse_decimal(quantite_raw)
        if quantite is None:
            quantite = Decimal("1")
    if quantite <= 0:
        raise ValueError("la quantité doit être supérieure à zéro")
    movement_date = _coerce(KIND_MOUVEMENTS, "date", raw.get("date"))
    return {
        "date": movement_date,
        "type": mtype,
        "designation": designation,
        "code_matricule": clean_text(raw.get("code_matricule")),
        "quantite": str(quantite),
        "provenance": clean_text(raw.get("provenance")),
        "destination": clean_text(raw.get("destination")),
        "responsable": clean_text(raw.get("responsable")) or DEFAULT_RESPONSABLE,
        "observation": clean_text(raw.get("observation")),
    }


def parse_row(kind, mapping, cells, seen_codes, sheet_name=None, row_number=0):
    raw = {}
    for column, field in mapping.items():
        raw[field] = cells[column] if column < len(cells) else None
    if kind == KIND_STRUCTURES:
        return parse_structure_row(raw)
    if kind == KIND_MATERIELS:
        hors_usage = "hors us" in normalize(sheet_name)
        return parse_materiel_row(
            raw,
            seen_codes,
            sheet_name=sheet_name,
            hors_usage=hors_usage,
            row_number=row_number,
        )
    return parse_mouvement_row(raw)


# ---------------------------------------------------------------------------
# Construction du plan
# ---------------------------------------------------------------------------


def _error_message(exc):
    if isinstance(exc, ValidationError):
        if hasattr(exc, "messages") and exc.messages:
            return str(exc.messages[0])
        return str(exc)
    return str(exc)


def build_plan(uploaded_file):
    """Analyse le classeur et retourne un plan JSON-seralisable."""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - dependance de l'environnement
        raise ExcelImportError(
            "Le module openpyxl est absent. Installez les dependances "
            "(pip install -r requirements.txt)."
        ) from exc

    try:
        workbook = openpyxl.load_workbook(uploaded_file, read_only=True, data_only=True)
    except ExcelImportError:
        raise
    except Exception as exc:
        raise ExcelImportError(
            "Fichier illisible : ouvrez-le dans Excel et enregistrez-le au format .xlsx."
        ) from exc

    plan = {
        "version": 1,
        "filename": clean_text(getattr(uploaded_file, "name", None))
        or "classeur.xlsx",
        "sheets": [],
        "warnings": [],
        "errors": [],
        "rows": [],
        "estimation": {},
    }
    seen_codes = {}
    total_rows = 0

    # Les feuilles « hors usage » sont lues en premier : un bien qui figure
    # aussi « en service » doit rester marque hors usage (doublon ecarte).
    worksheets = sorted(
        workbook.worksheets,
        key=lambda ws: 0 if "hors us" in normalize(ws.title) else 1,
    )

    try:
        for worksheet in worksheets:
            rows = []
            for row_number, cells in enumerate(
                worksheet.iter_rows(values_only=True), start=1
            ):
                rows.append((row_number, cells))
                if len(rows) > MAX_DATA_ROWS + HEADER_SCAN_ROWS:
                    raise ExcelImportError(
                        f"La feuille « {worksheet.title} » dépasse "
                        f"{MAX_DATA_ROWS} lignes. Découpez le fichier."
                    )
            if not rows:
                continue
            detection = detect_header(rows[:HEADER_SCAN_ROWS], worksheet.title)
            if detection is None:
                plan["warnings"].append(
                    f"Feuille « {worksheet.title} » ignorée : aucune colonne reconnue."
                )
                continue

            kind = detection["kind"]
            mapping = dict(detection["mapping"])
            initial_mapping = dict(mapping)
            ignored_columns = list(detection["ignored"])
            labels = FIELD_LABELS[kind]
            aliases = build_alias_map(kind)
            hors_sheet = "hors us" in normalize(worksheet.title)
            sheet_info = {
                "name": worksheet.title,
                "kind": kind,
                "kind_label": KIND_LABELS[kind],
                "header_row": detection["header_row"],
                "columns": [],
                "ignored_columns": [],
                "valid": 0,
                "errors": 0,
            }

            def refresh_columns():
                sheet_info["columns"] = [
                    labels.get(field, field)
                    for _, field in sorted(mapping.items())
                ]
                sheet_info["ignored_columns"] = list(ignored_columns)

            refresh_columns()
            local_errors = 0
            for row_number, cells in rows[detection["data_offset"] :]:
                # En-tetes repetes en milieu de feuille (sous-tableaux).
                if kind == KIND_MATERIELS:
                    raw = {}
                    for column, field in mapping.items():
                        raw[field] = cells[column] if column < len(cells) else None
                    designation_norm = normalize(raw.get("designation"))
                    code_norm = normalize(raw.get("code_matricule"))
                    if (
                        designation_norm in HEADER_DESIGNATIONS
                        or designation_norm in HEADER_CODES
                        or (not designation_norm and code_norm in HEADER_CODES)
                    ):
                        sub = detect_header([(row_number, cells)], worksheet.title)
                        if sub and sub["kind"] == kind:
                            mapping = dict(sub["mapping"])
                            ignored_columns = list(sub["ignored"])
                            refresh_columns()
                        continue
                    if not designation_norm and not code_norm:
                        # Sous-en-tete partiel : adopter les nouvelles colonnes
                        # reconnues (« Reste », « Stock », ...).
                        added = False
                        for column, cell in enumerate(cells):
                            if column in mapping:
                                continue
                            field = aliases.get(normalize(clean_text(cell)))
                            if field and field not in mapping.values():
                                mapping[column] = field
                                added = True
                        if added:
                            refresh_columns()
                            continue
                    if hors_sheet and mapping.get(0) in {
                        "designation",
                        "code_matricule",
                    }:
                        # Zones sans en-tete dans les feuilles hors usage :
                        # les colonnes sont decalees (designation <-> code).
                        col0 = cells[0] if len(cells) else None
                        if clean_text(col0):
                            code_like = looks_like_inventory_code(col0)
                            if code_like and mapping.get(0) != "code_matricule":
                                sub = detect_header(
                                    [(row_number, CODE_ZONE_HEADER)],
                                    worksheet.title,
                                )
                                if sub and sub["kind"] == kind:
                                    mapping = dict(sub["mapping"])
                                    ignored_columns = list(sub["ignored"])
                                    refresh_columns()
                            elif (
                                not code_like
                                and mapping.get(0) == "code_matricule"
                            ):
                                mapping = dict(initial_mapping)
                                refresh_columns()
                # Ligne vide sur les colonnes reconnues : rien a importer.
                if all(
                    cells[column] is None or clean_text(cells[column]) == ""
                    for column in mapping
                    if column < len(cells)
                ):
                    continue
                total_rows += 1
                if total_rows > MAX_DATA_ROWS:
                    raise ExcelImportError(
                        f"Le fichier dépasse {MAX_DATA_ROWS} lignes de données."
                    )
                try:
                    data = parse_row(
                        kind,
                        mapping,
                        cells,
                        seen_codes,
                        sheet_name=worksheet.title,
                        row_number=row_number,
                    )
                except (ValueError, ValidationError, InvalidOperation) as exc:
                    local_errors += 1
                    if len(plan["errors"]) < MAX_STORED_ERRORS:
                        plan["errors"].append(
                            {
                                "sheet": worksheet.title,
                                "row": row_number,
                                "message": _error_message(exc),
                            }
                        )
                    continue
                if data is None:
                    # Ligne de section ou sous-en-tete : saut silencieux.
                    continue
                plan["rows"].append(
                    {
                        "sheet": worksheet.title,
                        "row": row_number,
                        "kind": kind,
                        "data": data,
                    }
                )
                sheet_info["valid"] += 1
            sheet_info["errors"] = local_errors
            plan["sheets"].append(sheet_info)
    finally:
        workbook.close()

    if not plan["sheets"]:
        raise ExcelImportError(
            "Aucune feuille reconnue. Téléchargez le modèle Excel pour voir "
            "les noms de feuilles et de colonnes attendus."
        )

    finalize_plan(plan)
    return plan


def finalize_plan(plan):
    """Ordonne les lignes, verifie les references et estime les creations."""
    plan["rows"].sort(
        key=lambda row: (KIND_ORDER[row["kind"]], row["sheet"], row["row"])
    )
    _check_movement_references(plan)
    _simulate_stock(plan)
    _estimate(plan)


def _known_fongible_designations(extra_rows=()):
    names = set()
    for name in Material.all_objects.filter(
        categorie__nature=Category.Nature.FONGIBLE
    ).values_list("nom", flat=True):
        normalized = normalize(name)
        if normalized:
            names.add(normalized)
    asset_material_ids = set(
        Asset.all_objects.values_list("materiel_id", flat=True)
    )
    if asset_material_ids:
        for name in Material.all_objects.filter(
            pk__in=asset_material_ids
        ).values_list("nom", flat=True):
            normalized = normalize(name)
            if normalized:
                names.add(normalized)
    for data in extra_rows:
        normalized = normalize(data.get("designation"))
        if normalized:
            names.add(normalized)
    return names


def _known_codes(extra_rows=()):
    codes = set()
    for asset in Asset.all_objects.values_list(
        "code_matricule", "numero_serie", "immatriculation"
    ):
        for value in asset:
            normalized = normalize(value)
            if normalized:
                codes.add(normalized)
    for data in extra_rows:
        code = normalize(data.get("code_matricule"))
        if code:
            codes.add(code)
    return codes


def _drop_row(plan, row, message):
    if len(plan["errors"]) < MAX_STORED_ERRORS:
        plan["errors"].append(
            {"sheet": row["sheet"], "row": row["row"], "message": message}
        )
    for sheet in plan["sheets"]:
        if sheet["name"] == row["sheet"]:
            sheet["valid"] -= 1
            sheet["errors"] += 1


def _check_movement_references(plan):
    materiel_data = [
        row["data"] for row in plan["rows"] if row["kind"] == KIND_MATERIELS
    ]
    known_designations = _known_fongible_designations(materiel_data) | {
        normalize(data.get("designation")) for data in materiel_data
    }
    known_codes = _known_codes(materiel_data)

    kept = []
    for row in plan["rows"]:
        if row["kind"] != KIND_MOUVEMENTS:
            kept.append(row)
            continue
        data = row["data"]
        designation = normalize(data.get("designation"))
        code = normalize(data.get("code_matricule"))
        found = (
            designation in known_designations
            or (code and code in known_codes)
        )
        if found:
            kept.append(row)
        else:
            _drop_row(
                plan,
                row,
                "matériel ou bien introuvable : "
                f"« {data.get('designation')} » (créez-le dans le fichier "
                "ou via Enregistrement)",
            )
    plan["rows"] = kept


def _simulate_stock(plan):
    """Simule les quantites pour detecter les sorties impossibles."""
    available = {}
    fongible_names = set()
    for item in StockItem.all_objects.filter(
        is_active=True,
        materiel__categorie__nature=Category.Nature.FONGIBLE,
    ).select_related("materiel"):
        key = normalize(item.materiel.nom)
        fongible_names.add(key)
        available[key] = item.quantite_disponible
    for name in Material.objects.filter(
        categorie__nature=Category.Nature.FONGIBLE
    ).values_list("nom", flat=True):
        fongible_names.add(normalize(name))
    for row in plan["rows"]:
        if row["kind"] == KIND_MATERIELS and (
            row["data"].get("nature") == Category.Nature.FONGIBLE
        ):
            key = normalize(row["data"].get("designation"))
            fongible_names.add(key)

    kept = []
    for row in plan["rows"]:
        kind = row["kind"]
        data = row["data"]
        if kind == KIND_STRUCTURES:
            kept.append(row)
            continue
        if kind == KIND_MATERIELS:
            kept.append(row)
            if data.get("nature") != Category.Nature.FONGIBLE:
                continue
            designation = normalize(data.get("designation"))
            current = available.get(designation, Decimal("0"))
            if current > 0:
                # Stock deja renseigne (base ou ligne precedente) : l'import
                # n'ajoutera pas la quantite de cette ligne.
                continue
            if data.get("quantite"):
                available[designation] = current + Decimal(data["quantite"])
            else:
                available.setdefault(designation, current)
            continue

        designation = normalize(data.get("designation"))
        if designation not in fongible_names:
            kept.append(row)
            continue
        available.setdefault(designation, Decimal("0"))
        quantity = Decimal(data.get("quantite") or "1")
        mtype = data.get("type")
        if mtype in StockMovement.IN_TYPES:
            available[designation] += quantity
            kept.append(row)
        elif mtype in StockMovement.OUT_TYPES:
            remaining = available[designation] - quantity
            if remaining < 0:
                _drop_row(
                    plan,
                    row,
                    f"stock insuffisant pour « {data.get('designation')} » "
                    f"(disponible : {available[designation]:g})",
                )
                continue
            available[designation] = remaining
            kept.append(row)
        else:
            kept.append(row)
    plan["rows"] = kept


def _estimate(plan):
    estimation = {
        "structures": 0,
        "categories": 0,
        "materials": 0,
        "assets": 0,
        "stock_entries": 0,
        "stock_skipped": 0,
        "movements": 0,
        "existing": 0,
    }
    seen_structures = set()
    seen_categories = set()
    seen_materials = set()
    seen_assets = set()

    def count_structure(name):
        """Structure citee dans une colonne (magasin, service, destination...)."""
        clean_name = clean_text(name)
        if not clean_name or not re.search(r"[A-Za-zÀ-ÿ]", clean_name):
            return
        key = normalize(clean_name)
        if key in seen_structures:
            return
        seen_structures.add(key)
        if Structure.all_objects.filter(nom__iexact=clean_name).exists():
            estimation["existing"] += 1
        else:
            estimation["structures"] += 1

    for row in plan["rows"]:
        data = row["data"]
        if row["kind"] == KIND_STRUCTURES:
            count_structure(data.get("nom"))
        elif row["kind"] == KIND_MATERIELS:
            count_structure(data.get("magasin"))
            count_structure(data.get("structure"))
            nature = data.get("nature")
            category_key = (normalize(data.get("categorie")), nature)
            if category_key not in seen_categories:
                seen_categories.add(category_key)
                if not Category.all_objects.filter(
                    nom__iexact=data["categorie"], nature=nature
                ).exists():
                    estimation["categories"] += 1
            material_key = (normalize(data.get("designation")), nature)
            material_exists = material_key in seen_materials
            if not material_exists:
                seen_materials.add(material_key)
                exists = Material.all_objects.filter(
                    nom__iexact=data["designation"], categorie__nature=nature
                ).exists()
                if exists:
                    estimation["existing"] += 1
                else:
                    estimation["materials"] += 1
            if nature == Category.Nature.NON_FONGIBLE:
                code_key = normalize(data.get("code_matricule"))
                if code_key in seen_assets:
                    continue
                seen_assets.add(code_key)
                if Asset.all_objects.filter(
                    code_matricule__iexact=data["code_matricule"]
                ).exists():
                    estimation["existing"] += 1
                else:
                    estimation["assets"] += 1
                continue
            if data.get("quantite") is None:
                continue
            if material_exists:
                estimation["stock_skipped"] += 1
                continue
            stock_exists = StockItem.all_objects.filter(
                materiel__nom__iexact=data["designation"],
                is_active=True,
                quantite_disponible__gt=0,
            ).exists()
            if stock_exists:
                estimation["stock_skipped"] += 1
            else:
                estimation["stock_entries"] += 1
        else:
            count_structure(data.get("provenance"))
            count_structure(data.get("destination"))
            estimation["movements"] += 1

    plan["estimation"] = estimation


# ---------------------------------------------------------------------------
# Application du plan
# ---------------------------------------------------------------------------


def apply_plan(plan, user):
    """Applique le plan dans une transaction. Retourne les compteurs reels."""
    filename = plan.get("filename") or "classeur.xlsx"
    counts = {
        "structures": 0,
        "categories": 0,
        "materials": 0,
        "assets": 0,
        "stock_entries": 0,
        "stock_skipped": 0,
        "movements": 0,
        "movements_skipped": 0,
        "existing": 0,
    }
    with transaction.atomic():
        for row in plan["rows"]:
            data = row["data"]
            kind = row["kind"]
            try:
                if kind == KIND_STRUCTURES:
                    _apply_structure(data, user, counts)
                elif kind == KIND_MATERIELS:
                    _apply_materiel(data, user, counts, filename)
                else:
                    _apply_movement(data, user, counts, filename, row)
            except (ValidationError, ValueError) as exc:
                raise ValidationError(
                    f"Ligne {row['row']} de la feuille « {row['sheet']} » : "
                    f"{_error_message(exc)}"
                ) from exc
        AuditLog.objects.create(
            user=user if getattr(user, "is_authenticated", False) else None,
            action=AuditLog.Action.CREATE,
            model_label="Import Excel",
            object_id="",
            object_repr=filename,
            details={key: value for key, value in counts.items()},
        )
    return counts


def _apply_structure(data, user, counts):
    if not re.search(r"[A-Za-zÀ-ÿ]", data["nom"]):
        return None
    structure, created = get_or_create_structure(data["nom"], data.get("type"))
    if created:
        counts["structures"] += 1
        audit(user, AuditLog.Action.CREATE, structure)
    else:
        counts["existing"] += 1
    changed = []
    for field_name in ("province", "commune", "responsable"):
        value = data.get(field_name)
        if value and not getattr(structure, field_name):
            setattr(structure, field_name, value)
            changed.append(field_name)
    if data.get("parent") and not structure.parent_id:
        parent, _ = get_or_create_structure(data["parent"])
        if parent.pk != structure.pk:
            structure.parent = parent
            changed.append("parent")
    if changed:
        changed.append("updated_at")
        structure.save(update_fields=changed)
    return structure


def _fill_material_fields(materiel, data):
    changed = []
    if data.get("unite") and not materiel.unite_mesure:
        materiel.unite_mesure = data["unite"]
        changed.append("unite_mesure")
    if data.get("seuil") is not None and not materiel.seuil_minimal:
        materiel.seuil_minimal = Decimal(data["seuil"])
        changed.append("seuil_minimal")
    if data.get("observation") and not materiel.description:
        materiel.description = data["observation"]
        changed.append("description")
    if changed:
        changed.append("updated_at")
        materiel.save(update_fields=changed)


def _apply_materiel(data, user, counts, filename):
    nature = data["nature"]
    categorie, category_created = get_or_create_category(
        data["categorie"], nature
    )
    if category_created:
        counts["categories"] += 1
        audit(user, AuditLog.Action.CREATE, categorie)

    defaults = {
        "unite_mesure": data.get("unite") or "Unité",
        "seuil_minimal": Decimal(data["seuil"]) if data.get("seuil") else Decimal("0"),
        "description": data.get("observation") or "",
    }
    materiel, material_created = Material.objects.get_or_create(
        nom=data["designation"],
        categorie=categorie,
        defaults=defaults,
    )
    if material_created:
        counts["materials"] += 1
        audit(user, AuditLog.Action.CREATE, materiel)
    else:
        counts["existing"] += 1
        _fill_material_fields(materiel, data)

    if nature == Category.Nature.NON_FONGIBLE:
        _apply_asset(data, materiel, user, counts)
    elif data.get("quantite") is not None and Decimal(data["quantite"]) > 0:
        _apply_stock_entry(data, materiel, user, counts, filename)
    else:
        # Pas de quantite (ou quantite nulle) : fiche de stock a vide.
        _ensure_stock_fiche(materiel, data, counts, user)


def _apply_asset(data, materiel, user, counts):
    code = data["code_matricule"]
    if Asset.all_objects.filter(code_matricule__iexact=code).exists():
        counts["existing"] += 1
        return
    structure = None
    if data.get("structure"):
        structure, structure_created = get_or_create_structure(data["structure"])
        if structure_created:
            counts["structures"] += 1
            audit(user, AuditLog.Action.CREATE, structure)
    asset = Asset(
        materiel=materiel,
        code_matricule=code,
        type_modele=data.get("type_modele") or "",
        numero_serie=data.get("numero_serie") or "",
        immatriculation=data.get("immatriculation") or "",
        date_acquisition=(
            date.fromisoformat(data["date_acquisition"])
            if data.get("date_acquisition")
            else None
        ),
        valeur_acquisition=(
            Decimal(data["valeur_acquisition"])
            if data.get("valeur_acquisition")
            else None
        ),
        etat=data.get("etat") or Asset.Etat.BON,
        statut=data.get("statut") or Asset.Statut.EN_STOCK,
        structure_actuelle=structure,
        detenteur=data.get("detenteur") or "",
        observation=data.get("observation") or "",
    )
    asset.full_clean()
    asset.save()
    counts["assets"] += 1
    audit(user, AuditLog.Action.CREATE, asset)


def _resolve_magasin(data, user, counts):
    if not data.get("magasin"):
        return None
    magasin, created = get_or_create_structure(
        data["magasin"], Structure.Type.MAGASIN
    )
    if created:
        counts["structures"] += 1
        audit(user, AuditLog.Action.CREATE, magasin)
    return magasin


def _ensure_stock_fiche(materiel, data, counts, user):
    magasin = _resolve_magasin(data, user, counts)
    stock = StockItem.all_objects.filter(materiel=materiel).first()
    if stock is None:
        stock = StockItem.objects.create(
            materiel=materiel,
            quantite_disponible=Decimal("0"),
            emplacement=magasin,
        )
        audit(user, AuditLog.Action.CREATE, stock)
        return stock
    changed = []
    if not stock.is_active:
        stock.is_active = True
        stock.quantite_disponible = Decimal("0")
        changed.extend(["is_active", "quantite_disponible"])
    if magasin and not stock.emplacement_id:
        stock.emplacement = magasin
        changed.append("emplacement")
    if changed:
        changed.append("updated_at")
        stock.save(update_fields=changed)
    return stock


def _apply_stock_entry(data, materiel, user, counts, filename):
    magasin = _resolve_magasin(data, user, counts)
    stock = StockItem.all_objects.filter(materiel=materiel).first()
    if (
        stock is not None
        and stock.is_active
        and stock.quantite_disponible > 0
    ):
        # Re-import : on ne recompte pas une quantite deja en stock.
        counts["stock_skipped"] += 1
        if magasin and not stock.emplacement_id:
            stock.emplacement = magasin
            stock.save(update_fields=["emplacement", "updated_at"])
        return

    movement = StockMovement(
        date=timezone.localdate(),
        type=StockMovement.Type.ENTREE_MAGASIN,
        materiel=materiel,
        quantite=Decimal(data["quantite"]),
        destination=magasin,
        responsable=data.get("responsable") or DEFAULT_RESPONSABLE,
        observation=f"Stock initial importé depuis {filename}.",
        created_by=user,
    )
    movement.full_clean()
    movement.save()
    audit(user, AuditLog.Action.CREATE, movement)
    movement.apply()
    audit(user, AuditLog.Action.APPLY, movement)
    counts["stock_entries"] += 1

    stock = StockItem.all_objects.filter(materiel=materiel).first()
    if stock is not None and magasin and not stock.emplacement_id:
        stock.emplacement = magasin
        stock.save(update_fields=["emplacement", "updated_at"])


def _resolve_movement_targets(data):
    designation = data["designation"]
    code = data.get("code_matricule") or ""
    materiel = None
    asset = None

    if code:
        asset = Asset.all_objects.select_related("materiel").filter(
            Q(code_matricule__iexact=code)
            | Q(numero_serie__iexact=code)
            | Q(immatriculation__iexact=code)
        ).first()
    if asset is None:
        fongible = (
            Material.objects.select_related("categorie")
            .filter(nom__iexact=designation)
            .filter(categorie__nature=Category.Nature.FONGIBLE)
            .first()
        )
        if fongible:
            materiel = fongible
    if asset is None and materiel is None:
        asset = Asset.all_objects.select_related("materiel").filter(
            Q(code_matricule__iexact=designation)
            | Q(numero_serie__iexact=designation)
            | Q(immatriculation__iexact=designation)
            | Q(materiel__nom__iexact=designation)
        ).first()
    if asset is None and materiel is None:
        any_material = Material.objects.filter(
            nom__iexact=designation
        ).first()
        if any_material:
            # Material non fongible : on repasse par le bien.
            matches = list(
                Asset.all_objects.filter(materiel=any_material)[:2]
            )
            if len(matches) == 1:
                asset = matches[0]
    if asset is None and materiel is None:
        raise ValueError(
            f"matériel ou bien introuvable : « {designation} »"
        )
    return materiel, asset


def _resolve_structure_or_create(name, user, counts):
    if not name or not re.search(r"[A-Za-zÀ-ÿ]", name):
        # Cellule sans lettre : valeur parasite, pas une structure.
        return None
    structure, created = get_or_create_structure(name)
    if created:
        counts["structures"] += 1
        audit(user, AuditLog.Action.CREATE, structure)
    return structure


def _apply_movement(data, user, counts, filename, row):
    materiel, asset = _resolve_movement_targets(data)
    movement_date = (
        date.fromisoformat(data["date"]) if data.get("date") else timezone.localdate()
    )
    movement = StockMovement(
        date=movement_date,
        type=data["type"],
        materiel=materiel,
        bien=asset,
        quantite=Decimal(data.get("quantite") or "1"),
        provenance=_resolve_structure_or_create(
            data.get("provenance"), user, counts
        ),
        destination=_resolve_structure_or_create(
            data.get("destination"), user, counts
        ),
        responsable=data.get("responsable") or DEFAULT_RESPONSABLE,
        observation=data.get("observation")
        or f"Importé depuis {filename} (ligne {row['row']}).",
        created_by=user,
    )
    duplicate_filter = {
        "date": movement_date,
        "type": data["type"],
        "materiel": materiel or (asset.materiel if asset else None),
        "bien": asset,
        "quantite": movement.quantite,
        "provenance": movement.provenance,
        "destination": movement.destination,
        "responsable": movement.responsable,
        "observation": movement.observation,
        "is_applied": True,
    }
    if StockMovement.all_objects.filter(**duplicate_filter).exists():
        # Re-import du meme fichier : le mouvement identique existe deja.
        counts["movements_skipped"] += 1
        return
    movement.full_clean()
    movement.save()
    audit(user, AuditLog.Action.CREATE, movement)
    movement.apply()
    audit(user, AuditLog.Action.APPLY, movement)
    counts["movements"] += 1


# ---------------------------------------------------------------------------
# Modele Excel telechargeable
# ---------------------------------------------------------------------------

TEMPLATE_SHEETS = (
    (
        "Structures",
        [
            "Nom",
            "Type",
            "Province",
            "Commune",
            "Responsable",
            "Parent",
        ],
        [
            [
                "Magasin régional de Yaadga",
                "Magasin régional",
                "Centre",
                "Yaadga",
                "M. Sawadogo",
                "",
            ],
            [
                "Service comptabilité DREPPNF",
                "Service interne",
                "Centre",
                "Yaadga",
                "Mme Kaboré",
                "",
            ],
        ],
    ),
    (
        "Materiels",
        [
            "Nature",
            "Désignation",
            "Catégorie",
            "Unité de mesure",
            "Seuil minimal",
            "Quantité",
            "Magasin",
            "Code matricule",
            "Type / modèle",
            "Numéro de série",
            "Immatriculation",
                "Date d'acquisition",
                "Valeur d'acquisition",
                "État",
                "Statut",
                "Structure",
                "Utilisateur",
                "Observation",
                "Responsable",
            ],
            [
                [
                    "Fongible",
                    "Rame de papier A4",
                    "Fournitures de bureau",
                    "Rame",
                    10,
                    25,
                    "Magasin régional de Yaadga",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "Stock initial constaté",
                    "M. Sawadogo",
                ],
                [
                    "Non fongible",
                    "Ordinateur portable",
                    "Matériel informatique",
                    "",
                    "",
                    "",
                    "Magasin régional de Yaadga",
                    "NF-INF-001",
                    "Dell Latitude 5420",
                    "SN-12345",
                    "",
                    "15/03/2024",
                    450000,
                    "Bon état",
                    "En stock",
                    "Magasin régional de Yaadga",
                    "M. Ouédraogo",
                    "",
                    "M. Sawadogo",
                ],
            ],
    ),
    (
        "Mouvements",
        [
            "Date",
            "Type",
            "Désignation",
            "Code matricule",
            "Quantité",
            "Provenance",
            "Destination",
            "Responsable",
            "Observation",
        ],
        [
            [
                "01/12/2026",
                "Sortie magasin",
                "Rame de papier A4",
                "",
                2,
                "Magasin régional de Yaadga",
                "Service comptabilité DREPPNF",
                "M. Sawadogo",
                "Distribution bureau",
            ],
            [
                "01/12/2026",
                "Affectation",
                "Ordinateur portable",
                "NF-INF-001",
                1,
                "Magasin régional de Yaadga",
                "Service comptabilité DREPPNF",
                "M. Sawadogo",
                "Poste de travail",
            ],
        ],
    ),
)

README_LINES = [
    "Modèle d'import Excel — Comptabilité matière DREPPNF",
    "",
    "1. Complétez ce classeur avec vos vraies données (ou réorganisez votre",
    "   fichier existant avec les mêmes noms de feuilles et de colonnes).",
    "2. Enregistrez au format .xlsx.",
    "3. Dans l'application, ouvrez « Import Excel », téléversez le fichier,",
    "   vérifiez l'aperçu (lignes valides et erreurs), puis confirmez.",
    "",
    "Feuilles reconnues :",
    "- Structures : Nom, Type (Magasin régional, Service interne, DPEPPNF,",
    "  CEB, École), Province, Commune, Responsable, Parent.",
    "- Materiels : Nature (Fongible / Non fongible), Désignation, Catégorie,",
    "  Quantité + Magasin pour le stock, Code matricule obligatoire pour les",
    "  biens non fongibles, ainsi que modèle, série, immatriculation, dates,",
    "  valeur, état, statut, structure et détenteur.",
    "- Mouvements : Date, Type (Entrée magasin, Sortie magasin, Affectation,",
    "  Transfert, Retour, Réception, Hors usage, Réforme), Désignation,",
    "  Quantité, Provenance, Destination, Responsable.",
    "",
    "Règles : les colonnes supplémentaires sont ignorées, les lignes en",
    "erreur sont signalées dans l'aperçu et n'empêchent pas l'import des",
    "autres lignes. Un nouvel import ne recompte pas les stocks déjà",
    "renseignés ni les codes matricules déjà présents.",
]


def build_template_workbook():
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = openpyxl.Workbook()
    readme = workbook.active
    readme.title = "Lisez-moi"
    bold = Font(bold=True)
    for index, line in enumerate(README_LINES, start=1):
        cell = readme.cell(row=index, column=1, value=line)
        if index == 1:
            cell.font = bold
    readme.column_dimensions["A"].width = 90

    for sheet_name, headers, example_rows in TEMPLATE_SHEETS:
        worksheet = workbook.create_sheet(sheet_name)
        worksheet.append(headers)
        for cell in worksheet[1]:
            cell.font = bold
        for example in example_rows:
            worksheet.append(example)
        for column_index, header in enumerate(headers, start=1):
            width = max(len(str(header)) + 2, 14)
            worksheet.column_dimensions[
                get_column_letter(column_index)
            ].width = min(width, 28)
    return workbook


def template_file_bytes():
    buffer = BytesIO()
    workbook = build_template_workbook()
    workbook.save(buffer)
    return buffer.getvalue()
