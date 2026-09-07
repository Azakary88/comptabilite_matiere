from django.core.management.base import BaseCommand
from django.db import transaction

from materiel.models import Asset, Category, Material, Reception, StockMovement, Structure, SubCategory


def clean_label(value):
    if not value:
        return value
    replacements = {
        " demo": "",
        " Demo": "",
        "DEMO ": "",
        "Demo ": "",
        "demo ": "",
    }
    cleaned = value
    for source, target in replacements.items():
        cleaned = cleaned.replace(source, target)
    return " ".join(cleaned.split())


class Command(BaseCommand):
    help = "Nettoie les anciens libelles d'essai visibles dans l'application."

    @transaction.atomic
    def handle(self, *args, **options):
        updated = 0
        for model, fields in [
            (Category, ["nom", "description"]),
            (SubCategory, ["nom"]),
            (Material, ["nom", "description"]),
            (Structure, ["nom", "responsable"]),
            (Asset, ["type_modele", "detenteur", "observation"]),
            (Reception, ["fournisseur", "responsable", "observation"]),
            (StockMovement, ["responsable", "observation"]),
        ]:
            for obj in model.all_objects.all() if hasattr(model, "all_objects") else model.objects.all():
                changed_fields = []
                for field in fields:
                    old_value = getattr(obj, field)
                    new_value = clean_label(old_value)
                    if new_value != old_value:
                        setattr(obj, field, new_value)
                        changed_fields.append(field)
                if changed_fields:
                    if hasattr(obj, "updated_at"):
                        changed_fields.append("updated_at")
                    obj.save(update_fields=changed_fields)
                    updated += 1
        self.stdout.write(self.style.SUCCESS(f"{updated} libelle(s) nettoye(s)."))
