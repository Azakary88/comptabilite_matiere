from django.contrib import admin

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
    UserProfile,
)


def without_choice(choices, *excluded_values):
    excluded = {str(value) for value in excluded_values}
    return [(value, label) for value, label in choices if str(value) not in excluded]


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "structure", "telephone")
    list_filter = ("role", "structure")
    search_fields = ("user__username", "user__first_name", "user__last_name")


@admin.register(Structure)
class StructureAdmin(admin.ModelAdmin):
    list_display = ("nom", "type", "province", "commune", "responsable", "is_active")
    list_filter = ("type", "is_active")
    search_fields = ("nom", "province", "commune", "responsable")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("code", "nom", "nature", "is_active")
    list_filter = ("nature", "is_active")
    search_fields = ("code", "nom")


@admin.register(Material)
class MaterialAdmin(admin.ModelAdmin):
    list_display = ("nom", "categorie", "unite_mesure", "seuil_minimal")
    list_filter = ("categorie__nature", "categorie")
    search_fields = ("nom", "description")


@admin.register(StockItem)
class StockItemAdmin(admin.ModelAdmin):
    list_display = ("materiel", "quantite_disponible", "seuil_minimal", "emplacement")
    list_filter = ("emplacement",)
    search_fields = ("materiel__nom",)


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = (
        "code_matricule",
        "materiel",
        "etat",
        "statut",
        "structure_actuelle",
        "detenteur",
    )
    list_filter = ("etat", "statut", "structure_actuelle")
    search_fields = ("code_matricule", "materiel__nom", "detenteur", "numero_serie")

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "statut":
            kwargs["choices"] = without_choice(Asset.Statut.choices, Asset.Statut.EN_TRANSIT)
        return super().formfield_for_choice_field(db_field, request, **kwargs)


@admin.register(Reception)
class ReceptionAdmin(admin.ModelAdmin):
    list_display = ("reference", "date", "materiel", "quantite", "structure_destination", "statut")
    list_filter = ("statut", "structure_destination", "date")
    search_fields = ("reference", "materiel__nom", "fournisseur", "responsable")


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("date", "type", "materiel", "bien", "quantite", "statut", "is_applied")
    list_filter = ("type", "statut", "is_applied", "date")
    search_fields = ("materiel__nom", "bien__code_matricule", "responsable")
    readonly_fields = ("is_applied",)

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "type":
            kwargs["choices"] = without_choice(
                StockMovement.Type.choices,
                StockMovement.Type.TRANSIT,
                StockMovement.Type.CONFIRMATION,
            )
        elif db_field.name == "statut":
            kwargs["choices"] = without_choice(
                StockMovement.Statut.choices,
                StockMovement.Statut.EN_TRANSIT,
            )
        return super().formfield_for_choice_field(db_field, request, **kwargs)


@admin.register(AnnualMaterialNeed)
class AnnualMaterialNeedAdmin(admin.ModelAdmin):
    list_display = ("annee", "materiel", "quantite", "updated_by", "updated_at")
    list_filter = ("annee", "materiel__categorie")
    search_fields = ("materiel__nom", "updated_by__username")
    readonly_fields = ("updated_at",)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "action", "model_label", "object_repr")
    list_filter = ("action", "model_label", "created_at")
    search_fields = ("object_repr", "user__username")
    readonly_fields = ("created_at", "user", "action", "model_label", "object_id", "object_repr", "details")
