from django.urls import reverse

from .permissions import can_manage, can_validate, can_view_all, get_profile

# Page cible du bouton « Retour » pour chaque page de l'application.
# Absent de la table = pas de bouton (tableau de bord, connexion...).
BACK_TARGETS = {
    "quick_register": "dashboard",
    "excel_import": "dashboard",
    "audit_list": "dashboard",
    "structure_list": "dashboard",
    "structure_create": "structure_list",
    "structure_update": "structure_list",
    "structure_delete": "structure_list",
    "category_list": "dashboard",
    "category_create": "category_list",
    "category_update": "category_list",
    "category_delete": "category_list",
    "material_list": "dashboard",
    "material_create": "material_list",
    "material_update": "material_list",
    "material_delete": "material_list",
    "stock_list": "dashboard",
    "stock_create": "stock_list",
    "stock_update": "stock_list",
    "stock_delete": "stock_list",
    "asset_list": "dashboard",
    "asset_create": "asset_list",
    "asset_update": "asset_list",
    "asset_delete": "asset_list",
    "reception_list": "dashboard",
    "reception_create": "reception_list",
    "reception_update": "reception_list",
    "reception_delete": "reception_list",
    "movement_list": "dashboard",
    "movement_create": "movement_list",
    "movement_confirm": "movement_list",
    "user_list": "dashboard",
    "user_create": "user_list",
    "user_update": "user_list",
}


def app_permissions(request):
    user = getattr(request, "user", None)
    match = getattr(request, "resolver_match", None)
    back_url = None
    if match and match.url_name in BACK_TARGETS:
        back_url = reverse(BACK_TARGETS[match.url_name])
    return {
        "app_title": "Comptabilite matiere DREPPNF",
        "can_manage": can_manage(user),
        "can_validate": can_validate(user),
        "can_view_all": can_view_all(user),
        "current_profile": get_profile(user),
        "back_url": back_url,
    }
