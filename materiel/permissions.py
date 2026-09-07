from django.contrib.auth.decorators import user_passes_test
from django.db.models import Q

from .models import UserProfile


EDIT_ROLES = {UserProfile.Role.GESTIONNAIRE_REGIONAL}
VALIDATION_ROLES = {
    UserProfile.Role.GESTIONNAIRE_REGIONAL,
    UserProfile.Role.DIRECTEUR_REGIONAL,
    UserProfile.Role.GESTIONNAIRE_PROVINCIAL,
}
ALL_ACCESS_ROLES = {
    UserProfile.Role.GESTIONNAIRE_REGIONAL,
    UserProfile.Role.DIRECTEUR_REGIONAL,
    UserProfile.Role.AUDITEUR,
}


def get_profile(user):
    if not user.is_authenticated:
        return None
    return getattr(user, "profile_matiere", None)


def can_manage(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = get_profile(user)
    return bool(profile and profile.role in EDIT_ROLES)


def can_validate(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = get_profile(user)
    return bool(profile and profile.role in VALIDATION_ROLES)


def can_view_all(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = get_profile(user)
    return bool(profile and profile.role in ALL_ACCESS_ROLES)


def manage_required(view_func):
    return user_passes_test(can_manage, login_url="dashboard")(view_func)


def scoped_structures(user, queryset):
    if can_view_all(user):
        return queryset
    profile = get_profile(user)
    if profile and profile.structure:
        return queryset.filter(
            Q(pk=profile.structure_id) | Q(parent=profile.structure)
        )
    return queryset.none()


def scoped_assets(user, queryset):
    if can_view_all(user):
        return queryset
    profile = get_profile(user)
    if profile and profile.structure:
        return queryset.filter(structure_actuelle=profile.structure)
    return queryset.none()


def scoped_receptions(user, queryset):
    if can_view_all(user):
        return queryset
    profile = get_profile(user)
    if profile and profile.structure:
        return queryset.filter(structure_destination=profile.structure)
    return queryset.none()


def scoped_movements(user, queryset):
    if can_view_all(user):
        return queryset
    profile = get_profile(user)
    if profile and profile.structure:
        return queryset.filter(
            Q(provenance=profile.structure) | Q(destination=profile.structure)
        )
    return queryset.none()
