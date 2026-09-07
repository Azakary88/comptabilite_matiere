from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.template.defaultfilters import filesizeformat


def validate_upload(file):
    """Contrôle l'extension et la taille des fichiers justificatifs téléversés."""
    max_size = getattr(settings, "MAX_UPLOAD_SIZE", 5 * 1024 * 1024)
    allowed = [ext.lower() for ext in getattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", [])]

    size = getattr(file, "size", None)
    if size is not None and size > max_size:
        raise ValidationError(
            "Le fichier dépasse la taille maximale autorisée (%(limit)s)."
            % {"limit": filesizeformat(max_size)}
        )

    extension = Path(getattr(file, "name", "")).suffix.lstrip(".").lower()
    if allowed and extension not in allowed:
        raise ValidationError(
            "Extension de fichier non autorisée. Formats acceptés : %(formats)s."
            % {"formats": ", ".join(allowed)}
        )
