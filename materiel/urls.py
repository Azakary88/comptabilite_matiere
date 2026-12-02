from django.urls import path
from django.views.generic import RedirectView

from . import views


urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("enregistrement/", views.QuickRegistrationView.as_view(), name="quick_register"),
    path(
        "enregistrement-rapide/",
        RedirectView.as_view(pattern_name="quick_register", permanent=False),
    ),
    path("import-excel/", views.excel_import, name="excel_import"),
    path(
        "import-excel/modele/",
        views.excel_import_template,
        name="excel_import_template",
    ),
    path("structures/", views.StructureListView.as_view(), name="structure_list"),
    path("structures/ajouter/", views.StructureCreateView.as_view(), name="structure_create"),
    path("structures/<int:pk>/modifier/", views.StructureUpdateView.as_view(), name="structure_update"),
    path("structures/<int:pk>/supprimer/", views.StructureDeleteView.as_view(), name="structure_delete"),
    path("categories/", views.CategoryListView.as_view(), name="category_list"),
    path("categories/ajouter/", views.CategoryCreateView.as_view(), name="category_create"),
    path("categories/<int:pk>/modifier/", views.CategoryUpdateView.as_view(), name="category_update"),
    path("categories/<int:pk>/supprimer/", views.CategoryDeleteView.as_view(), name="category_delete"),
    path("materiels/", views.MaterialListView.as_view(), name="material_list"),
    path("materiels/ajouter/", views.MaterialCreateView.as_view(), name="material_create"),
    path("materiels/<int:pk>/modifier/", views.MaterialUpdateView.as_view(), name="material_update"),
    path("materiels/<int:pk>/supprimer/", views.MaterialDeleteView.as_view(), name="material_delete"),
    path("stocks/", views.StockItemListView.as_view(), name="stock_list"),
    path("stocks/ajouter/", views.StockItemCreateView.as_view(), name="stock_create"),
    path("stocks/<int:pk>/modifier/", views.StockItemUpdateView.as_view(), name="stock_update"),
    path("stocks/<int:pk>/supprimer/", views.StockItemDeleteView.as_view(), name="stock_delete"),
    path("biens/", views.AssetListView.as_view(), name="asset_list"),
    path("biens/ajouter/", views.AssetCreateView.as_view(), name="asset_create"),
    path("biens/<int:pk>/modifier/", views.AssetUpdateView.as_view(), name="asset_update"),
    path("biens/<int:pk>/supprimer/", views.AssetDeleteView.as_view(), name="asset_delete"),
    path("receptions/", views.ReceptionListView.as_view(), name="reception_list"),
    path("receptions/ajouter/", views.ReceptionCreateView.as_view(), name="reception_create"),
    path("receptions/<int:pk>/modifier/", views.ReceptionUpdateView.as_view(), name="reception_update"),
    path("receptions/<int:pk>/supprimer/", views.ReceptionDeleteView.as_view(), name="reception_delete"),
    path("mouvements/", views.MovementListView.as_view(), name="movement_list"),
    path("mouvements/ajouter/", views.MovementCreateView.as_view(), name="movement_create"),
    path("mouvements/<int:pk>/confirmer/", views.confirm_movement, name="movement_confirm"),
    path("mouvements/<int:pk>/pdf/", views.movement_pdf, name="movement_pdf"),
    path(
        "mouvements/<int:pk>/document/",
        views.movement_document,
        name="movement_document",
    ),
    path(
        "receptions/<int:pk>/document/",
        views.reception_document,
        name="reception_document",
    ),
    path("audit/", views.AuditLogListView.as_view(), name="audit_list"),
    path("comptes/", views.UserAccountListView.as_view(), name="user_list"),
    path(
        "comptes/ajouter/",
        views.UserAccountCreateView.as_view(),
        name="user_create",
    ),
    path(
        "comptes/<int:pk>/modifier/",
        views.UserAccountUpdateView.as_view(),
        name="user_update",
    ),
    path("cookies-test/", views.cookies_test, name="cookies_test"),
]
