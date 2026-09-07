from datetime import datetime
from pathlib import Path
import shutil

from django.conf import settings
from django.core.management import BaseCommand, call_command


class Command(BaseCommand):
    help = "Cree une sauvegarde locale de la base et un export JSON des donnees."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            default="backups",
            help="Dossier de sortie des sauvegardes.",
        )

    def handle(self, *args, **options):
        output_dir = Path(options["output"]).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")

        database = settings.DATABASES["default"]
        copied_db = None
        if database["ENGINE"].endswith("sqlite3"):
            source = Path(database["NAME"])
            if source.exists():
                copied_db = output_dir / f"db-{timestamp}.sqlite3"
                shutil.copy2(source, copied_db)

        export_file = output_dir / f"donnees-{timestamp}.json"
        with export_file.open("w", encoding="utf-8") as handle:
            call_command(
                "dumpdata",
                exclude=["contenttypes", "auth.permission"],
                indent=2,
                stdout=handle,
            )

        if copied_db:
            self.stdout.write(self.style.SUCCESS(f"Base copiee: {copied_db}"))
        self.stdout.write(self.style.SUCCESS(f"Export JSON cree: {export_file}"))
