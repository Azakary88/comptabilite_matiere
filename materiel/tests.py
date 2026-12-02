import tempfile
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import AssetForm, StockMovementForm, StructureForm
from .models import AnnualMaterialNeed, Asset, Category, Material, Reception, StockItem, StockMovement, Structure, UserProfile
from .validators import validate_upload


class StockSecurityTests(TestCase):
    def setUp(self):
        self.magasin = Structure.objects.create(
            nom="Magasin test",
            type=Structure.Type.MAGASIN,
        )
        self.service = Structure.objects.create(
            nom="Service test",
            type=Structure.Type.SERVICE,
        )
        self.category = Category.objects.create(
            code="FON-TEST",
            nom="Fongible test",
            nature=Category.Nature.FONGIBLE,
        )
        self.material = Material.objects.create(
            nom="Article test",
            categorie=self.category,
            unite_mesure="Unite",
            seuil_minimal=Decimal("2"),
        )
        self.stock = StockItem.objects.create(
            materiel=self.material,
            quantite_disponible=Decimal("5"),
            emplacement=self.magasin,
        )

    def test_prevents_stock_overdraw(self):
        movement = StockMovement(
            type=StockMovement.Type.SORTIE_MAGASIN,
            materiel=self.material,
            quantite=Decimal("6"),
            provenance=self.magasin,
            destination=self.service,
            responsable="Test",
        )
        with self.assertRaises(ValidationError):
            movement.full_clean()

    def test_applies_stock_exit(self):
        movement = StockMovement.objects.create(
            type=StockMovement.Type.SORTIE_MAGASIN,
            materiel=self.material,
            quantite=Decimal("3"),
            provenance=self.magasin,
            destination=self.service,
            responsable="Test",
        )
        movement.apply()
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantite_disponible, Decimal("2.00"))

    def test_transit_movement_is_no_longer_allowed(self):
        movement = StockMovement(
            type=StockMovement.Type.TRANSIT,
            materiel=self.material,
            quantite=Decimal("1"),
            provenance=self.magasin,
            destination=self.service,
            responsable="Test",
        )

        with self.assertRaises(ValidationError):
            movement.full_clean()

    def test_entry_movement_restores_inactive_stock_item(self):
        self.stock.delete()
        movement = StockMovement.objects.create(
            type=StockMovement.Type.ENTREE_MAGASIN,
            materiel=self.material,
            quantite=Decimal("4"),
            destination=self.magasin,
            responsable="Test",
        )

        movement.apply()

        stock = StockItem.all_objects.get(materiel=self.material)
        self.assertTrue(stock.is_active)
        self.assertEqual(stock.quantite_disponible, Decimal("4.00"))


class StockListTests(TestCase):
    def setUp(self):
        self.magasin = Structure.objects.create(
            nom="Magasin stock",
            type=Structure.Type.MAGASIN,
        )
        self.service = Structure.objects.create(
            nom="Service stock",
            type=Structure.Type.SERVICE,
        )
        self.fongible = Category.objects.create(
            code="F-STOCK",
            nom="Categorie fongible stock",
            nature=Category.Nature.FONGIBLE,
        )
        self.non_fongible = Category.objects.create(
            code="NF-STOCK",
            nom="Categorie durable stock",
            nature=Category.Nature.NON_FONGIBLE,
        )
        self.material_fongible = Material.objects.create(
            nom="Stylo stock",
            categorie=self.fongible,
            unite_mesure="Unite",
        )
        self.material_asset = Material.objects.create(
            nom="Ordinateur stock",
            categorie=self.non_fongible,
        )
        StockItem.objects.create(
            materiel=self.material_fongible,
            quantite_disponible=Decimal("7"),
            emplacement=self.magasin,
        )
        self.asset_in_stock = Asset.objects.create(
            materiel=self.material_asset,
            code_matricule="NF-STOCK-001",
            statut=Asset.Statut.EN_STOCK,
            structure_actuelle=self.magasin,
        )
        Asset.objects.create(
            materiel=self.material_asset,
            code_matricule="NF-STOCK-002",
            statut=Asset.Statut.AFFECTE,
            structure_actuelle=self.service,
        )
        self.user = User.objects.create_user(
            username="gestionnaire_stock",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_stock_list_separates_fongible_stock_and_assets_in_stock(self):
        response = self.client.get(reverse("stock_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Produits fongibles")
        self.assertContains(response, "Biens non fongibles en stock")
        self.assertContains(response, "Stylo stock")
        self.assertContains(response, "NF-STOCK-001")
        self.assertNotContains(response, "NF-STOCK-002")
        self.assertEqual(list(response.context["assets_in_stock"]), [self.asset_in_stock])

    def test_stock_list_search_filters_assets_in_stock(self):
        response = self.client.get(reverse("stock_list"), {"q": "NF-STOCK-001"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "NF-STOCK-001")
        self.assertNotContains(response, "Stylo stock")


class StructureFormDirectInputTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="gestionnaire_structure",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_structure_form_uses_direct_inputs_for_type_and_parent(self):
        parent = Structure.objects.create(
            nom="DPEPPNF test",
            type=Structure.Type.DPEPPNF,
        )

        response = self.client.get(
            reverse("structure_create"),
            {"parent": parent.pk, "type": Structure.Type.ECOLE},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<select name="type"')
        self.assertNotContains(response, '<select name="parent"')
        self.assertContains(response, 'value="École"')
        self.assertContains(response, 'value="DPEPPNF test"')

    def test_structure_form_creates_structure_from_direct_text(self):
        response = self.client.post(
            reverse("structure_create"),
            {
                "nom": "Ecole A",
                "type": "Ecole",
                "parent": "CEB de test",
                "province": "Yatenga",
                "commune": "Ouahigouya",
                "responsable": "Responsable test",
            },
        )

        self.assertRedirects(response, reverse("structure_list"))
        parent = Structure.objects.get(nom="CEB de test")
        structure = Structure.objects.get(nom="Ecole A")
        self.assertEqual(parent.type, Structure.Type.CEB)
        self.assertEqual(structure.type, Structure.Type.ECOLE)
        self.assertEqual(structure.parent, parent)

    def test_structure_form_rejects_unknown_type(self):
        form = StructureForm(data={"nom": "Structure X", "type": "Inconnu"})

        self.assertFalse(form.is_valid())
        self.assertIn("type", form.errors)

    def test_structure_form_suggests_existing_references(self):
        Structure.objects.create(
            nom="CEB suggestif",
            type=Structure.Type.CEB,
            responsable="Kaboré Mariam",
        )

        response = self.client.get(reverse("structure_create"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'list="dl-struct-parent"')
        self.assertContains(response, '<datalist id="dl-struct-parent">')
        self.assertContains(response, '<option value="CEB suggestif">')
        self.assertContains(response, '<option value="École">')
        self.assertContains(response, '<option value="Kaboré Mariam">')


class DashboardAccessTests(TestCase):
    def test_login_required_for_dashboard(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_authenticated_user_can_open_dashboard(self):
        structure = Structure.objects.create(
            nom="Magasin acces",
            type=Structure.Type.MAGASIN,
        )
        user = User.objects.create_user(username="auditeur", password="Secret@2026")
        user.profile_matiere.role = UserProfile.Role.AUDITEUR
        user.profile_matiere.structure = structure
        user.profile_matiere.save()
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_dashboard_does_not_expose_transit_indicator_or_filter(self):
        structure = Structure.objects.create(
            nom="Magasin tableau",
            type=Structure.Type.MAGASIN,
        )
        category = Category.objects.create(
            code="NF-TAB",
            nom="Categorie tableau",
            nature=Category.Nature.NON_FONGIBLE,
        )
        material = Material.objects.create(nom="Bien tableau", categorie=category)
        Asset.objects.create(
            materiel=material,
            code_matricule="TAB-TRANSIT-001",
            statut=Asset.Statut.EN_TRANSIT,
            structure_actuelle=structure,
        )
        user = User.objects.create_user(username="dashboard", password="Secret@2026")
        user.profile_matiere.role = UserProfile.Role.AUDITEUR
        user.profile_matiere.structure = structure
        user.profile_matiere.save()
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Materiels en transit")
        self.assertNotContains(response, "En transit")

    def test_dashboard_prioritized_fongible_materials_feed_need_and_distribution_charts(self):
        structure = Structure.objects.create(
            nom="Magasin graphique",
            type=Structure.Type.MAGASIN,
        )
        service = Structure.objects.create(
            nom="Ecole graphique",
            type=Structure.Type.ECOLE,
        )
        fongible = Category.objects.create(
            code="F-GRAPH",
            nom="Fongible graphique",
            nature=Category.Nature.FONGIBLE,
        )
        papier = Material.objects.create(
            nom="Rame de papier graphique",
            categorie=fongible,
            unite_mesure="Rame",
        )
        composition = Material.objects.create(
            nom="Feuilles de composition CEP graphique",
            categorie=fongible,
            unite_mesure="Paquet",
        )
        stylo = Material.objects.create(
            nom="Stylo bleu graphique",
            categorie=fongible,
            unite_mesure="Unite",
        )
        ordinateur = Material.objects.create(
            nom="Ordinateur graphique",
            categorie=fongible,
            unite_mesure="Unite",
        )
        StockMovement.objects.create(
            type=StockMovement.Type.ENTREE_MAGASIN,
            materiel=papier,
            quantite=Decimal("40"),
            destination=structure,
            date=date(2026, 7, 23),
            responsable="Gestionnaire test",
            is_applied=True,
        )
        StockMovement.objects.create(
            type=StockMovement.Type.AFFECTATION,
            materiel=composition,
            quantite=Decimal("8"),
            provenance=structure,
            destination=service,
            date=date(2026, 7, 23),
            responsable="Gestionnaire test",
            is_applied=True,
        )
        StockMovement.objects.create(
            type=StockMovement.Type.AFFECTATION,
            materiel=stylo,
            quantite=Decimal("12"),
            provenance=structure,
            destination=service,
            date=date(2026, 7, 23),
            responsable="Gestionnaire test",
            is_applied=True,
        )
        user = User.objects.create_user(
            username="graphique",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(user)

        initial = self.client.get(reverse("dashboard"), {"annee": "2026"})
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(
            [material.nom for material in initial.context["priority_materials"]],
            [papier.nom, composition.nom, stylo.nom],
        )
        self.assertNotIn(
            ordinateur.nom,
            [material.nom for material in initial.context["priority_materials"]],
        )

        post_data = {"besoin_annee": "2026"}
        for material in initial.context["priority_materials"]:
            post_data[f"besoin_{material.pk}"] = "100"
        post_response = self.client.post(reverse("dashboard"), post_data)
        self.assertRedirects(post_response, f"{reverse('dashboard')}?annee=2026")

        response = self.client.get(reverse("dashboard"), {"annee": "2026"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AnnualMaterialNeed.objects.filter(annee=2026).count(), 3)
        self.assertContains(response, "Besoins annuels / quantités reçues")
        self.assertContains(response, "Rame de papier")
        self.assertContains(response, "Feuilles de composition CEP")
        self.assertContains(response, "Stylo bleu")
        self.assertContains(response, "Répartition des Rame de papier par structure")
        self.assertContains(response, "Répartition des Feuilles de composition CEP par structure")
        self.assertContains(response, "Répartition des Stylo bleu par structure")
        self.assertNotContains(response, "Ordinateur graphique")
        self.assertContains(response, "Ecole graphique")
        self.assertContains(response, "40")
        self.assertContains(response, "8")
        self.assertContains(response, "12")

    def test_dashboard_hides_removed_detail_sections(self):
        structure = Structure.objects.create(
            nom="Magasin simplifie",
            type=Structure.Type.MAGASIN,
        )
        user = User.objects.create_user(username="simplifie", password="Secret@2026")
        user.profile_matiere.role = UserProfile.Role.AUDITEUR
        user.profile_matiere.structure = structure
        user.profile_matiere.save()
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Biens non fongibles")
        self.assertNotContains(response, "Articles fongibles")
        self.assertNotContains(response, "Biens / produits affectes")
        self.assertNotContains(response, "Biens / produits affectés")
        self.assertNotContains(response, "Stock fongible disponible")
        self.assertNotContains(response, "Répartition produits fongibles / non fongibles")
        self.assertNotContains(response, "Stocks par categorie")
        self.assertNotContains(response, "Materiels par DPEPPNF")
        self.assertNotContains(response, "Biens non affectes")
        self.assertNotContains(response, "Reforme / hors usage")
        self.assertNotContains(response, "Patrimoine par etat")
        self.assertNotContains(response, "condition-chart")
        self.assertNotContains(response, "dashboard-data")


class TransitRemovalTests(TestCase):
    def setUp(self):
        self.magasin = Structure.objects.create(
            nom="Magasin transit",
            type=Structure.Type.MAGASIN,
        )
        self.service = Structure.objects.create(
            nom="Service transit",
            type=Structure.Type.SERVICE,
        )
        self.category = Category.objects.create(
            code="NF-TR",
            nom="Non fongible transit",
            nature=Category.Nature.NON_FONGIBLE,
        )
        self.material = Material.objects.create(
            nom="Ordinateur transit",
            categorie=self.category,
        )
        self.asset = Asset.objects.create(
            materiel=self.material,
            code_matricule="TRANSIT-001",
            statut=Asset.Statut.EN_STOCK,
            structure_actuelle=self.magasin,
        )
        self.user = User.objects.create_user(
            username="gestionnaire_transit",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_forms_do_not_offer_transit_choices(self):
        asset_statuses = [value for value, _ in AssetForm().fields["statut"].choices]
        movement_types = [value for value, _ in StockMovementForm().fields["type"].choices]

        self.assertNotIn(Asset.Statut.EN_TRANSIT, asset_statuses)
        self.assertNotIn(StockMovement.Type.TRANSIT, movement_types)
        self.assertNotIn(StockMovement.Type.CONFIRMATION, movement_types)

    def test_movement_list_hides_legacy_transit_records(self):
        StockMovement.objects.create(
            type=StockMovement.Type.TRANSIT,
            bien=self.asset,
            quantite=Decimal("1"),
            provenance=self.magasin,
            destination=self.service,
            responsable="Gestionnaire test",
            statut=StockMovement.Statut.EN_TRANSIT,
        )

        response = self.client.get(reverse("movement_list"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Reception en transit")
        self.assertNotContains(response, "En transit")


class MovementDisplayTests(TestCase):
    def test_movement_list_displays_asset_material_name_without_inventory_code(self):
        magasin = Structure.objects.create(
            nom="Magasin regional DREPPNF Yaadga",
            type=Structure.Type.MAGASIN,
        )
        category = Category.objects.create(
            code="NF-MOTO",
            nom="Materiel roulant",
            nature=Category.Nature.NON_FONGIBLE,
        )
        material = Material.objects.create(
            nom="Moto de service",
            categorie=category,
        )
        asset = Asset.objects.create(
            materiel=material,
            code_matricule="DEMO-MOTO-2026-001",
            statut=Asset.Statut.EN_STOCK,
            structure_actuelle=magasin,
        )
        movement = StockMovement.objects.create(
            type=StockMovement.Type.HORS_USAGE,
            bien=asset,
            quantite=Decimal("1"),
            provenance=magasin,
            destination=magasin,
            responsable="Gestionnaire test",
        )
        user = User.objects.create_user(
            username="gestionnaire_mouvement",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(user)

        response = self.client.get(reverse("movement_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Moto de service")
        self.assertNotContains(response, "DEMO-MOTO-2026-001")
        self.assertEqual(movement.libelle_materiel, "Moto de service")
        self.assertEqual(str(movement), "Mise hors usage - Moto de service")


class MovementFormDirectInputTests(TestCase):
    def setUp(self):
        self.magasin = Structure.objects.create(
            nom="Magasin mouvement",
            type=Structure.Type.MAGASIN,
        )
        self.service = Structure.objects.create(
            nom="Service mouvement",
            type=Structure.Type.SERVICE,
        )
        self.fongible = Category.objects.create(
            code="F-MVT",
            nom="Fongible mouvement",
            nature=Category.Nature.FONGIBLE,
        )
        self.non_fongible = Category.objects.create(
            code="NF-MVT",
            nom="Non fongible mouvement",
            nature=Category.Nature.NON_FONGIBLE,
        )
        self.material = Material.objects.create(
            nom="Stylo mouvement",
            categorie=self.fongible,
        )
        self.asset_material = Material.objects.create(
            nom="Ordinateur mouvement",
            categorie=self.non_fongible,
        )
        self.stock = StockItem.objects.create(
            materiel=self.material,
            quantite_disponible=Decimal("8"),
            emplacement=self.magasin,
        )
        self.asset = Asset.objects.create(
            materiel=self.asset_material,
            code_matricule="MVT-NF-001",
            immatriculation="11AA4502 BF",
            statut=Asset.Statut.EN_STOCK,
            structure_actuelle=self.magasin,
        )
        self.user = User.objects.create_user(
            username="gestionnaire_form_mouvement",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_movement_form_uses_direct_inputs_for_linked_fields(self):
        response = self.client.get(
            reverse("movement_create"),
            {
                "materiel": self.material.pk,
                "bien": self.asset.pk,
                "provenance": self.magasin.pk,
                "destination": self.service.pk,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<select name="materiel"')
        self.assertNotContains(response, '<select name="bien"')
        self.assertNotContains(response, '<select name="provenance"')
        self.assertNotContains(response, '<select name="destination"')
        self.assertContains(response, 'value="Stylo mouvement"')
        self.assertContains(response, 'value="Ordinateur mouvement"')
        self.assertContains(response, 'value="Magasin mouvement"')
        self.assertContains(response, 'value="Service mouvement"')

    def test_movement_form_saves_fongible_movement_from_direct_text(self):
        response = self.client.post(
            reverse("movement_create"),
            {
                "date": "2026-07-23",
                "type": StockMovement.Type.SORTIE_MAGASIN,
                "materiel": "Stylo mouvement",
                "quantite": "3",
                "provenance": "Magasin mouvement",
                "destination": "Service mouvement",
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("movement_list"))
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantite_disponible, Decimal("5.00"))

    def test_movement_form_saves_asset_movement_from_direct_text(self):
        response = self.client.post(
            reverse("movement_create"),
            {
                "date": "2026-07-23",
                "type": StockMovement.Type.AFFECTATION,
                "bien": "11AA4502 BF",
                "quantite": "1",
                "provenance": "Magasin mouvement",
                "destination": "Service mouvement",
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("movement_list"))
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.statut, Asset.Statut.AFFECTE)
        self.assertEqual(self.asset.structure_actuelle, self.service)

    def test_movement_form_rejects_unknown_structure(self):
        form = StockMovementForm(
            data={
                "date": "2026-07-23",
                "type": StockMovement.Type.SORTIE_MAGASIN,
                "materiel": "Stylo mouvement",
                "quantite": "1",
                "provenance": "Magasin mouvement",
                "destination": "Structure jamais créée",
                "responsable": "Gestionnaire test",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("destination", form.errors)
        self.assertFalse(
            Structure.all_objects.filter(nom="Structure jamais créée").exists()
        )

    def test_movement_form_suggests_existing_references(self):
        response = self.client.get(reverse("movement_create"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'list="dl-mv-materiel"')
        self.assertContains(response, 'list="dl-mv-bien"')
        self.assertContains(response, 'list="dl-mv-provenance"')
        self.assertContains(response, 'list="dl-mv-destination"')
        self.assertContains(response, '<datalist id="dl-mv-materiel">')
        self.assertContains(response, '<option value="Stylo mouvement">')
        self.assertContains(
            response, '<option value="MVT-NF-001 - Ordinateur mouvement">'
        )
        self.assertContains(response, '<option value="Magasin mouvement">')
        self.assertContains(response, '<option value="Service mouvement">')


@override_settings(
    MAX_UPLOAD_SIZE=1024,
    ALLOWED_UPLOAD_EXTENSIONS=["pdf", "png"],
)
class UploadValidatorTests(TestCase):
    def test_rejects_oversized_file(self):
        big_file = SimpleUploadedFile("scan.pdf", b"x" * 2048, content_type="application/pdf")
        with self.assertRaises(ValidationError):
            validate_upload(big_file)

    def test_rejects_disallowed_extension(self):
        script = SimpleUploadedFile("scan.exe", b"x", content_type="application/octet-stream")
        with self.assertRaises(ValidationError):
            validate_upload(script)

    def test_accepts_allowed_small_file(self):
        ok_file = SimpleUploadedFile("scan.pdf", b"x" * 10, content_type="application/pdf")
        validate_upload(ok_file)


class DashboardReceivedQuantityTests(TestCase):
    def test_reception_and_entry_movement_are_not_counted_twice(self):
        magasin = Structure.objects.create(nom="Magasin dedup", type=Structure.Type.MAGASIN)
        fongible = Category.objects.create(
            code="F-DEDUP", nom="Fongible dedup", nature=Category.Nature.FONGIBLE
        )
        papier = Material.objects.create(
            nom="Rame de papier dedup", categorie=fongible, unite_mesure="Rame"
        )
        StockMovement.objects.create(
            type=StockMovement.Type.ENTREE_MAGASIN,
            materiel=papier,
            quantite=Decimal("30"),
            destination=magasin,
            date=date(2026, 3, 1),
            responsable="Gestionnaire test",
            is_applied=True,
        )
        from .models import Reception

        Reception.objects.create(
            reference="REC-DEDUP-001",
            materiel=papier,
            quantite=Decimal("30"),
            structure_destination=magasin,
            responsable="Gestionnaire test",
            date=date(2026, 3, 1),
            statut=Reception.Statut.RECU,
        )
        user = User.objects.create_user(
            username="dedup", password="Secret@2026", is_superuser=True
        )
        self.client.force_login(user)

        response = self.client.get(reverse("dashboard"), {"annee": "2026"})

        self.assertEqual(response.status_code, 200)
        received = {
            row["key"]: row["received"] for row in response.context["annual_need_chart"]
        }
        self.assertEqual(received.get("rame_papier"), 30)


class QuickRegistrationTests(TestCase):
    def setUp(self):
        self.magasin = Structure.objects.create(
            nom="Magasin rapide",
            type=Structure.Type.MAGASIN,
        )
        self.service = Structure.objects.create(
            nom="Service beneficiaire",
            type=Structure.Type.SERVICE,
        )
        self.fongible = Category.objects.create(
            code="FON-RAP",
            nom="Fongible rapide",
            nature=Category.Nature.FONGIBLE,
        )
        self.non_fongible = Category.objects.create(
            code="NF-RAP",
            nom="Non fongible rapide",
            nature=Category.Nature.NON_FONGIBLE,
        )
        self.user = User.objects.create_user(
            username="gestionnaire_rapide",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_quick_register_initial_form_hides_other_fields_and_blank_choices(self):
        response = self.client.get(reverse("quick_register"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "---------")
        self.assertNotContains(response, "<select name=\"categorie\"")
        self.assertNotContains(response, "<select name=\"magasin\"")
        self.assertNotContains(response, "<select name=\"structure_destination\"")
        self.assertNotContains(response, "Nouvelle catégorie")
        self.assertNotContains(response, "Nouveau magasin")
        self.assertNotContains(response, "Nouvelle structure bénéficiaire")
        self.assertNotContains(response, "Type de la nouvelle structure")
        self.assertContains(response, 'name="date_enregistrement"')
        self.assertContains(response, "Immatriculation")

    def test_quick_register_fongible_creates_stock_entry(self):
        response = self.client.post(
            reverse("quick_register"),
            {
                "nature": Category.Nature.FONGIBLE,
                "date_enregistrement": "2026-07-23",
                "designation_materiel": "Craie blanche",
                "categorie": self.fongible.nom,
                "unite_mesure": "Boite",
                "seuil_minimal": "5",
                "quantite_initiale": "25",
                "magasin": self.magasin.nom,
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("stock_list"))
        stock = StockItem.objects.get(materiel__nom="Craie blanche")
        self.assertEqual(stock.quantite_disponible, Decimal("25.00"))
        movement = StockMovement.objects.get(
            materiel=stock.materiel,
            type=StockMovement.Type.ENTREE_MAGASIN,
            is_applied=True,
        )
        self.assertEqual(movement.date, date(2026, 7, 23))

    def test_quick_register_restores_inactive_fongible_stock(self):
        material = Material.objects.create(
            nom="Gomme rapide",
            categorie=self.fongible,
            unite_mesure="Unite",
        )
        stock = StockItem.objects.create(
            materiel=material,
            quantite_disponible=Decimal("99"),
            emplacement=self.magasin,
        )
        stock.delete()

        response = self.client.post(
            reverse("quick_register"),
            {
                "nature": Category.Nature.FONGIBLE,
                "designation_materiel": "Gomme rapide",
                "categorie": self.fongible.nom,
                "unite_mesure": "Unite",
                "seuil_minimal": "5",
                "quantite_initiale": "4",
                "magasin": self.magasin.nom,
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("stock_list"))
        restored_stock = StockItem.objects.get(materiel=material)
        self.assertEqual(StockItem.all_objects.filter(materiel=material).count(), 1)
        self.assertTrue(restored_stock.is_active)
        self.assertEqual(restored_stock.quantite_disponible, Decimal("4.00"))

    def test_quick_register_non_fongible_can_assign_asset(self):
        response = self.client.post(
            reverse("quick_register"),
            {
                "nature": Category.Nature.NON_FONGIBLE,
                "designation_materiel": "Ordinateur bureau",
                "categorie": self.non_fongible.nom,
                "unite_mesure": "Unite",
                "code_matricule": "UVBF-TEST-001",
                "etat": Asset.Etat.BON,
                "immatriculation": "11AA4502 BF",
                "action": "AFFECTER",
                "magasin": self.magasin.nom,
                "structure_destination": self.service.nom,
                "detenteur": "Agent test",
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("movement_list"))
        asset = Asset.objects.get(code_matricule="UVBF-TEST-001")
        self.assertEqual(asset.statut, Asset.Statut.AFFECTE)
        self.assertEqual(asset.structure_actuelle, self.service)
        self.assertEqual(asset.detenteur, "Agent test")
        self.assertEqual(asset.immatriculation, "11AA4502 BF")

        self.assertTrue(
            StockMovement.objects.filter(
                bien=asset,
                type=StockMovement.Type.AFFECTATION,
                destination=self.service,
                is_applied=True,
            ).exists()
        )

    def test_quick_register_non_fongible_stock_redirects_to_stock_list(self):
        response = self.client.post(
            reverse("quick_register"),
            {
                "nature": Category.Nature.NON_FONGIBLE,
                "designation_materiel": "Projecteur stock",
                "categorie": self.non_fongible.nom,
                "unite_mesure": "Unite",
                "code_matricule": "UVBF-STOCK-001",
                "etat": Asset.Etat.BON,
                "action": "STOCKER",
                "magasin": self.magasin.nom,
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("stock_list"))
        stock_page = self.client.get(reverse("stock_list"))
        self.assertContains(stock_page, "UVBF-STOCK-001")
        self.assertContains(stock_page, "Projecteur stock")

    def test_quick_register_fongible_can_assign_quantity(self):
        response = self.client.post(
            reverse("quick_register"),
            {
                "nature": Category.Nature.FONGIBLE,
                "designation_materiel": "RAM de papier",
                "categorie": self.fongible.nom,
                "unite_mesure": "Rame",
                "seuil_minimal": "5",
                "quantite_initiale": "12",
                "action": "AFFECTER",
                "magasin": self.magasin.nom,
                "structure_destination": self.service.nom,
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("movement_list"))
        stock = StockItem.objects.get(materiel__nom="RAM de papier")
        self.assertEqual(stock.quantite_disponible, Decimal("0.00"))
        self.assertTrue(
            StockMovement.objects.filter(
                materiel=stock.materiel,
                type=StockMovement.Type.ENTREE_MAGASIN,
                quantite=Decimal("12.00"),
                is_applied=True,
            ).exists()
        )
        self.assertTrue(
            StockMovement.objects.filter(
                materiel=stock.materiel,
                type=StockMovement.Type.AFFECTATION,
                destination=self.service,
                quantite=Decimal("12.00"),
                is_applied=True,
            ).exists()
        )
        dashboard = self.client.get(reverse("dashboard"))
        distribution = dashboard.context["distribution_sections"]
        self.assertTrue(
            any(
                section["material"] == stock.materiel
                and any(row["structure"] == self.service.nom and row["quantity"] == 12 for row in section["rows"])
                for section in distribution
            )
        )

    def test_quick_register_creates_typed_category(self):
        response = self.client.post(
            reverse("quick_register"),
            {
                "nature": Category.Nature.FONGIBLE,
                "designation_materiel": "Registre courrier",
                "categorie": "Documents administratifs",
                "unite_mesure": "Unite",
                "seuil_minimal": "3",
                "quantite_initiale": "10",
                "magasin": self.magasin.nom,
                "responsable": "Gestionnaire test",
            },
        )

        self.assertRedirects(response, reverse("stock_list"))
        category = Category.objects.get(nom="Documents administratifs")
        material = Material.objects.get(nom="Registre courrier")
        self.assertEqual(material.categorie, category)
        self.assertEqual(category.nature, Category.Nature.FONGIBLE)

    def test_quick_register_suggests_existing_references(self):
        Material.objects.create(
            nom="Ordinateur portable",
            categorie=self.fongible,
        )
        response = self.client.get(reverse("quick_register"))

        self.assertEqual(response.status_code, 200)
        # Les champs libres pointent vers des listes de suggestions.
        self.assertContains(response, 'list="dl-designation"')
        self.assertContains(response, 'list="dl-categorie-fongible"')
        self.assertContains(response, 'list="dl-magasin"')
        self.assertContains(response, 'list="dl-structure"')
        self.assertContains(response, 'list="dl-responsable"')
        # Les valeurs existantes sont proposees a l'utilisateur.
        self.assertContains(response, '<option value="Ordinateur portable">')
        self.assertContains(response, '<option value="Fongible rapide">')
        self.assertContains(response, '<option value="Non fongible rapide">')
        self.assertContains(response, '<option value="Magasin rapide">')
        self.assertContains(response, '<option value="Service beneficiaire">')


def build_xlsx(sheets):
    """Construit un classeur .xlsx en memoire : [(nom, lignes), ...]."""
    from io import BytesIO

    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets:
        worksheet = workbook.create_sheet(name)
        for row in rows:
            worksheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class ExcelImportTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(
            username="gestionnaire_excel",
            password="MotDePasse2026!",
        )
        profile = UserProfile.objects.get(user=self.manager)
        profile.role = UserProfile.Role.GESTIONNAIRE_REGIONAL
        profile.save()
        self.viewer = User.objects.create_user(
            username="lecteur_excel",
            password="MotDePasse2026!",
        )
        self.client.login(
            username="gestionnaire_excel", password="MotDePasse2026!"
        )

    def _upload(self, content, name="inventaire.xlsx"):
        return self.client.post(
            reverse("excel_import"),
            {
                "action": "upload",
                "fichier": SimpleUploadedFile(
                    name,
                    content,
                    content_type=(
                        "application/vnd.openxmlformats-officedocument"
                        ".spreadsheetml.sheet"
                    ),
                ),
            },
            follow=True,
        )

    def _sample_workbook(self):
        return build_xlsx(
            [
                (
                    "Structures",
                    [
                        [
                            "Nom",
                            "Type",
                            "Province",
                            "Commune",
                            "Responsable",
                        ],
                        [
                            "Magasin central de test",
                            "Magasin régional",
                            "Centre",
                            "Yaadga",
                            "M. Test",
                        ],
                    ],
                ),
                (
                    "Materiels",
                    [
                        [
                            "Nature",
                            "Désignation",
                            "Catégorie",
                            "Unité de mesure",
                            "Seuil minimal",
                            "Quantité",
                            "Magasin",
                            "Code matricule",
                            "État",
                            "Statut",
                            "Structure",
                        ],
                        [
                            "Fongible",
                            "Rame papier A4",
                            "Fournitures de bureau",
                            "Rame",
                            5,
                            20,
                            "Magasin central de test",
                            "",
                            "",
                            "",
                            "",
                        ],
                        [
                            "Non fongible",
                            "Chaise de bureau",
                            "Mobilier",
                            "",
                            "",
                            "",
                            "",
                            "NF-MOB-001",
                            "Bon état",
                            "En stock",
                            "Magasin central de test",
                        ],
                    ],
                ),
                (
                    "Mouvements",
                    [
                        [
                            "Date",
                            "Type",
                            "Désignation",
                            "Quantité",
                            "Provenance",
                            "Destination",
                            "Responsable",
                        ],
                        [
                            "01/12/2026",
                            "Sortie magasin",
                            "Rame papier A4",
                            3,
                            "Magasin central de test",
                            "Service comptabilité",
                            "M. Test",
                        ],
                    ],
                ),
            ]
        )

    def test_template_download(self):
        response = self.client.get(reverse("excel_import_template"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "spreadsheetml",
            response["Content-Type"],
        )
        self.assertTrue(response.content.startswith(b"PK"))

    def test_template_workbook_parses_without_error(self):
        from io import BytesIO

        from .excel_import import build_plan, template_file_bytes

        plan = build_plan(BytesIO(template_file_bytes()))
        self.assertEqual(plan["errors"], [])
        self.assertGreaterEqual(len(plan["rows"]), 5)

    def test_preview_then_confirm_creates_data(self):
        response = self._upload(self._sample_workbook())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Aperçu")
        plan = response.context["plan"]
        self.assertIsNotNone(plan)
        self.assertEqual(plan["errors"], [])
        # Magasin central + destination « Service comptabilité » du mouvement.
        self.assertEqual(plan["estimation"]["structures"], 2)
        self.assertEqual(plan["estimation"]["assets"], 1)
        self.assertEqual(plan["estimation"]["stock_entries"], 1)
        self.assertEqual(plan["estimation"]["movements"], 1)

        response = self.client.post(
            reverse("excel_import"), {"action": "confirm"}, follow=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Import terminé")

        structure = Structure.objects.get(nom="Magasin central de test")
        self.assertEqual(structure.type, Structure.Type.MAGASIN)

        material = Material.objects.get(nom="Rame papier A4")
        stock = material.stock
        # 20 importes moins la sortie de 3.
        self.assertEqual(stock.quantite_disponible, Decimal("17"))
        self.assertEqual(stock.emplacement, structure)

        asset = Asset.objects.get(code_matricule="NF-MOB-001")
        self.assertEqual(asset.materiel.nom, "Chaise de bureau")
        self.assertEqual(asset.etat, Asset.Etat.BON)
        self.assertEqual(asset.statut, Asset.Statut.EN_STOCK)

        sortie = StockMovement.objects.get(type=StockMovement.Type.SORTIE_MAGASIN)
        self.assertTrue(sortie.is_applied)

        self.assertNotIn("excel_import_plan", self.client.session)

    def test_invalid_rows_are_reported_and_skipped(self):
        content = build_xlsx(
            [
                (
                    "Materiels",
                    [
                        ["Nature", "Désignation", "Catégorie", "Quantité"],
                        ["Fongible", "", "Fournitures", 5],
                        ["Fongible", "Cahier test", "Fournitures", 12],
                        ["Fongible", "Stylo test", "Fournitures", "abc"],
                    ],
                ),
            ]
        )
        response = self._upload(content)
        plan = response.context["plan"]
        self.assertEqual(len(plan["rows"]), 1)
        self.assertEqual(len(plan["errors"]), 2)

        response = self.client.post(
            reverse("excel_import"), {"action": "confirm"}, follow=True
        )
        self.assertContains(response, "Import terminé")
        self.assertEqual(Material.objects.filter(nom="Cahier test").count(), 1)
        self.assertFalse(Material.objects.filter(nom="Stylo test").exists())

    def test_reimport_does_not_double_stock_nor_assets(self):
        self._upload(self._sample_workbook())
        self.client.post(reverse("excel_import"), {"action": "confirm"})

        response = self._upload(self._sample_workbook())
        plan = response.context["plan"]
        self.assertEqual(plan["estimation"]["stock_skipped"], 1)
        self.assertEqual(plan["estimation"]["assets"], 0)

        response = self.client.post(
            reverse("excel_import"), {"action": "confirm"}, follow=True
        )
        self.assertContains(response, "Import terminé")

        material = Material.objects.get(nom="Rame papier A4")
        # Le stock n'est pas recompte : toujours 17 (20 - 3).
        self.assertEqual(material.stock.quantite_disponible, Decimal("17"))
        self.assertEqual(
            Asset.objects.filter(code_matricule="NF-MOB-001").count(), 1
        )

    def test_missing_designation_blocks_movement_but_not_import(self):
        content = build_xlsx(
            [
                (
                    "Materiels",
                    [
                        ["Nature", "Désignation", "Catégorie", "Quantité"],
                        ["Fongible", "Article fantome", "Fournitures", 4],
                    ],
                ),
                (
                    "Mouvements",
                    [
                        ["Date", "Type", "Désignation", "Quantité"],
                        [
                            "01/12/2026",
                            "Sortie magasin",
                            "Article inconnu",
                            1,
                        ],
                    ],
                ),
            ]
        )
        response = self._upload(content)
        plan = response.context["plan"]
        self.assertEqual(len(plan["rows"]), 1)
        self.assertEqual(len(plan["errors"]), 1)
        self.assertIn("introuvable", plan["errors"][0]["message"])

        response = self.client.post(
            reverse("excel_import"), {"action": "confirm"}, follow=True
        )
        self.assertContains(response, "Import terminé")
        self.assertFalse(
            StockMovement.objects.filter(
                type=StockMovement.Type.SORTIE_MAGASIN
            ).exists()
        )

    def test_manager_only_access(self):
        self.client.logout()
        self.client.login(
            username="lecteur_excel", password="MotDePasse2026!"
        )
        response = self.client.get(reverse("excel_import"))
        self.assertEqual(response.status_code, 403)
        response = self.client.get(reverse("excel_import_template"))
        self.assertEqual(response.status_code, 403)


class FormSuggestionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="gestionnaire_suggestions",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)
        self.fongible = Category.objects.create(
            code="F-SUG",
            nom="Fongible suggestion",
            nature=Category.Nature.FONGIBLE,
        )
        self.non_fongible = Category.objects.create(
            code="NF-SUG",
            nom="Non fongible suggestion",
            nature=Category.Nature.NON_FONGIBLE,
        )
        self.asset = Asset.objects.create(
            materiel=Material.objects.create(
                nom="Bureau suggestion",
                categorie=self.non_fongible,
            ),
            code_matricule="SUG-NF-001",
            detenteur="Traoré Salif",
            statut=Asset.Statut.EN_STOCK,
        )
        Reception.objects.create(
            reference="REC-SUG-1",
            materiel=Material.objects.create(
                nom="Papier suggestion",
                categorie=self.fongible,
            ),
            structure_destination=Structure.objects.create(
                nom="Magasin suggestion",
                type=Structure.Type.MAGASIN,
            ),
            fournisseur="Fournisseur Yango",
            responsable="Ouedraogo Awa",
        )

    def test_asset_form_suggests_detenteurs(self):
        response = self.client.get(reverse("asset_create"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'list="dl-asset-detenteur"')
        self.assertContains(response, '<option value="Traoré Salif">')

    def test_reception_form_suggests_fournisseurs_and_responsables(self):
        response = self.client.get(reverse("reception_create"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'list="dl-recept-fournisseur"')
        self.assertContains(response, '<option value="Fournisseur Yango">')
        self.assertContains(response, '<option value="Ouedraogo Awa">')


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="test_media_"))
class DocumentAttachmentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="gestionnaire_document",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)
        fongible = Category.objects.create(
            code="F-DOC",
            nom="Fongible document",
            nature=Category.Nature.FONGIBLE,
        )
        self.material = Material.objects.create(
            nom="Papier document",
            categorie=fongible,
        )
        self.movement = StockMovement.objects.create(
            date=date(2026, 7, 23),
            type=StockMovement.Type.ENTREE_MAGASIN,
            materiel=self.material,
            quantite=Decimal("5"),
            responsable="Document test",
            document=SimpleUploadedFile(
                "bon-livraison.pdf",
                b"%PDF-1.4 test",
                content_type="application/pdf",
            ),
        )
        self.reception = Reception.objects.create(
            reference="REC-DOC-1",
            materiel=self.material,
            structure_destination=Structure.objects.create(
                nom="Magasin document",
                type=Structure.Type.MAGASIN,
            ),
            responsable="Document test",
            justificatif=SimpleUploadedFile(
                "facture.pdf",
                b"%PDF-1.4 facture",
                content_type="application/pdf",
            ),
        )

    def test_movement_document_requires_authentication(self):
        self.client.logout()

        response = self.client.get(
            reverse("movement_document", args=[self.movement.pk])
        )

        self.assertEqual(response.status_code, 302)

    def test_movement_document_is_served_inline(self):
        response = self.client.get(
            reverse("movement_document", args=[self.movement.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("inline", response.get("Content-Disposition", ""))
        self.assertIn("application/pdf", response.get("Content-Type", ""))

    def test_movement_without_document_returns_404(self):
        movement = StockMovement.objects.create(
            date=date(2026, 7, 23),
            type=StockMovement.Type.ENTREE_MAGASIN,
            materiel=self.material,
            quantite=Decimal("1"),
            responsable="Document test",
        )

        response = self.client.get(
            reverse("movement_document", args=[movement.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_reception_document_is_served_inline(self):
        response = self.client.get(
            reverse("reception_document", args=[self.reception.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("inline", response.get("Content-Disposition", ""))
        self.assertIn("application/pdf", response.get("Content-Type", ""))

    def test_movement_list_shows_document_link(self):
        response = self.client.get(reverse("movement_list"))

        self.assertContains(
            response, reverse("movement_document", args=[self.movement.pk])
        )


class MovementConfirmTests(TestCase):
    def setUp(self):
        self.validator = User.objects.create_user(
            username="validateur_mouvement",
            password="Secret@2026",
            is_superuser=True,
        )
        non_fongible = Category.objects.create(
            code="NF-CNF",
            nom="Non fongible confirmation",
            nature=Category.Nature.NON_FONGIBLE,
        )
        self.asset = Asset.objects.create(
            materiel=Material.objects.create(
                nom="Ordinateur confirmation",
                categorie=non_fongible,
            ),
            code_matricule="CNF-001",
            statut=Asset.Statut.AFFECTE,
        )
        self.service = Structure.objects.create(
            nom="Service destination confirmation",
            type=Structure.Type.SERVICE,
        )
        self.movement = StockMovement.objects.create(
            date=date(2026, 7, 23),
            type=StockMovement.Type.AFFECTATION,
            bien=self.asset,
            quantite=Decimal("1"),
            destination=self.service,
            responsable="Confirm test",
            created_by=self.validator,
        )
        self.client.force_login(self.validator)

    def test_confirm_button_visible_for_validator(self):
        response = self.client.get(reverse("movement_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, reverse("movement_confirm", args=[self.movement.pk])
        )

    def test_confirm_marks_movement_and_asset_received(self):
        response = self.client.post(
            reverse("movement_confirm", args=[self.movement.pk])
        )

        self.assertRedirects(response, reverse("movement_list"))
        self.movement.refresh_from_db()
        self.asset.refresh_from_db()
        self.assertEqual(self.movement.statut, StockMovement.Statut.CONFIRME)
        self.assertEqual(self.asset.statut, Asset.Statut.RECU)
        self.assertEqual(self.asset.structure_actuelle, self.service)

    def test_confirm_button_hidden_once_confirmed(self):
        self.client.post(reverse("movement_confirm", args=[self.movement.pk]))

        response = self.client.get(reverse("movement_list"))

        self.assertNotContains(
            response, reverse("movement_confirm", args=[self.movement.pk])
        )

    def test_non_validator_cannot_confirm_and_sees_no_button(self):
        auditor = User.objects.create_user(
            username="audit_confirmation",
            password="Secret@2026",
        )
        self.client.force_login(auditor)

        list_response = self.client.get(reverse("movement_list"))
        self.assertEqual(list_response.status_code, 200)
        self.assertNotContains(
            list_response, reverse("movement_confirm", args=[self.movement.pk])
        )

        post_response = self.client.post(
            reverse("movement_confirm", args=[self.movement.pk])
        )
        self.assertEqual(post_response.status_code, 403)
        self.movement.refresh_from_db()
        self.assertEqual(self.movement.statut, StockMovement.Statut.ENREGISTRE)


class BackButtonTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="gestionnaire_retour",
            password="Secret@2026",
            is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_list_pages_link_back_to_dashboard(self):
        list_names = (
            "structure_list",
            "category_list",
            "material_list",
            "stock_list",
            "asset_list",
            "reception_list",
            "movement_list",
            "audit_list",
        )
        expected = (
            'href="/" class="btn btn-ghost btn-small back-btn">← Retour'
        )
        for name in list_names:
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, expected)

    def test_form_pages_link_back_to_their_list(self):
        cases = (
            ("structure_create", "structure_list"),
            ("category_create", "category_list"),
            ("material_create", "material_list"),
            ("stock_create", "stock_list"),
            ("asset_create", "asset_list"),
            ("reception_create", "reception_list"),
            ("movement_create", "movement_list"),
        )
        for form_name, list_name in cases:
            with self.subTest(page=form_name):
                response = self.client.get(reverse(form_name))
                self.assertEqual(response.status_code, 200)
                expected = (
                    f'href="{reverse(list_name)}" '
                    'class="btn btn-ghost btn-small back-btn">← Retour'
                )
                self.assertContains(response, expected)

    def test_dashboard_and_login_have_no_back_button(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "← Retour")

        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "← Retour")


class UserAccountTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="super_comptes",
            password="Secret@2026",
            is_superuser=True,
        )
        self.structure = Structure.objects.create(
            nom="Service comptes test",
            type=Structure.Type.SERVICE,
        )
        self.client.force_login(self.admin)

    def test_list_and_create_require_superuser(self):
        plain = User.objects.create_user(
            username="simple_comptes", password="Secret@2026"
        )
        self.client.force_login(plain)

        self.assertEqual(self.client.get(reverse("user_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("user_create")).status_code, 403)

    def test_superuser_sees_comptes_link_but_others_do_not(self):
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, reverse("user_list"))

        plain = User.objects.create_user(
            username="sans_lien_comptes", password="Secret@2026"
        )
        self.client.force_login(plain)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse("user_list"))

    def test_create_account_sets_role_structure_and_password(self):
        response = self.client.post(
            reverse("user_create"),
            {
                "username": "kabore.j",
                "first_name": "Jean",
                "last_name": "Kaboré",
                "role": UserProfile.Role.CHEF_SERVICE,
                "structure": self.structure.nom,
                "telephone": "70000001",
                "password1": "MotDePasse2026!",
                "password2": "MotDePasse2026!",
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("user_list"))
        user = User.objects.get(username="kabore.j")
        self.assertTrue(user.check_password("MotDePasse2026!"))
        self.assertTrue(user.is_active)
        self.assertEqual(user.first_name, "Jean")
        profile = user.profile_matiere
        self.assertEqual(profile.role, UserProfile.Role.CHEF_SERVICE)
        self.assertEqual(profile.structure, self.structure)
        self.assertEqual(profile.telephone, "70000001")

    def test_create_rejects_duplicate_username_and_password_mismatch(self):
        User.objects.create_user(username="existant", password="Secret@2026")

        response = self.client.post(
            reverse("user_create"),
            {
                "username": "existant",
                "role": UserProfile.Role.AUDITEUR,
                "structure": "",
                "password1": "PremierMot2026",
                "password2": "SecondMot2026!",
            },
        )

        self.assertEqual(response.status_code, 200)
        errors = response.context["form"].errors
        self.assertIn("username", errors)
        self.assertIn("password2", errors)
        self.assertEqual(User.objects.filter(username="existant").count(), 1)

    def test_create_rejects_unknown_structure(self):
        response = self.client.post(
            reverse("user_create"),
            {
                "username": "inconnu.s",
                "role": UserProfile.Role.AUDITEUR,
                "structure": "Structure fantôme",
                "password1": "MotDePasse2026!",
                "password2": "MotDePasse2026!",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("structure", response.context["form"].errors)
        self.assertFalse(User.objects.filter(username="inconnu.s").exists())

    def test_edit_without_password_keeps_existing_password(self):
        target = User.objects.create_user(
            username="editables", password="AncienMot2026"
        )

        response = self.client.post(
            reverse("user_update", args=[target.pk]),
            {
                "username": "editables",
                "first_name": "",
                "last_name": "",
                "role": UserProfile.Role.GESTIONNAIRE_PROVINCIAL,
                "structure": "",
                "telephone": "70000002",
                "password1": "",
                "password2": "",
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("user_list"))
        target.refresh_from_db()
        self.assertTrue(target.check_password("AncienMot2026"))
        self.assertEqual(
            target.profile_matiere.role,
            UserProfile.Role.GESTIONNAIRE_PROVINCIAL,
        )
        self.assertEqual(target.profile_matiere.telephone, "70000002")

    def test_deactivated_account_cannot_authenticate(self):
        target = User.objects.create_user(
            username="desactive", password="Secret@2026"
        )

        self.client.post(
            reverse("user_update", args=[target.pk]),
            {
                "username": "desactive",
                "role": UserProfile.Role.AUDITEUR,
                "structure": "",
                "telephone": "",
                "password1": "",
                "password2": "",
            },
        )

        from django.contrib.auth import authenticate

        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertFalse(
            authenticate(username="desactive", password="Secret@2026")
        )

    def test_account_pages_have_back_button(self):
        response = self.client.get(reverse("user_list"))
        self.assertContains(
            response,
            'href="/" class="btn btn-ghost btn-small back-btn">← Retour',
        )

        response = self.client.get(reverse("user_create"))
        self.assertContains(
            response,
            f'href="{reverse("user_list")}" '
            'class="btn btn-ghost btn-small back-btn">← Retour',
        )
