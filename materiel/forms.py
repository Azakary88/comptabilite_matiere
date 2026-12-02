from decimal import Decimal
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils.html import format_html, format_html_join
from django.utils.text import slugify
from django.utils import timezone

from .models import (
    Asset,
    AuditLog,
    Category,
    Material,
    Reception,
    StockItem,
    StockMovement,
    Structure,
    UserProfile,
)
from .services import audit


OTHER_CHOICE = "__other__"


def without_choice(choices, *excluded_values):
    excluded = {str(value) for value in excluded_values}
    return [(value, label) for value, label in choices if str(value) not in excluded]


def person_suggestions():
    """Noms de responsables/detenteurs/fournisseurs deja saisis en base."""
    values = set()
    for queryset in (
        StockMovement.objects.exclude(responsable=""),
        Structure.objects.exclude(responsable=""),
        Reception.objects.exclude(responsable=""),
    ):
        values.update(queryset.values_list("responsable", flat=True))
    return sorted(value.strip() for value in values if value and value.strip())


class DatalistTextInput(forms.TextInput):
    """Champ texte qui propose les valeurs existantes via un <datalist>.

    Le widget est instancie a chaque creation de formulaire : les options sont
    lues en base au moment du rendu, jamais partagees entre requetes.
    """

    def __init__(self, list_id, options=(), attrs=None):
        merged = {
            "class": "form-control",
            "list": list_id,
            "autocomplete": "off",
            "autocapitalize": "none",
            "spellcheck": "false",
        }
        if attrs:
            merged.update(attrs)
        super().__init__(attrs=merged)
        self.list_id = list_id
        self.options = [str(option) for option in options if option]

    def render(self, name, value, attrs=None, renderer=None):
        input_html = super().render(name, value, attrs, renderer)
        options_html = format_html_join(
            "", '<option value="{}">', ((option,) for option in self.options)
        )
        return format_html(
            '{}<datalist id="{}">{}</datalist>',
            input_html,
            self.list_id,
            options_html,
        )


class OtherModelChoiceField(forms.ModelChoiceField):
    other_label = "Autre à préciser"

    def _get_choices(self):
        choices = list(super()._get_choices())
        if not any(str(value) == OTHER_CHOICE for value, _ in choices):
            choices.append((OTHER_CHOICE, self.other_label))
        return choices

    choices = property(_get_choices, forms.ChoiceField.choices.fset)

    def to_python(self, value):
        if value == OTHER_CHOICE:
            return OTHER_CHOICE
        return super().to_python(value)

    def validate(self, value):
        if value == OTHER_CHOICE:
            return
        return super().validate(value)


def generate_category_code(nature, name):
    prefix = "F" if nature == Category.Nature.FONGIBLE else "NF"
    slug = slugify(name).upper().replace("-", "")
    base = f"{prefix}-{slug[:24] or 'CATEGORIE'}"
    candidate = base[:30]
    index = 2
    while Category.all_objects.filter(code=candidate).exists():
        suffix = f"-{index}"
        candidate = f"{base[:30 - len(suffix)]}{suffix}"
        index += 1
    return candidate


def get_or_create_category(name, nature):
    clean_name = " ".join(name.split())
    category = Category.all_objects.filter(nom__iexact=clean_name, nature=nature).first()
    if category:
        if not category.is_active:
            category.is_active = True
            category.save(update_fields=["is_active", "updated_at"])
        return category, False
    return Category.objects.create(
        code=generate_category_code(nature, clean_name),
        nom=clean_name,
        nature=nature,
    ), True


def infer_structure_type(name, default=Structure.Type.SERVICE):
    lowered = " ".join(name.lower().replace("é", "e").split())
    if "magasin" in lowered:
        return Structure.Type.MAGASIN
    if "dpeppnf" in lowered or "dreppnf" in lowered:
        return Structure.Type.DPEPPNF
    if "ceb" in lowered:
        return Structure.Type.CEB
    if "ecole" in lowered:
        return Structure.Type.ECOLE
    return default


def get_or_create_structure(name, structure_type=None):
    clean_name = " ".join(name.split())
    resolved_type = structure_type or infer_structure_type(clean_name)
    structure = Structure.all_objects.filter(nom__iexact=clean_name).first()
    if structure:
        if not structure.is_active:
            structure.is_active = True
            structure.save(update_fields=["is_active", "updated_at"])
        return structure, False
    return Structure.objects.create(nom=clean_name, type=resolved_type), True


def get_or_restore_stock_item(materiel, emplacement=None):
    stock = StockItem.all_objects.filter(materiel=materiel).first()
    if stock:
        changed_fields = []
        restored = False
        if not stock.is_active:
            stock.is_active = True
            stock.quantite_disponible = Decimal("0")
            restored = True
            changed_fields.extend(["is_active", "quantite_disponible"])
        if emplacement and not stock.emplacement:
            stock.emplacement = emplacement
            changed_fields.append("emplacement")
        if changed_fields:
            changed_fields.append("updated_at")
            stock.save(update_fields=changed_fields)
        return stock, False, restored
    return StockItem.objects.create(
        materiel=materiel,
        quantite_disponible=Decimal("0"),
        emplacement=emplacement,
    ), True, False


def parse_structure_type(value):
    """Convertit une mention libre (Excel, saisie) en code de type de structure."""
    clean_value = " ".join(str(value or "").split())
    if not clean_value:
        raise ValidationError(
            "Type non reconnu. Exemples acceptes : Magasin regional, Service interne, DPEPPNF, CEB, Ecole."
        )
    key = slugify(clean_value).replace("-", "_").upper()
    aliases = {
        "MAGASIN": Structure.Type.MAGASIN,
        "MAGASIN_REGIONAL": Structure.Type.MAGASIN,
        "MAGASIN_REGIONALE": Structure.Type.MAGASIN,
        "SERVICE": Structure.Type.SERVICE,
        "SERVICE_INTERNE": Structure.Type.SERVICE,
        "DPEPPNF": Structure.Type.DPEPPNF,
        "CEB": Structure.Type.CEB,
        "ECOLE": Structure.Type.ECOLE,
        "ECOLES": Structure.Type.ECOLE,
    }
    for code, label in Structure.Type.choices:
        aliases[slugify(code).replace("-", "_").upper()] = code
        aliases[slugify(label).replace("-", "_").upper()] = code
    if key in aliases:
        return aliases[key]
    raise ValidationError(
        "Type non reconnu. Exemples acceptes : Magasin regional, Service interne, DPEPPNF, CEB, Ecole."
    )


class DateInput(forms.DateInput):
    input_type = "date"


class StyledFieldsMixin:
    def apply_field_styles(self):
        for name, field in self.fields.items():
            if isinstance(field, forms.ModelChoiceField) and field.empty_label is not None:
                field.empty_label = ""
                field.widget.choices = field.choices
            elif isinstance(field, forms.ChoiceField):
                field.choices = [
                    (value, "" if value == "" else label)
                    for value, label in field.choices
                ]
                field.widget.choices = field.choices
            css_class = "form-control"
            if isinstance(field.widget, forms.CheckboxInput):
                css_class = "form-check-input"
            elif isinstance(field.widget, forms.RadioSelect):
                css_class = "choice-list"
            elif isinstance(field.widget, forms.Select):
                css_class = "form-select"
            field.widget.attrs.setdefault("class", css_class)
            if isinstance(
                field.widget,
                (forms.TextInput, forms.NumberInput, forms.EmailInput, forms.URLInput, forms.Textarea),
            ):
                field.widget.attrs.setdefault("autocomplete", "off")
                field.widget.attrs.setdefault("autocapitalize", "none")
                field.widget.attrs.setdefault("spellcheck", "false")
            if name in {"nom", "designation_materiel"}:
                field.widget.attrs["autocomplete"] = "off"
                field.widget.attrs["list"] = ""
                field.widget.attrs["data-lpignore"] = "true"
                field.widget.attrs["data-1p-ignore"] = "true"
                field.widget.attrs["data-form-type"] = "other"
                field.widget.attrs["aria-autocomplete"] = "none"


class BaseStyledForm(StyledFieldsMixin, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.apply_field_styles()


class StructureForm(BaseStyledForm):
    type = forms.CharField(label="Type", max_length=80)
    parent = forms.CharField(label="Structure parente", max_length=180, required=False)

    class Meta:
        model = Structure
        fields = ["nom", "type", "parent", "province", "commune", "responsable"]
        labels = {
            "nom": "Nom",
            "type": "Type",
            "parent": "Structure parente",
            "province": "Province",
            "commune": "Commune",
            "responsable": "Responsable",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.initial["type"] = self._type_initial_label(
                self.initial.get("type") or self.instance.type
            )
            self.initial["parent"] = self._parent_initial_label(
                self.initial.get("parent") or self.instance.parent_id
            )
        self._attach_suggestions()

    def _attach_suggestions(self):
        self.fields["type"].widget = DatalistTextInput(
            "dl-struct-type",
            [label for _, label in Structure.Type.choices],
        )
        parents = Structure.objects.all()
        if self.instance and self.instance.pk:
            parents = parents.exclude(pk=self.instance.pk)
        self.fields["parent"].widget = DatalistTextInput(
            "dl-struct-parent",
            parents.order_by("nom").values_list("nom", flat=True),
        )
        self.fields["responsable"].widget = DatalistTextInput(
            "dl-struct-responsable",
            person_suggestions(),
        )

    def _clean_text(self, value):
        if not value:
            return ""
        return " ".join(str(value).split())

    def _type_initial_label(self, value):
        if not value:
            return ""
        choices = dict(Structure.Type.choices)
        return choices.get(value, value)

    def _parent_initial_label(self, value):
        if isinstance(value, Structure):
            return value.nom
        if value and str(value).isdigit():
            parent = Structure.objects.filter(pk=value).first()
            if parent:
                return parent.nom
        return value or ""

    def clean_type(self):
        return parse_structure_type(self._clean_text(self.cleaned_data.get("type")))

    def clean_parent(self):
        value = self._clean_text(self.cleaned_data.get("parent"))
        if not value:
            return None
        if value.isdigit():
            parent = Structure.objects.filter(pk=value).first()
            if parent:
                return parent
        parent, _ = get_or_create_structure(value)
        if self.instance.pk and parent.pk == self.instance.pk:
            raise ValidationError("Une structure ne peut pas etre sa propre parente.")
        return parent


class CategoryForm(BaseStyledForm):
    class Meta:
        model = Category
        fields = ["nom", "nature", "description"]
        labels = {
            "nom": "Nom",
            "nature": "Nature",
            "description": "Description",
        }

    def save(self, commit=True):
        if not self.instance.code:
            self.instance.code = generate_category_code(
                self.cleaned_data["nature"],
                self.cleaned_data["nom"],
            )
        return super().save(commit=commit)


class MaterialForm(BaseStyledForm):
    class Meta:
        model = Material
        fields = [
            "nom",
            "categorie",
            "unite_mesure",
            "seuil_minimal",
            "description",
        ]
        labels = {
            "nom": "Désignation",
            "categorie": "Catégorie",
            "unite_mesure": "Unité de mesure",
            "seuil_minimal": "Seuil minimal",
            "description": "Description",
        }


class StockItemForm(BaseStyledForm):
    class Meta:
        model = StockItem
        fields = ["materiel", "quantite_disponible", "emplacement"]
        labels = {
            "materiel": "Matériel",
            "quantite_disponible": "Quantité disponible",
            "emplacement": "Emplacement",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["materiel"].queryset = Material.objects.filter(
            categorie__nature=Category.Nature.FONGIBLE
        )


class AssetForm(BaseStyledForm):
    class Meta:
        model = Asset
        fields = [
            "materiel",
            "code_matricule",
            "type_modele",
            "numero_serie",
            "immatriculation",
            "date_acquisition",
            "valeur_acquisition",
            "etat",
            "statut",
            "structure_actuelle",
            "detenteur",
            "observation",
        ]
        widgets = {"date_acquisition": DateInput()}
        labels = {
            "materiel": "Matériel",
            "code_matricule": "Code matricule",
            "type_modele": "Type / modèle",
            "numero_serie": "Numéro de série",
            "immatriculation": "Immatriculation",
            "date_acquisition": "Date d'acquisition",
            "valeur_acquisition": "Valeur d'acquisition",
            "etat": "État",
            "statut": "Statut",
            "structure_actuelle": "Structure actuelle",
            "detenteur": "Détenteur",
            "observation": "Observation",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["materiel"].queryset = Material.objects.filter(
            categorie__nature=Category.Nature.NON_FONGIBLE
        )
        self.fields["statut"].choices = without_choice(
            Asset.Statut.choices,
            Asset.Statut.EN_TRANSIT,
        )
        self.fields["detenteur"].widget = DatalistTextInput(
            "dl-asset-detenteur",
            Asset.objects.exclude(detenteur="")
            .order_by("detenteur")
            .values_list("detenteur", flat=True)
            .distinct(),
        )


class ReceptionForm(BaseStyledForm):
    class Meta:
        model = Reception
        fields = [
            "reference",
            "date",
            "fournisseur",
            "materiel",
            "quantite",
            "structure_destination",
            "responsable",
            "statut",
            "observation",
            "justificatif",
        ]
        widgets = {"date": DateInput()}
        labels = {
            "reference": "Référence",
            "date": "Date",
            "fournisseur": "Fournisseur",
            "materiel": "Matériel",
            "quantite": "Quantité",
            "structure_destination": "Structure bénéficiaire",
            "responsable": "Responsable",
            "statut": "Statut",
            "observation": "Observation",
            "justificatif": "Justificatif",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fournisseur"].widget = DatalistTextInput(
            "dl-recept-fournisseur",
            Reception.objects.exclude(fournisseur="")
            .order_by("fournisseur")
            .values_list("fournisseur", flat=True)
            .distinct(),
        )
        self.fields["responsable"].widget = DatalistTextInput(
            "dl-recept-responsable",
            person_suggestions(),
        )


class StockMovementForm(BaseStyledForm):
    materiel = forms.CharField(label="Matériel", max_length=180, required=False)
    bien = forms.CharField(label="Bien", max_length=220, required=False)
    provenance = forms.CharField(label="Provenance", max_length=180, required=False)
    destination = forms.CharField(label="Destination", max_length=180, required=False)

    class Meta:
        model = StockMovement
        fields = [
            "date",
            "type",
            "materiel",
            "bien",
            "quantite",
            "provenance",
            "destination",
            "responsable",
            "observation",
            "document",
        ]
        widgets = {"date": DateInput()}
        labels = {
            "date": "Date",
            "type": "Type",
            "materiel": "Matériel",
            "bien": "Bien",
            "quantite": "Quantité",
            "provenance": "Provenance",
            "destination": "Destination",
            "responsable": "Responsable",
            "observation": "Observation",
            "document": "Document",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["type"].choices = without_choice(
            StockMovement.Type.choices,
            StockMovement.Type.TRANSIT,
            StockMovement.Type.CONFIRMATION,
        )
        if not self.is_bound:
            self._prepare_direct_initials()
        self._attach_suggestions()

    def _attach_suggestions(self):
        self.fields["materiel"].widget = DatalistTextInput(
            "dl-mv-materiel",
            Material.objects.filter(
                categorie__nature=Category.Nature.FONGIBLE
            )
            .order_by("nom")
            .values_list("nom", flat=True),
        )
        self.fields["bien"].widget = DatalistTextInput(
            "dl-mv-bien",
            (
                f"{code} - {nom}"
                for code, nom in Asset.objects.filter(
                    materiel__categorie__nature=Category.Nature.NON_FONGIBLE
                )
                .order_by("code_matricule")
                .values_list("code_matricule", "materiel__nom")
            ),
        )
        structure_names = list(
            Structure.objects.order_by("nom").values_list("nom", flat=True)
        )
        self.fields["provenance"].widget = DatalistTextInput(
            "dl-mv-provenance",
            structure_names,
        )
        self.fields["destination"].widget = DatalistTextInput(
            "dl-mv-destination",
            structure_names,
        )
        self.fields["responsable"].widget = DatalistTextInput(
            "dl-mv-responsable",
            person_suggestions(),
        )

    def _prepare_direct_initials(self):
        if self.instance and self.instance.pk:
            if self.instance.materiel_id:
                self.initial.setdefault("materiel", self.instance.materiel.nom)
            if self.instance.bien_id:
                self.initial.setdefault("bien", self.instance.bien.materiel.nom)
            if self.instance.provenance_id:
                self.initial.setdefault("provenance", self.instance.provenance.nom)
            if self.instance.destination_id:
                self.initial.setdefault("destination", self.instance.destination.nom)

        self.initial["materiel"] = self._material_initial_label(
            self.initial.get("materiel")
        )
        self.initial["bien"] = self._asset_initial_label(self.initial.get("bien"))
        self.initial["provenance"] = self._structure_initial_label(
            self.initial.get("provenance")
        )
        self.initial["destination"] = self._structure_initial_label(
            self.initial.get("destination")
        )

    def _material_initial_label(self, value):
        if isinstance(value, Material):
            return value.nom
        if value and str(value).isdigit():
            material = Material.objects.filter(pk=value).first()
            if material:
                return material.nom
        return value or ""

    def _asset_initial_label(self, value):
        if isinstance(value, Asset):
            return value.materiel.nom
        if value and str(value).isdigit():
            asset = Asset.objects.select_related("materiel").filter(pk=value).first()
            if asset:
                return asset.materiel.nom
        return value or ""

    def _structure_initial_label(self, value):
        if isinstance(value, Structure):
            return value.nom
        if value and str(value).isdigit():
            structure = Structure.objects.filter(pk=value).first()
            if structure:
                return structure.nom
        return value or ""

    def _clean_direct_text(self, value):
        if not value:
            return ""
        return " ".join(str(value).split())

    def _resolve_material(self, value):
        clean_value = self._clean_direct_text(value)
        if not clean_value:
            return None
        queryset = Material.objects.select_related("categorie")
        if clean_value.isdigit():
            material = queryset.filter(pk=clean_value).first()
            if material:
                return material
        material = queryset.filter(nom__iexact=clean_value).first()
        if material:
            if not material.est_fongible:
                raise ValidationError(
                    "Ce matériel est non fongible. Utilisez le champ Bien."
                )
            return material
        raise ValidationError(
            "Ce matériel n'existe pas encore. Enregistrez-le d'abord dans la rubrique Enregistrement."
        )

    def _resolve_asset(self, value):
        clean_value = self._clean_direct_text(value)
        if not clean_value:
            return None
        queryset = Asset.objects.select_related("materiel").filter(
            materiel__categorie__nature=Category.Nature.NON_FONGIBLE
        )
        if clean_value.isdigit():
            asset = queryset.filter(pk=clean_value).first()
            if asset:
                return asset
        if " - " in clean_value:
            code_part = clean_value.split(" - ", 1)[0].strip()
            asset = queryset.filter(code_matricule__iexact=code_part).first()
            if asset:
                return asset
        asset = queryset.filter(
            Q(code_matricule__iexact=clean_value)
            | Q(numero_serie__iexact=clean_value)
            | Q(immatriculation__iexact=clean_value)
        ).first()
        if asset:
            return asset
        asset_matches = list(queryset.filter(materiel__nom__iexact=clean_value)[:2])
        if len(asset_matches) == 1:
            return asset_matches[0]
        if len(asset_matches) > 1:
            raise ValidationError(
                "Plusieurs biens correspondent à cette désignation. Saisissez le code matricule, le numéro de série ou l'immatriculation."
            )
        raise ValidationError(
            "Ce bien n'existe pas encore. Enregistrez-le d'abord dans la rubrique Enregistrement."
        )

    def _resolve_structure(self, value):
        clean_value = self._clean_direct_text(value)
        if not clean_value:
            return None
        if clean_value.isdigit():
            structure = Structure.objects.filter(pk=clean_value).first()
            if structure:
                return structure
        structure = Structure.objects.filter(nom__iexact=clean_value).first()
        if structure:
            return structure
        raise ValidationError(
            "Cette structure n'existe pas encore. Créez-la d'abord dans la rubrique "
            "Structures ou via l'Enregistrement."
        )

    def clean(self):
        cleaned = super().clean()
        errors = {}

        try:
            materiel = self._resolve_material(cleaned.get("materiel"))
        except ValidationError as exc:
            materiel = None
            errors["materiel"] = exc

        try:
            bien = self._resolve_asset(cleaned.get("bien"))
        except ValidationError as exc:
            bien = None
            errors["bien"] = exc

        for field_name in ("provenance", "destination"):
            try:
                cleaned[field_name] = self._resolve_structure(cleaned.get(field_name))
            except ValidationError as exc:
                cleaned[field_name] = None
                errors[field_name] = exc

        # Toujours remplacer la saisie texte par l'objet résolu (ou retirer la
        # clé) pour éviter que construct_instance ne reçoive une chaîne.
        cleaned["materiel"] = materiel
        cleaned["bien"] = bien

        if errors:
            for field_name, error in errors.items():
                self.add_error(field_name, error)
            return cleaned

        if bien and materiel and bien.materiel_id != materiel.id:
            raise ValidationError("Le bien sélectionné ne correspond pas au matériel.")
        if bien and not materiel:
            materiel = bien.materiel
            cleaned["materiel"] = materiel

        return cleaned


class QuickRegistrationForm(StyledFieldsMixin, forms.Form):
    class Action(models.TextChoices):
        STOCKER = "STOCKER", "Stocker au magasin"
        AFFECTER = "AFFECTER", "Affecter à une structure"

    date_enregistrement = forms.DateField(
        label="Date",
        required=False,
        widget=DateInput,
    )
    nature = forms.ChoiceField(
        label="Nature",
        choices=Category.Nature.choices,
        widget=forms.RadioSelect,
    )
    designation_materiel = forms.CharField(
        label="Désignation",
        max_length=180,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "off",
                "autocorrect": "off",
                "spellcheck": "false",
                "data-lpignore": "true",
                "data-1p-ignore": "true",
                "data-form-type": "other",
                "aria-autocomplete": "none",
            }
        ),
    )
    categorie = forms.CharField(label="Catégorie", max_length=160)
    unite_mesure = forms.CharField(label="Unité de mesure", max_length=60, required=False)
    seuil_minimal = forms.DecimalField(
        label="Seuil minimal",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
    )

    quantite_initiale = forms.DecimalField(
        label="Quantité à stocker",
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
    )
    magasin = forms.CharField(
        label="Magasin",
        max_length=180,
        required=False,
    )

    code_matricule = forms.CharField(label="Code matricule", max_length=120, required=False)
    type_modele = forms.CharField(label="Type / modele", max_length=160, required=False)
    numero_serie = forms.CharField(label="Numéro de série", max_length=120, required=False)
    immatriculation = forms.CharField(label="Immatriculation", max_length=120, required=False)
    date_acquisition = forms.DateField(
        label="Date d'acquisition",
        required=False,
        widget=DateInput,
    )
    valeur_acquisition = forms.DecimalField(
        label="Valeur d'acquisition",
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
    )
    etat = forms.ChoiceField(label="État", choices=Asset.Etat.choices, required=False)
    action = forms.ChoiceField(
        label="Orientation du matériel",
        choices=Action.choices,
        widget=forms.RadioSelect,
        required=False,
    )
    structure_destination = forms.CharField(
        label="Structure bénéficiaire",
        max_length=180,
        required=False,
    )
    detenteur = forms.CharField(label="Détenteur", max_length=160, required=False)
    responsable = forms.CharField(label="Responsable", max_length=160)
    observation = forms.CharField(label="Observation", required=False, widget=forms.Textarea)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date_enregistrement"].initial = timezone.localdate
        self.fields["nature"].initial = Category.Nature.FONGIBLE
        self.fields["seuil_minimal"].initial = Decimal("0")
        self.fields["date_acquisition"].initial = timezone.localdate
        self.fields["etat"].initial = Asset.Etat.BON
        self.fields["action"].initial = self.Action.STOCKER
        self.apply_field_styles()
        # Champs libres proposes comme datalist : on suggere les valeurs
        # existantes, la saisie libre cree la reference si elle est inconnue.
        list_hints = {
            "categorie": "dl-categorie-fongible",
            "magasin": "dl-magasin",
            "structure_destination": "dl-structure",
            "detenteur": "dl-detenteur",
            "responsable": "dl-responsable",
        }
        for field_name, list_id in list_hints.items():
            if field_name in self.fields:
                self.fields[field_name].widget.attrs.setdefault("list", list_id)

    def clean(self):
        cleaned = super().clean()
        nature = cleaned.get("nature")
        categorie = cleaned.get("categorie")
        action = cleaned.get("action") or self.Action.STOCKER

        if not categorie:
            self.add_error("categorie", "Indiquez la catégorie du matériel.")

        if nature == Category.Nature.FONGIBLE:
            if not cleaned.get("quantite_initiale"):
                self.add_error("quantite_initiale", "Indiquez la quantité à enregistrer.")
            if not cleaned.get("magasin"):
                self.add_error("magasin", "Indiquez le magasin de stockage.")
            if action == self.Action.AFFECTER and not cleaned.get("structure_destination"):
                self.add_error("structure_destination", "Indiquez la structure bénéficiaire.")
        elif nature == Category.Nature.NON_FONGIBLE:
            if not cleaned.get("code_matricule"):
                self.add_error("code_matricule", "Indiquez le code matricule du bien.")
            if action == self.Action.AFFECTER and not cleaned.get("structure_destination"):
                self.add_error("structure_destination", "Indiquez la structure bénéficiaire.")
            if action == self.Action.STOCKER and not cleaned.get("magasin"):
                self.add_error("magasin", "Indiquez le magasin de stockage.")
        return cleaned

    @transaction.atomic
    def save(self, user):
        data = self.cleaned_data
        categorie, category_created = self._resolve_category()
        if category_created:
            audit(user, AuditLog.Action.CREATE, categorie)
        defaults = {
            "unite_mesure": data.get("unite_mesure") or "Unité",
            "seuil_minimal": data.get("seuil_minimal") or Decimal("0"),
            "description": data.get("observation") or "",
        }
        materiel, material_created = Material.objects.get_or_create(
            nom=data["designation_materiel"].strip(),
            categorie=categorie,
            defaults=defaults,
        )
        changed_fields = []
        if not material_created:
            for field_name, value in defaults.items():
                if value and not getattr(materiel, field_name):
                    setattr(materiel, field_name, value)
                    changed_fields.append(field_name)
            if changed_fields:
                changed_fields.append("updated_at")
                materiel.save(update_fields=changed_fields)
        if material_created:
            audit(user, AuditLog.Action.CREATE, materiel)

        if data["nature"] == Category.Nature.FONGIBLE:
            return self._save_fongible(user, materiel)
        return self._save_non_fongible(user, materiel)

    def _resolve_category(self):
        data = self.cleaned_data
        return get_or_create_category(data["categorie"], data["nature"])

    def _resolve_magasin(self):
        data = self.cleaned_data
        if not data.get("magasin"):
            return None, False
        return get_or_create_structure(data["magasin"], Structure.Type.MAGASIN)

    def _resolve_structure_destination(self):
        data = self.cleaned_data
        if not data.get("structure_destination"):
            return None, False
        return get_or_create_structure(data["structure_destination"])

    def _save_fongible(self, user, materiel):
        data = self.cleaned_data
        action = data.get("action") or self.Action.STOCKER
        movement_date = data.get("date_enregistrement") or timezone.localdate()
        magasin, magasin_created = self._resolve_magasin()
        destination, destination_created = self._resolve_structure_destination()
        if magasin_created:
            audit(user, AuditLog.Action.CREATE, magasin)
        if destination_created:
            audit(user, AuditLog.Action.CREATE, destination)
        stock, stock_created, stock_restored = get_or_restore_stock_item(
            materiel,
            magasin,
        )
        if stock_created:
            audit(user, AuditLog.Action.CREATE, stock)
        elif stock_restored:
            audit(user, AuditLog.Action.UPDATE, stock)

        movement = StockMovement(
            date=movement_date,
            type=StockMovement.Type.ENTREE_MAGASIN,
            materiel=materiel,
            quantite=data["quantite_initiale"],
            destination=magasin,
            responsable=data["responsable"],
            observation=data.get("observation") or "Stock initial enregistré depuis le parcours d'enregistrement.",
            created_by=user,
        )
        movement.full_clean()
        movement.save()
        audit(user, AuditLog.Action.CREATE, movement)
        movement.apply()
        stock.refresh_from_db()
        audit(user, AuditLog.Action.APPLY, movement)
        if action == self.Action.AFFECTER:
            affectation = StockMovement(
                date=movement_date,
                type=StockMovement.Type.AFFECTATION,
                materiel=materiel,
                quantite=data["quantite_initiale"],
                provenance=magasin,
                destination=destination,
                responsable=data["responsable"],
                observation=data.get("observation") or "Affectation fongible enregistrée depuis le parcours d'enregistrement.",
                created_by=user,
            )
            affectation.full_clean()
            affectation.save()
            audit(user, AuditLog.Action.CREATE, affectation)
            affectation.apply()
            audit(user, AuditLog.Action.APPLY, affectation)
            return {
                "object": affectation,
                "redirect": "movement_list",
                "message": "Produit fongible enregistré et affecté.",
            }
        return {
            "object": stock,
            "redirect": "stock_list",
            "message": "Matériel fongible enregistré et stock mis à jour.",
        }

    def _save_non_fongible(self, user, materiel):
        data = self.cleaned_data
        action = data.get("action") or self.Action.STOCKER
        movement_date = data.get("date_enregistrement") or timezone.localdate()
        magasin, magasin_created = self._resolve_magasin()
        destination, destination_created = self._resolve_structure_destination()
        if magasin_created:
            audit(user, AuditLog.Action.CREATE, magasin)
        if destination_created:
            audit(user, AuditLog.Action.CREATE, destination)
        initial_structure = magasin or (
            destination if action == self.Action.AFFECTER else None
        )
        asset = Asset(
            materiel=materiel,
            code_matricule=data["code_matricule"].strip(),
            type_modele=data.get("type_modele") or "",
            numero_serie=data.get("numero_serie") or "",
            immatriculation=data.get("immatriculation") or "",
            date_acquisition=data.get("date_acquisition") or movement_date,
            valeur_acquisition=data.get("valeur_acquisition"),
            etat=data.get("etat") or Asset.Etat.BON,
            statut=Asset.Statut.EN_STOCK,
            structure_actuelle=initial_structure,
            detenteur=data.get("detenteur") or "",
            observation=data.get("observation") or "",
        )
        asset.full_clean()
        asset.save()
        audit(user, AuditLog.Action.CREATE, asset)

        if action == self.Action.AFFECTER:
            movement = StockMovement(
                date=movement_date,
                type=StockMovement.Type.AFFECTATION,
                bien=asset,
                quantite=Decimal("1"),
                provenance=magasin,
                destination=destination,
                responsable=data["responsable"],
                observation=data.get("observation") or "Affectation enregistrée depuis le parcours d'enregistrement.",
                created_by=user,
            )
            movement.full_clean()
            movement.save()
            audit(user, AuditLog.Action.CREATE, movement)
            movement.apply()
            if data.get("detenteur"):
                asset.detenteur = data["detenteur"]
                asset.save(update_fields=["detenteur", "updated_at"])
            audit(user, AuditLog.Action.APPLY, movement)
            message = "Bien non fongible enregistré et affecté."
            redirect_to = "movement_list"
        else:
            message = "Bien non fongible enregistré en stock."
            redirect_to = "stock_list"
        return {"object": asset, "redirect": redirect_to, "message": message}


class UserAccountForm(StyledFieldsMixin, forms.Form):
    """Creation ou modification d'un compte utilisateur (superutilisateur)."""

    username = forms.CharField(label="Nom d'utilisateur", max_length=150)
    first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    last_name = forms.CharField(label="Nom", max_length=150, required=False)
    role = forms.ChoiceField(label="Rôle", choices=UserProfile.Role.choices)
    structure = forms.CharField(label="Structure", max_length=180, required=False)
    telephone = forms.CharField(label="Téléphone", max_length=40, required=False)
    password1 = forms.CharField(
        label="Mot de passe",
        widget=forms.PasswordInput,
        required=False,
    )
    password2 = forms.CharField(
        label="Confirmer le mot de passe",
        widget=forms.PasswordInput,
        required=False,
    )
    is_active = forms.BooleanField(
        label="Compte actif",
        required=False,
        initial=True,
    )

    def __init__(self, *args, instance=None, **kwargs):
        self.instance = instance
        super().__init__(*args, **kwargs)
        self.fields["role"].initial = UserProfile.Role.AUDITEUR
        if instance and not self.is_bound:
            profile = getattr(instance, "profile_matiere", None)
            self.initial.setdefault("username", instance.username)
            self.initial.setdefault("first_name", instance.first_name)
            self.initial.setdefault("last_name", instance.last_name)
            self.initial.setdefault("is_active", instance.is_active)
            if profile:
                self.initial.setdefault("role", profile.role)
                self.initial.setdefault(
                    "structure",
                    profile.structure.nom if profile.structure_id else "",
                )
                self.initial.setdefault("telephone", profile.telephone)
        self.apply_field_styles()
        self.fields["structure"].widget = DatalistTextInput(
            "dl-user-structure",
            Structure.objects.order_by("nom").values_list("nom", flat=True),
        )

    def clean(self):
        cleaned = super().clean()

        username = (cleaned.get("username") or "").strip()
        if username:
            duplicates = User.objects.filter(username__iexact=username)
            if self.instance:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                self.add_error(
                    "username", "Ce nom d'utilisateur existe déjà."
                )
            cleaned["username"] = username

        structure_name = (cleaned.get("structure") or "").strip()
        if structure_name:
            structure = Structure.objects.filter(
                nom__iexact=structure_name
            ).first()
            if not structure:
                self.add_error(
                    "structure",
                    "Cette structure n'existe pas. Créez-la d'abord dans la "
                    "rubrique Structures.",
                )
            else:
                cleaned["structure_obj"] = structure
        else:
            cleaned["structure_obj"] = None

        password1 = cleaned.get("password1") or ""
        password2 = cleaned.get("password2") or ""
        if self.instance is None and not password1:
            self.add_error(
                "password1", "Indiquez un mot de passe pour le nouveau compte."
            )
        if password1 or password2:
            if password1 != password2:
                self.add_error(
                    "password2", "Les deux mots de passe ne coïncident pas."
                )
            elif len(password1) < 8:
                self.add_error(
                    "password1",
                    "Le mot de passe doit contenir au moins 8 caractères.",
                )
        return cleaned

    @transaction.atomic
    def save(self, actor):
        data = self.cleaned_data
        structure = data.get("structure_obj")
        details = {
            "role": data["role"],
            "structure": structure.nom if structure else "",
        }
        if self.instance:
            user = self.instance
            user.username = data["username"]
            user.first_name = data["first_name"]
            user.last_name = data["last_name"]
            user.is_active = data["is_active"]
            if data.get("password1"):
                user.set_password(data["password1"])
            user.save()
            password_changed = bool(data.get("password1"))
        else:
            user = User.objects.create_user(
                username=data["username"],
                password=data["password1"],
                first_name=data["first_name"],
                last_name=data["last_name"],
                is_active=data["is_active"],
            )
            password_changed = False
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = data["role"]
        profile.structure = structure
        profile.telephone = data["telephone"]
        profile.save()
        if self.instance and self.instance.pk:
            audit(actor, AuditLog.Action.UPDATE, user, details)
        else:
            audit(actor, AuditLog.Action.CREATE, user, details)
        return user, password_changed


class ExcelImportForm(forms.Form):
    fichier = forms.FileField(label="Classeur Excel (.xlsx ou .csv)")

    def clean_fichier(self):
        fichier = self.cleaned_data["fichier"]
        extension = Path(fichier.name or "").suffix.lower()
        if extension not in {".xlsx", ".xlsm", ".csv"}:
            raise ValidationError(
                "Format non pris en charge. Utilisez un fichier .xlsx, .xlsm "
                "ou .csv (classeur Excel). Ouvrez un ancien .xls dans Excel "
                "puis enregistrez-le au format .xlsx."
            )
        maximum = getattr(settings, "MAX_UPLOAD_SIZE", 5 * 1024 * 1024)
        if fichier.size and fichier.size > maximum:
            raise ValidationError(
                f"Fichier trop volumineux ({fichier.size // (1024 * 1024)} Mo). "
                f"Maximum autorise : {maximum // (1024 * 1024)} Mo."
            )
        return fichier
