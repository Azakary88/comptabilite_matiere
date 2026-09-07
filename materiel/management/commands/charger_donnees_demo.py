from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from materiel.models import (
    Asset,
    Category,
    Material,
    Reception,
    StockItem,
    StockMovement,
    Structure,
    SubCategory,
    UserProfile,
)


class Command(BaseCommand):
    help = "Charge un jeu de donnees fictif, sans importer l'inventaire Excel."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Autorise l'exécution même lorsque DJANGO_DEBUG est désactivé.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "charger_donnees_demo crée des comptes de démonstration avec des mots "
                "de passe connus (dont un super-utilisateur). Refusé hors mode DEBUG. "
                "Relancez avec --force si c'est réellement voulu."
            )
        create_superuser = settings.DEBUG
        magasin, _ = Structure.objects.get_or_create(
            nom="Magasin regional DREPPNF Yaadga",
            defaults={
                "type": Structure.Type.MAGASIN,
                "province": "Yaadga",
                "responsable": "Gestionnaire",
            },
        )
        service_finances, _ = Structure.objects.get_or_create(
            nom="Service ressources financieres et materielles",
            defaults={"type": Structure.Type.SERVICE, "parent": magasin},
        )
        dpe_loroum, _ = Structure.objects.get_or_create(
            nom="DPEPPNF Loroum",
            defaults={"type": Structure.Type.DPEPPNF, "province": "Loroum"},
        )
        ceb, _ = Structure.objects.get_or_create(
            nom="CEB Ouahigouya",
            defaults={"type": Structure.Type.CEB, "parent": dpe_loroum},
        )
        ecole, _ = Structure.objects.get_or_create(
            nom="Ecole A",
            defaults={"type": Structure.Type.ECOLE, "parent": ceb},
        )

        fournitures, _ = Category.objects.get_or_create(
            code="FON-FOUR",
            defaults={
                "nom": "Fournitures de bureau",
                "nature": Category.Nature.FONGIBLE,
            },
        )
        entretien, _ = Category.objects.get_or_create(
            code="FON-ENT",
            defaults={
                "nom": "Produits d'entretien",
                "nature": Category.Nature.FONGIBLE,
            },
        )
        informatique, _ = Category.objects.get_or_create(
            code="NF-INF",
            defaults={
                "nom": "Materiel informatique",
                "nature": Category.Nature.NON_FONGIBLE,
            },
        )
        mobilier, _ = Category.objects.get_or_create(
            code="NF-MOB",
            defaults={"nom": "Mobilier", "nature": Category.Nature.NON_FONGIBLE},
        )
        roulant, _ = Category.objects.get_or_create(
            code="NF-ROUL",
            defaults={
                "nom": "Materiel roulant",
                "nature": Category.Nature.NON_FONGIBLE,
            },
        )

        stylo_sub, _ = SubCategory.objects.get_or_create(
            categorie=fournitures,
            nom="Petites fournitures",
            defaults={"code": "PF"},
        )
        consommable_sub, _ = SubCategory.objects.get_or_create(
            categorie=entretien,
            nom="Consommables entretien",
            defaults={"code": "ENT"},
        )
        ordinateur_sub, _ = SubCategory.objects.get_or_create(
            categorie=informatique,
            nom="Ordinateurs",
            defaults={"code": "ORD"},
        )

        stylo, _ = Material.objects.get_or_create(
            nom="Stylo bleu",
            categorie=fournitures,
            defaults={
                "sous_categorie": stylo_sub,
                "unite_mesure": "Boite",
                "seuil_minimal": Decimal("20"),
            },
        )
        papier, _ = Material.objects.get_or_create(
            nom="Papier rame A4",
            categorie=fournitures,
            defaults={
                "sous_categorie": stylo_sub,
                "unite_mesure": "Rame",
                "seuil_minimal": Decimal("15"),
            },
        )
        savon, _ = Material.objects.get_or_create(
            nom="Savon liquide",
            categorie=entretien,
            defaults={
                "sous_categorie": consommable_sub,
                "unite_mesure": "Bidon",
                "seuil_minimal": Decimal("5"),
            },
        )
        ordinateur, _ = Material.objects.get_or_create(
            nom="Ordinateur portable",
            categorie=informatique,
            defaults={"sous_categorie": ordinateur_sub, "unite_mesure": "Unite"},
        )
        chaise, _ = Material.objects.get_or_create(
            nom="Chaise visiteur",
            categorie=mobilier,
            defaults={"unite_mesure": "Unite"},
        )
        moto, _ = Material.objects.get_or_create(
            nom="Moto de service",
            categorie=roulant,
            defaults={"unite_mesure": "Unite"},
        )

        StockItem.objects.update_or_create(
            materiel=stylo,
            defaults={"quantite_disponible": Decimal("120"), "emplacement": magasin},
        )
        StockItem.objects.update_or_create(
            materiel=papier,
            defaults={"quantite_disponible": Decimal("12"), "emplacement": magasin},
        )
        StockItem.objects.update_or_create(
            materiel=savon,
            defaults={"quantite_disponible": Decimal("8"), "emplacement": magasin},
        )

        laptop, _ = Asset.objects.get_or_create(
            code_matricule="DEMO-ORD-2026-001",
            defaults={
                "materiel": ordinateur,
                "type_modele": "Modele pedagogique",
                "numero_serie": "SN-DEMO-001",
                "date_acquisition": timezone.localdate(),
                "etat": Asset.Etat.BON,
                "statut": Asset.Statut.AFFECTE,
                "structure_actuelle": service_finances,
                "detenteur": "Agent",
            },
        )
        laptop.materiel = ordinateur
        laptop.statut = Asset.Statut.AFFECTE
        laptop.structure_actuelle = service_finances
        laptop.detenteur = laptop.detenteur or "Agent"
        laptop.save(update_fields=["materiel", "statut", "structure_actuelle", "detenteur", "updated_at"])
        Asset.objects.get_or_create(
            code_matricule="DEMO-CHA-2026-001",
            defaults={
                "materiel": chaise,
                "type_modele": "Chaise metal",
                "etat": Asset.Etat.PASSABLE,
                "statut": Asset.Statut.EN_STOCK,
                "structure_actuelle": magasin,
            },
        )
        moto_asset, _ = Asset.objects.get_or_create(
            code_matricule="DEMO-MOTO-2026-001",
            defaults={
                "materiel": moto,
                "type_modele": "Moto administrative",
                "numero_serie": "MOTO-DEMO-001",
                "etat": Asset.Etat.MAUVAIS,
                "statut": Asset.Statut.PROPOSE_REFORME,
                "structure_actuelle": magasin,
            },
        )

        Reception.objects.get_or_create(
            reference="REC-DEMO-2026-001",
            defaults={
                "materiel": papier,
                "quantite": Decimal("20"),
                "structure_destination": magasin,
                "responsable": "Gestionnaire",
                "fournisseur": "Fournisseur",
                "observation": "Reception fictive pour essai.",
            },
        )

        movement, created = StockMovement.objects.get_or_create(
            type=StockMovement.Type.SORTIE_MAGASIN,
            materiel=stylo,
            date=timezone.localdate(),
            responsable="Gestionnaire",
            defaults={
                "quantite": Decimal("10"),
                "provenance": magasin,
                "destination": service_finances,
                "observation": "Sortie vers un service interne.",
            },
        )
        if created:
            movement.apply()

        StockMovement.all_objects.filter(type=StockMovement.Type.TRANSIT).update(
            statut=StockMovement.Statut.ANNULE,
            is_active=False,
        )
        StockMovement.all_objects.filter(statut=StockMovement.Statut.EN_TRANSIT).update(
            statut=StockMovement.Statut.ANNULE,
            is_active=False,
        )

        reform, created = StockMovement.objects.get_or_create(
            type=StockMovement.Type.HORS_USAGE,
            bien=moto_asset,
            date=timezone.localdate(),
            responsable="Gestionnaire",
            defaults={
                "quantite": Decimal("1"),
                "provenance": magasin,
                "destination": magasin,
                "observation": "Bien a examiner pour reforme.",
            },
        )
        if created:
            reform.apply()

        users = [
            (
                "admin",
                "Admin@2026!",
                UserProfile.Role.GESTIONNAIRE_REGIONAL,
                magasin,
                True,
            ),
            (
                "gestionnaire",
                "Gestionnaire@2026!",
                UserProfile.Role.GESTIONNAIRE_REGIONAL,
                magasin,
                False,
            ),
            (
                "directeur",
                "Directeur@2026!",
                UserProfile.Role.DIRECTEUR_REGIONAL,
                magasin,
                False,
            ),
            (
                "province",
                "Province@2026!",
                UserProfile.Role.GESTIONNAIRE_PROVINCIAL,
                dpe_loroum,
                False,
            ),
            (
                "auditeur",
                "Auditeur@2026!",
                UserProfile.Role.AUDITEUR,
                magasin,
                False,
            ),
        ]
        for username, password, role, structure, is_superuser in users:
            grant_superuser = is_superuser and create_superuser
            user, created = User.objects.get_or_create(username=username)
            if created:
                user.set_password(password)
            user.is_staff = grant_superuser
            user.is_superuser = grant_superuser
            user.save()
            profile = user.profile_matiere
            profile.role = role
            profile.structure = structure
            profile.save()

        self.stdout.write(
            self.style.SUCCESS(
                "Donnees fictives creees. Identifiants: admin/Admin@2026!, gestionnaire/Gestionnaire@2026!."
            )
        )
