import unicodedata
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView, DeleteView, FormView, ListView, UpdateView

from .excel_import import (
    SESSION_KEY,
    ExcelImportError,
    apply_plan,
    build_plan,
    template_file_bytes,
)
from .forms import (
    AssetForm,
    CategoryForm,
    ExcelImportForm,
    MaterialForm,
    QuickRegistrationForm,
    ReceptionForm,
    StockItemForm,
    StockMovementForm,
    StructureForm,
    UserAccountForm,
)
from .models import (
    AnnualMaterialNeed,
    Asset,
    AuditLog,
    Category,
    Material,
    Reception,
    StockItem,
    StockMovement,
    Structure,
)
from .permissions import (
    can_manage,
    can_validate,
    scoped_assets,
    scoped_movements,
    scoped_receptions,
    scoped_structures,
)
from .services import audit


def visible_asset_status_choices():
    return [
        (value, label)
        for value, label in Asset.Statut.choices
        if value != Asset.Statut.EN_TRANSIT
    ]


def without_transit_movements(queryset):
    return queryset.exclude(
        Q(type=StockMovement.Type.TRANSIT) | Q(statut=StockMovement.Statut.EN_TRANSIT)
    )


def build_family_chart(materials):
    fongible_count = materials.filter(categorie__nature=Category.Nature.FONGIBLE).count()
    non_fongible_count = materials.filter(categorie__nature=Category.Nature.NON_FONGIBLE).count()
    total = fongible_count + non_fongible_count

    def percent(value):
        if not total:
            return 0
        return round((value / total) * 100, 1)

    fongible_percent = percent(fongible_count)
    return {
        "total": total,
        "fongible_angle": round((fongible_percent / 100) * 360, 1),
        "fongible_percent": fongible_percent,
        "items": [
            {
                "key": "fongible",
                "label": "Produits fongibles",
                "count": fongible_count,
                "percent": fongible_percent,
            },
            {
                "key": "non-fongible",
                "label": "Produits non fongibles",
                "count": non_fongible_count,
                "percent": percent(non_fongible_count),
            },
        ],
    }


def display_decimal(value):
    if hasattr(value, "to_integral_value") and value == value.to_integral_value():
        return int(value)
    return value


def decimal_input_value(value):
    text = format(value or Decimal("0"), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


DASHBOARD_FONGIBLE_TARGETS = (
    {
        "key": "rame_papier",
        "label": "Rame de papier",
        "keywords": (("rame", "papier"), ("ram", "papier"), ("papier", "rame")),
    },
    {
        "key": "composition_cep",
        "label": "Feuilles de composition CEP",
        "keywords": (("feuille", "composition", "cep"),),
    },
    {
        "key": "stylo_bleu",
        "label": "Stylo bleu",
        "keywords": (("stylo", "bleu"),),
    },
)


def normalize_label(value):
    normalized = unicodedata.normalize("NFKD", str(value or "").lower())
    return "".join(char for char in normalized if not unicodedata.combining(char))


def parse_dashboard_year(value):
    try:
        year = int(value)
    except (TypeError, ValueError):
        return timezone.localdate().year
    if 2020 <= year <= 2100:
        return year
    return timezone.localdate().year


def percent_width(value, maximum):
    if not maximum:
        return "0"
    percentage = (Decimal(str(value or 0)) / Decimal(str(maximum))) * Decimal("100")
    percentage = max(Decimal("0"), min(Decimal("100"), percentage))
    text = f"{percentage:.1f}"
    return text.rstrip("0").rstrip(".")


def material_matches_target(material, target):
    haystack = normalize_label(f"{material.nom} {material.categorie.nom}")
    if "ordinateur" in haystack:
        return False
    return any(
        all(keyword in haystack for keyword in keyword_group)
        for keyword_group in target["keywords"]
    )


def build_dashboard_material_targets(materials, activity_map=None):
    activity_map = activity_map or {}
    material_list = list(materials)

    def target_sort_key(material, target):
        exact_label = normalize_label(target["label"])
        exact_score = 0 if normalize_label(material.nom) == exact_label else 1
        return (
            exact_score,
            -float(activity_map.get(material.pk, 0) or 0),
            normalize_label(material.nom),
            material.pk,
        )

    selected_targets = []
    for target in DASHBOARD_FONGIBLE_TARGETS:
        candidates = [
            material
            for material in material_list
            if material_matches_target(material, target)
        ]
        if not candidates:
            continue
        primary = sorted(candidates, key=lambda item: target_sort_key(item, target))[0]
        selected_targets.append(
            {
                "key": target["key"],
                "label": target["label"],
                "material": primary,
                "materials": candidates,
                "material_ids": [material.pk for material in candidates],
                "unit": primary.unite_mesure or "unité",
            }
        )
    return selected_targets


def add_to_decimal_map(target, rows):
    for row in rows:
        target[row["materiel_id"]] = (
            target.get(row["materiel_id"], Decimal("0")) + (row["total"] or Decimal("0"))
        )


def add_rows_to_target_totals(target_totals, target_by_material_id, rows):
    for row in rows:
        target_key = target_by_material_id.get(row["materiel_id"])
        if not target_key:
            continue
        target_totals[target_key] = (
            target_totals.get(target_key, Decimal("0")) + (row["total"] or Decimal("0"))
        )


class ManageRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return can_manage(self.request.user)


class SearchMixin:
    search_fields = ()

    def get_queryset(self):
        queryset = super().get_queryset()
        query = self.request.GET.get("q", "").strip()
        if query and self.search_fields:
            criteria = Q()
            for field in self.search_fields:
                criteria |= Q(**{f"{field}__icontains": query})
            queryset = queryset.filter(criteria)
        return queryset


class AuditedCreateView(ManageRequiredMixin, CreateView):
    template_name = "materiel/form.html"

    def get_initial(self):
        initial = super().get_initial()
        form_fields = self.get_form_class().base_fields
        for field_name in form_fields:
            if field_name in self.request.GET:
                initial[field_name] = self.request.GET[field_name]
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(self.request.user, AuditLog.Action.CREATE, self.object)
        messages.success(self.request, "Enregistrement ajouté avec succès.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("submit_label", "Ajouter")
        context.setdefault("form_title", self.model._meta.verbose_name.title())
        return context


class AuditedUpdateView(ManageRequiredMixin, UpdateView):
    template_name = "materiel/form.html"

    def form_valid(self, form):
        response = super().form_valid(form)
        audit(self.request.user, AuditLog.Action.UPDATE, self.object)
        messages.success(self.request, "Modification enregistrée.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("submit_label", "Modifier")
        context.setdefault("form_title", self.model._meta.verbose_name.title())
        return context


class AuditedDeleteView(ManageRequiredMixin, DeleteView):
    template_name = "materiel/confirm_delete.html"

    def form_valid(self, form):
        obj = self.get_object()
        response = super().form_valid(form)
        audit(self.request.user, AuditLog.Action.DELETE, obj)
        messages.warning(self.request, "L'enregistrement a été masqué, pas effacé physiquement.")
        return response


@login_required
def dashboard(request):
    month = request.GET.get("mois")
    dashboard_year = parse_dashboard_year(
        request.POST.get("besoin_annee") if request.method == "POST" else request.GET.get("annee")
    )

    fongible_materials = Material.objects.select_related("categorie").filter(
        categorie__nature=Category.Nature.FONGIBLE
    )
    movements = without_transit_movements(
        scoped_movements(
            request.user,
            StockMovement.objects.select_related("materiel", "bien", "provenance", "destination"),
        )
    )
    receptions = scoped_receptions(
        request.user,
        Reception.objects.select_related("materiel", "structure_destination"),
    )

    stock_items = StockItem.objects.select_related("materiel", "emplacement").filter(
        materiel__in=fongible_materials
    )
    low_stock = [
        item for item in stock_items if item.quantite_disponible <= item.materiel.seuil_minimal
    ]

    activity_rows = movements.filter(
        materiel__categorie__nature=Category.Nature.FONGIBLE,
        type__in=[StockMovement.Type.RECEPTION, StockMovement.Type.ENTREE_MAGASIN],
        is_applied=True,
    ).values("materiel_id").annotate(total=Sum("quantite"))
    activity_map = {row["materiel_id"]: row["total"] or Decimal("0") for row in activity_rows}
    dashboard_targets = build_dashboard_material_targets(
        fongible_materials,
        activity_map,
    )

    if request.method == "POST":
        if not can_manage(request.user):
            raise PermissionDenied
        errors = []
        saved_needs = []
        for target in dashboard_targets:
            material = target["material"]
            raw_value = request.POST.get(f"besoin_{material.pk}", "").strip()
            if not raw_value:
                quantity = Decimal("0")
            else:
                try:
                    quantity = Decimal(raw_value.replace(",", "."))
                except InvalidOperation:
                    errors.append(material.nom)
                    continue
            if quantity < 0:
                errors.append(material.nom)
                continue
            need, created = AnnualMaterialNeed.objects.update_or_create(
                annee=dashboard_year,
                materiel=material,
                defaults={"quantite": quantity, "updated_by": request.user},
            )
            saved_needs.append((need, created))
        if errors:
            messages.error(
                request,
                "Certains besoins annuels ne sont pas valides. Utilisez des quantités positives.",
            )
        else:
            for need, created in saved_needs:
                audit(
                    request.user,
                    AuditLog.Action.CREATE if created else AuditLog.Action.UPDATE,
                    need,
                )
            messages.success(request, "Besoins annuels enregistrés.")
            return redirect(f"{reverse('dashboard')}?annee={dashboard_year}")

    material_ids = [
        material_id
        for target in dashboard_targets
        for material_id in target["material_ids"]
    ]
    target_by_material_id = {
        material_id: target["key"]
        for target in dashboard_targets
        for material_id in target["material_ids"]
    }
    received_map = {target["key"]: Decimal("0") for target in dashboard_targets}
    if material_ids:
        # Les réceptions formelles et les entrées de stock enregistrées comme
        # mouvements décrivent souvent la même livraison. Pour éviter de compter
        # deux fois la quantité reçue, on privilégie les réceptions formelles et
        # on ne retombe sur les mouvements d'entrée que lorsqu'aucune réception
        # n'existe pour la cible sur l'année considérée.
        reception_totals = {target["key"]: Decimal("0") for target in dashboard_targets}
        add_rows_to_target_totals(
            reception_totals,
            target_by_material_id,
            receptions.filter(
                materiel_id__in=material_ids,
                date__year=dashboard_year,
                statut__in=[
                    Reception.Statut.RECU,
                    Reception.Statut.CONTROLE,
                    Reception.Statut.CLOTURE,
                ],
            ).values("materiel_id").annotate(total=Sum("quantite")),
        )
        movement_totals = {target["key"]: Decimal("0") for target in dashboard_targets}
        add_rows_to_target_totals(
            movement_totals,
            target_by_material_id,
            movements.filter(
                materiel_id__in=material_ids,
                date__year=dashboard_year,
                type__in=[StockMovement.Type.RECEPTION, StockMovement.Type.ENTREE_MAGASIN],
                is_applied=True,
            ).values("materiel_id").annotate(total=Sum("quantite")),
        )
        for key in received_map:
            received_map[key] = reception_totals[key] or movement_totals[key]

    need_map = {
        item.materiel_id: item
        for item in AnnualMaterialNeed.objects.filter(
            annee=dashboard_year,
            materiel_id__in=[target["material"].pk for target in dashboard_targets],
        )
    }
    annual_need_chart = []
    for target in dashboard_targets:
        material = target["material"]
        need_quantity = (
            need_map[material.pk].quantite if material.pk in need_map else Decimal("0")
        )
        received_quantity = received_map.get(target["key"], Decimal("0"))
        gap_quantity = need_quantity - received_quantity
        pair_maximum = max(need_quantity, received_quantity, Decimal("0"))
        annual_need_chart.append(
            {
                "key": target["key"],
                "label": target["label"],
                "material": material,
                "unit": target["unit"],
                "need": display_decimal(need_quantity),
                "need_input": decimal_input_value(need_quantity),
                "received": display_decimal(received_quantity),
                "need_height": percent_width(need_quantity, pair_maximum),
                "received_height": percent_width(received_quantity, pair_maximum),
                "has_gap": gap_quantity != 0,
                "gap": display_decimal(abs(gap_quantity)),
                "gap_label": "Manque" if gap_quantity > 0 else "Excédent",
                "gap_kind": "shortage" if gap_quantity > 0 else "surplus",
            }
        )

    distribution_sections = []
    if material_ids:
        for target in dashboard_targets:
            rows = list(
                movements.filter(
                    materiel_id__in=target["material_ids"],
                    date__year=dashboard_year,
                    type=StockMovement.Type.AFFECTATION,
                    is_applied=True,
                    destination__isnull=False,
                )
                .values("destination__nom")
                .annotate(total=Sum("quantite"))
                .order_by("destination__nom")
            )
            maximum_distribution = max(
                [row["total"] or Decimal("0") for row in rows] or [Decimal("0")]
            )
            distribution_sections.append(
                {
                    "key": target["key"],
                    "label": target["label"],
                    "material": target["material"],
                    "unit": target["unit"],
                    "rows": [
                        {
                            "structure": row["destination__nom"],
                            "quantity": display_decimal(row["total"] or Decimal("0")),
                            "height": percent_width(row["total"] or Decimal("0"), maximum_distribution),
                        }
                        for row in rows
                    ],
                }
            )

    recent_movements = movements
    if month:
        recent_movements = recent_movements.filter(date__month=month)
    if dashboard_year:
        recent_movements = recent_movements.filter(date__year=dashboard_year)

    context = {
        "mois": month,
        "annee": dashboard_year,
        "priority_materials": [target["material"] for target in dashboard_targets],
        "annual_need_chart": annual_need_chart,
        "distribution_sections": distribution_sections,
        "low_stock": low_stock[:8],
        "recent_movements": recent_movements[:8],
    }
    return render(request, "materiel/dashboard.html", context)


class QuickRegistrationView(ManageRequiredMixin, FormView):
    form_class = QuickRegistrationForm
    template_name = "materiel/quick_register.html"

    def form_valid(self, form):
        try:
            result = form.save(self.request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
            return self.form_invalid(form)
        messages.success(self.request, result["message"])
        return redirect(result["redirect"])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form_title"] = "Enregistrement"
        context["submit_label"] = "Enregistrer"
        context["sugg_designations"] = (
            Material.objects.order_by("nom").values_list("nom", flat=True)
        )
        context["sugg_categories_fongible"] = (
            Category.all_objects.filter(nature=Category.Nature.FONGIBLE)
            .order_by("nom")
            .values_list("nom", flat=True)
        )
        context["sugg_categories_non_fongible"] = (
            Category.all_objects.filter(nature=Category.Nature.NON_FONGIBLE)
            .order_by("nom")
            .values_list("nom", flat=True)
        )
        context["sugg_magasins"] = (
            Structure.all_objects.filter(type=Structure.Type.MAGASIN)
            .order_by("nom")
            .values_list("nom", flat=True)
        )
        context["sugg_structures"] = (
            Structure.all_objects.order_by("nom").values_list("nom", flat=True)
        )
        context["sugg_detenteurs"] = (
            Asset.all_objects.exclude(detenteur="")
            .order_by("detenteur")
            .values_list("detenteur", flat=True)
            .distinct()
        )
        context["sugg_responsables"] = (
            StockMovement.all_objects.exclude(responsable="")
            .order_by("responsable")
            .values_list("responsable", flat=True)
            .distinct()
        )
        return context


def _import_success_message(summary):
    parts = []
    labels = (
        ("structures", "structure(s)"),
        ("categories", "catégorie(s)"),
        ("materials", "matériel(aux)"),
        ("assets", "bien(s) non fongible(s)"),
        ("stock_entries", "entrée(s) de stock"),
        ("movements", "mouvement(s)"),
        ("movements_skipped", "mouvement(s) déjà importé(s)"),
    )
    for key, label in labels:
        if summary.get(key):
            parts.append(f"{summary[key]} {label}")
    if summary.get("stock_skipped"):
        parts.append(
            f"{summary['stock_skipped']} quantité(s) déjà en stock "
            "(non recomptée(s))"
        )
    if summary.get("existing"):
        parts.append(f"{summary['existing']} élément(s) déjà existant(s)")
    if not parts:
        return (
            "Import terminé : rien de nouveau à créer, le fichier correspond "
            "déjà à la base."
        )
    return "Import terminé : " + ", ".join(parts) + "."


@login_required
def excel_import(request):
    """Analyse un classeur Excel, montre un apercu puis applique l'import."""
    if not can_manage(request.user):
        raise PermissionDenied
    plan = request.session.get(SESSION_KEY)

    if request.method == "POST":
        action = request.POST.get("action", "upload")

        if action in {"cancel", "reset"}:
            request.session.pop(SESSION_KEY, None)
            if action == "cancel":
                messages.info(request, "Import annulé : aucune donnée écrite.")
            return redirect("excel_import")

        if action == "confirm":
            if not plan:
                messages.error(
                    request,
                    "Aucun fichier en attente. Analysez d'abord un classeur.",
                )
                return redirect("excel_import")
            if not plan.get("rows"):
                messages.error(
                    request,
                    "Le fichier ne contient aucune ligne valide à importer.",
                )
                return redirect("excel_import")
            try:
                summary = apply_plan(plan, request.user)
            except (ValidationError, ValueError) as exc:
                if hasattr(exc, "messages"):
                    detail = " ".join(str(message) for message in exc.messages)
                else:
                    detail = str(exc)
                messages.error(
                    request,
                    "Import annulé, aucune donnée n'a été écrite : " + detail,
                )
                return redirect("excel_import")
            request.session.pop(SESSION_KEY, None)
            messages.success(request, _import_success_message(summary))
            return redirect("dashboard")

        form = ExcelImportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                new_plan = build_plan(form.cleaned_data["fichier"])
            except ExcelImportError as exc:
                form.add_error("fichier", str(exc))
            else:
                request.session[SESSION_KEY] = new_plan
                if not new_plan["rows"]:
                    messages.error(
                        request,
                        "Aucune ligne valide : corrigez les erreurs "
                        "signalées puis rechargez le fichier.",
                    )
                return redirect("excel_import")
    else:
        form = ExcelImportForm()

    return render(
        request,
        "materiel/excel_import.html",
        {"form": form, "plan": plan},
    )


@login_required
def excel_import_template(request):
    """Telecharge le modele de classeur Excel pour préparer le fichier."""
    if not can_manage(request.user):
        raise PermissionDenied
    response = HttpResponse(
        template_file_bytes(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = (
        'attachment; filename="modele-import-comptabilite-matiere.xlsx"'
    )
    return response


class StructureListView(LoginRequiredMixin, SearchMixin, ListView):
    model = Structure
    template_name = "materiel/structure_list.html"
    paginate_by = 25
    search_fields = ("nom", "province", "commune", "responsable")

    def get_queryset(self):
        return scoped_structures(self.request.user, super().get_queryset())


class StructureCreateView(AuditedCreateView):
    model = Structure
    form_class = StructureForm
    success_url = reverse_lazy("structure_list")


class StructureUpdateView(AuditedUpdateView):
    model = Structure
    form_class = StructureForm
    success_url = reverse_lazy("structure_list")


class StructureDeleteView(AuditedDeleteView):
    model = Structure
    success_url = reverse_lazy("structure_list")


class CategoryListView(LoginRequiredMixin, SearchMixin, ListView):
    model = Category
    template_name = "materiel/category_list.html"
    paginate_by = 25
    search_fields = ("code", "nom", "description")


class CategoryCreateView(AuditedCreateView):
    model = Category
    form_class = CategoryForm
    success_url = reverse_lazy("category_list")


class CategoryUpdateView(AuditedUpdateView):
    model = Category
    form_class = CategoryForm
    success_url = reverse_lazy("category_list")


class CategoryDeleteView(AuditedDeleteView):
    model = Category
    success_url = reverse_lazy("category_list")


class MaterialListView(LoginRequiredMixin, SearchMixin, ListView):
    model = Material
    template_name = "materiel/material_list.html"
    paginate_by = 25
    search_fields = ("nom", "categorie__nom", "description")

    def get_queryset(self):
        return super().get_queryset().select_related("categorie")


class MaterialCreateView(AuditedCreateView):
    model = Material
    form_class = MaterialForm
    success_url = reverse_lazy("material_list")


class MaterialUpdateView(AuditedUpdateView):
    model = Material
    form_class = MaterialForm
    success_url = reverse_lazy("material_list")


class MaterialDeleteView(AuditedDeleteView):
    model = Material
    success_url = reverse_lazy("material_list")


class StockItemListView(LoginRequiredMixin, SearchMixin, ListView):
    model = StockItem
    template_name = "materiel/stock_list.html"
    paginate_by = 25
    search_fields = ("materiel__nom", "emplacement__nom")

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("materiel", "emplacement")
            .filter(materiel__categorie__nature=Category.Nature.FONGIBLE)
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query = self.request.GET.get("q", "").strip()
        assets = scoped_assets(
            self.request.user,
            Asset.objects.select_related("materiel", "structure_actuelle"),
        ).filter(
            materiel__categorie__nature=Category.Nature.NON_FONGIBLE,
            statut=Asset.Statut.EN_STOCK,
        )
        if query:
            assets = assets.filter(
                Q(code_matricule__icontains=query)
                | Q(materiel__nom__icontains=query)
                | Q(type_modele__icontains=query)
                | Q(numero_serie__icontains=query)
                | Q(immatriculation__icontains=query)
                | Q(structure_actuelle__nom__icontains=query)
                | Q(detenteur__icontains=query)
            )
        context["assets_in_stock"] = assets
        return context


class StockItemCreateView(AuditedCreateView):
    model = StockItem
    form_class = StockItemForm
    success_url = reverse_lazy("stock_list")


class StockItemUpdateView(AuditedUpdateView):
    model = StockItem
    form_class = StockItemForm
    success_url = reverse_lazy("stock_list")


class StockItemDeleteView(AuditedDeleteView):
    model = StockItem
    success_url = reverse_lazy("stock_list")


class AssetListView(LoginRequiredMixin, SearchMixin, ListView):
    model = Asset
    template_name = "materiel/asset_list.html"
    paginate_by = 25
    search_fields = (
        "code_matricule",
        "materiel__nom",
        "type_modele",
        "numero_serie",
        "immatriculation",
        "detenteur",
        "structure_actuelle__nom",
    )

    def get_queryset(self):
        queryset = super().get_queryset().select_related("materiel", "structure_actuelle")
        return scoped_assets(self.request.user, queryset).exclude(statut=Asset.Statut.EN_TRANSIT)


class AssetCreateView(AuditedCreateView):
    model = Asset
    form_class = AssetForm
    success_url = reverse_lazy("asset_list")


class AssetUpdateView(AuditedUpdateView):
    model = Asset
    form_class = AssetForm
    success_url = reverse_lazy("asset_list")


class AssetDeleteView(AuditedDeleteView):
    model = Asset
    success_url = reverse_lazy("asset_list")


class ReceptionListView(LoginRequiredMixin, SearchMixin, ListView):
    model = Reception
    template_name = "materiel/reception_list.html"
    paginate_by = 25
    search_fields = ("reference", "materiel__nom", "fournisseur", "responsable")

    def get_queryset(self):
        queryset = super().get_queryset().select_related("materiel", "structure_destination")
        return scoped_receptions(self.request.user, queryset)


class ReceptionCreateView(AuditedCreateView):
    model = Reception
    form_class = ReceptionForm
    success_url = reverse_lazy("reception_list")


class ReceptionUpdateView(AuditedUpdateView):
    model = Reception
    form_class = ReceptionForm
    success_url = reverse_lazy("reception_list")


class ReceptionDeleteView(AuditedDeleteView):
    model = Reception
    success_url = reverse_lazy("reception_list")


class MovementListView(LoginRequiredMixin, SearchMixin, ListView):
    model = StockMovement
    template_name = "materiel/movement_list.html"
    paginate_by = 25
    search_fields = (
        "materiel__nom",
        "bien__code_matricule",
        "responsable",
        "provenance__nom",
        "destination__nom",
    )

    def get_queryset(self):
        queryset = super().get_queryset().select_related(
            "materiel",
            "bien__materiel",
            "provenance",
            "destination",
            "created_by",
        )
        return without_transit_movements(scoped_movements(self.request.user, queryset))


class MovementCreateView(AuditedCreateView):
    model = StockMovement
    form_class = StockMovementForm
    success_url = reverse_lazy("movement_list")

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        with transaction.atomic():
            response = super().form_valid(form)
            try:
                self.object.apply()
            except ValidationError as exc:
                form.add_error(None, exc)
                return self.form_invalid(form)
            audit(self.request.user, AuditLog.Action.APPLY, self.object)
        return response


@login_required
def confirm_movement(request, pk):
    movement = get_object_or_404(StockMovement, pk=pk, is_active=True)
    if not can_validate(request.user):
        raise PermissionDenied
    if movement.type == StockMovement.Type.TRANSIT or movement.statut == StockMovement.Statut.EN_TRANSIT:
        messages.error(request, "Le suivi du matériel en transit a été retiré de l'application.")
        return redirect("movement_list")
    if request.method == "POST":
        movement.statut = StockMovement.Statut.CONFIRME
        movement.save(update_fields=["statut", "updated_at"])
        if movement.bien and movement.destination:
            movement.bien.statut = Asset.Statut.RECU
            movement.bien.structure_actuelle = movement.destination
            movement.bien.save(update_fields=["statut", "structure_actuelle", "updated_at"])
        audit(request.user, AuditLog.Action.CONFIRM, movement)
        messages.success(request, "Réception confirmée.")
        return redirect("movement_list")
    return render(request, "materiel/confirm_movement.html", {"movement": movement})


@login_required
def movement_document(request, pk):
    """Sert le justificatif joint a un mouvement (apres connexion + perimetre)."""
    movement = get_object_or_404(
        scoped_movements(
            request.user,
            StockMovement.objects.select_related("materiel", "bien__materiel"),
        ),
        pk=pk,
        is_active=True,
    )
    if not movement.document:
        raise Http404("Aucun document joint a ce mouvement.")
    return FileResponse(
        movement.document.open("rb"),
        as_attachment=False,
        filename=movement.document.name.rsplit("/", 1)[-1],
    )


@login_required
def reception_document(request, pk):
    """Sert le justificatif joint a une reception (apres connexion + perimetre)."""
    reception = get_object_or_404(
        scoped_receptions(request.user, Reception.objects.all()),
        pk=pk,
        is_active=True,
    )
    if not reception.justificatif:
        raise Http404("Aucun document joint a cette reception.")
    return FileResponse(
        reception.justificatif.open("rb"),
        as_attachment=False,
        filename=reception.justificatif.name.rsplit("/", 1)[-1],
    )


@login_required
def movement_pdf(request, pk):
    movement = get_object_or_404(
        without_transit_movements(
            scoped_movements(
                request.user,
                StockMovement.objects.select_related("materiel", "bien__materiel", "provenance", "destination"),
            )
        ),
        pk=pk,
        is_active=True,
    )
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="mouvement-{movement.pk}.pdf"'

    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
    except ImportError:
        response.content = b"Le module reportlab n'est pas installe."
        return response

    page = canvas.Canvas(response, pagesize=A4)
    width, height = A4
    y = height - 60
    page.setFont("Helvetica-Bold", 16)
    page.drawString(60, y, "Bordereau de mouvement de matériel")
    y -= 40
    page.setFont("Helvetica", 11)
    lines = [
        ("Date", movement.date.strftime("%d/%m/%Y")),
        ("Type", movement.get_type_display()),
        ("Matériel", movement.libelle_materiel),
        ("Quantité", f"{movement.quantite:g}"),
        ("Provenance", str(movement.provenance or "-")),
        ("Destination", str(movement.destination or "-")),
        ("Responsable", movement.responsable),
        ("Statut", movement.get_statut_display()),
        ("Observation", movement.observation or "-"),
    ]
    for label, value in lines:
        page.setFont("Helvetica-Bold", 10)
        page.drawString(60, y, f"{label} :")
        page.setFont("Helvetica", 10)
        page.drawString(180, y, str(value)[:80])
        y -= 24
    y -= 40
    page.line(60, y, 220, y)
    page.line(width - 220, y, width - 60, y)
    page.drawString(80, y - 18, "Gestionnaire")
    page.drawString(width - 200, y - 18, "Beneficiaire")
    page.showPage()
    page.save()
    return response


class AuditLogListView(LoginRequiredMixin, ListView):
    model = AuditLog
    template_name = "materiel/audit_list.html"
    paginate_by = 30

    def dispatch(self, request, *args, **kwargs):
        if not can_validate(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def cookies_test(request):
    """Diagnostic apercu : verifie que les cookies traversent le proxy."""
    probe_received = request.COOKIES.get("cookie_probe") == "1"
    response = render(
        request,
        "materiel/cookies_test.html",
        {
            "probe_received": probe_received,
            "cookies": sorted(request.COOKIES.keys()),
        },
    )
    if not probe_received:
        response.set_cookie("cookie_probe", "1", samesite="None", secure=True)
    return response


class SuperuserRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Reserve la vue aux superutilisateurs (gestion des comptes)."""

    def test_func(self):
        return self.request.user.is_superuser


class UserAccountListView(SuperuserRequiredMixin, SearchMixin, ListView):
    model = User
    template_name = "materiel/user_list.html"
    paginate_by = 25
    search_fields = (
        "username",
        "first_name",
        "last_name",
        "profile_matiere__structure__nom",
    )

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("profile_matiere__structure")
            .order_by("username")
        )


class UserAccountCreateView(SuperuserRequiredMixin, FormView):
    form_class = UserAccountForm
    template_name = "materiel/form.html"
    success_url = reverse_lazy("user_list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form_title"] = "Nouveau compte"
        context["submit_label"] = "Créer le compte"
        return context

    def form_valid(self, form):
        user, _ = form.save(self.request.user)
        messages.success(
            self.request, f"Compte « {user.username} » créé."
        )
        return super().form_valid(form)


class UserAccountUpdateView(SuperuserRequiredMixin, FormView):
    form_class = UserAccountForm
    template_name = "materiel/form.html"
    success_url = reverse_lazy("user_list")

    def get_target(self):
        return get_object_or_404(User, pk=self.kwargs["pk"])

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.get_target()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form_title"] = f"Compte : {self.get_target().username}"
        context["submit_label"] = "Enregistrer"
        return context

    def form_valid(self, form):
        user, password_changed = form.save(self.request.user)
        if password_changed and user.pk == self.request.user.pk:
            logout(self.request)
            messages.success(
                self.request,
                "Votre mot de passe a été modifié — reconnectez-vous.",
            )
            return redirect("login")
        messages.success(self.request, f"Compte « {user.username} » mis à jour.")
        return super().form_valid(form)
