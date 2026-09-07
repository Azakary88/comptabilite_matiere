from .permissions import can_manage, can_validate, can_view_all, get_profile


def app_permissions(request):
    user = getattr(request, "user", None)
    return {
        "app_title": "Comptabilite matiere DREPPNF",
        "can_manage": can_manage(user),
        "can_validate": can_validate(user),
        "can_view_all": can_view_all(user),
        "current_profile": get_profile(user),
    }
