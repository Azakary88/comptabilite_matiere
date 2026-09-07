from .models import AuditLog


def audit(user, action, obj, details=None):
    AuditLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        model_label=obj._meta.verbose_name.title(),
        object_id=str(obj.pk or ""),
        object_repr=str(obj)[:255],
        details=details or {},
    )
