from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from .validators import validate_upload


class ActiveManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_active=True)


class SoftDeleteModel(models.Model):
    is_active = models.BooleanField("Actif", default=True)
    created_at = models.DateTimeField("Créé le", auto_now_add=True)
    updated_at = models.DateTimeField("Mis à jour le", auto_now=True)

    objects = ActiveManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        self.is_active = False
        self.save(update_fields=["is_active", "updated_at"])


class Structure(SoftDeleteModel):
    class Type(models.TextChoices):
        MAGASIN = "MAGASIN", "Magasin régional"
        SERVICE = "SERVICE", "Service interne"
        DPEPPNF = "DPEPPNF", "DPEPPNF"
        CEB = "CEB", "CEB"
        ECOLE = "ECOLE", "École"

    nom = models.CharField(max_length=180, unique=True)
    type = models.CharField(max_length=20, choices=Type.choices)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="enfants",
    )
    province = models.CharField(max_length=120, blank=True)
    commune = models.CharField(max_length=120, blank=True)
    responsable = models.CharField(max_length=160, blank=True)

    class Meta:
        ordering = ["type", "nom"]

    def __str__(self):
        return self.nom


class UserProfile(models.Model):
    class Role(models.TextChoices):
        GESTIONNAIRE_REGIONAL = "GESTIONNAIRE_REGIONAL", "Gestionnaire régional"
        DIRECTEUR_REGIONAL = "DIRECTEUR_REGIONAL", "Directeur régional"
        GESTIONNAIRE_PROVINCIAL = (
            "GESTIONNAIRE_PROVINCIAL",
            "Gestionnaire provincial",
        )
        CHEF_SERVICE = "CHEF_SERVICE", "Chef de service"
        AUDITEUR = "AUDITEUR", "Auditeur"

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="profile_matiere",
    )
    role = models.CharField(max_length=40, choices=Role.choices, default=Role.AUDITEUR)
    structure = models.ForeignKey(
        Structure,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="utilisateurs",
    )
    telephone = models.CharField(max_length=40, blank=True)

    class Meta:
        verbose_name = "Profil utilisateur"
        verbose_name_plural = "Profils utilisateurs"

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.get_role_display()}"


@receiver(post_save, sender=User)
def ensure_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(user=instance)


class Category(SoftDeleteModel):
    class Nature(models.TextChoices):
        FONGIBLE = "FONGIBLE", "Matériel fongible"
        NON_FONGIBLE = "NON_FONGIBLE", "Matériel non fongible"

    code = models.CharField(max_length=30, unique=True)
    nom = models.CharField(max_length=160)
    nature = models.CharField(max_length=20, choices=Nature.choices)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["nature", "nom"]
        verbose_name = "Catégorie"
        verbose_name_plural = "Catégories"

    def __str__(self):
        return self.nom


class SubCategory(SoftDeleteModel):
    categorie = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="sous_categories",
    )
    code = models.CharField(max_length=30, blank=True)
    nom = models.CharField(max_length=160)

    class Meta:
        ordering = ["categorie__nom", "nom"]
        unique_together = ("categorie", "nom")
        verbose_name = "Sous-catégorie"
        verbose_name_plural = "Sous-catégories"

    def __str__(self):
        return self.nom


class Material(SoftDeleteModel):
    nom = models.CharField("Désignation", max_length=180)
    categorie = models.ForeignKey(Category, on_delete=models.PROTECT)
    sous_categorie = models.ForeignKey(
        SubCategory,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    unite_mesure = models.CharField(max_length=60, blank=True)
    seuil_minimal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["nom"]
        unique_together = ("nom", "categorie")
        verbose_name = "Matériel"
        verbose_name_plural = "Matériels"

    @property
    def est_fongible(self):
        return self.categorie.nature == Category.Nature.FONGIBLE

    def __str__(self):
        return self.nom


class StockItem(SoftDeleteModel):
    materiel = models.OneToOneField(
        Material,
        on_delete=models.PROTECT,
        related_name="stock",
    )
    quantite_disponible = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    emplacement = models.ForeignKey(
        Structure,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        limit_choices_to={"type": Structure.Type.MAGASIN},
    )

    class Meta:
        ordering = ["materiel__nom"]
        verbose_name = "Article en stock"
        verbose_name_plural = "Articles en stock"

    @property
    def seuil_minimal(self):
        return self.materiel.seuil_minimal

    @property
    def est_en_alerte(self):
        return self.quantite_disponible <= self.seuil_minimal

    def clean(self):
        if self.materiel and not self.materiel.est_fongible:
            raise ValidationError(
                "Seuls les matériels fongibles peuvent avoir une fiche de stock."
            )

    def __str__(self):
        return f"{self.materiel} ({self.quantite_disponible:g})"


class Asset(SoftDeleteModel):
    class Etat(models.TextChoices):
        BON = "BON", "Bon état"
        PASSABLE = "PASSABLE", "État passable"
        MAUVAIS = "MAUVAIS", "Mauvais état"
        HORS_USAGE = "HORS_USAGE", "Hors usage"

    class Statut(models.TextChoices):
        EN_STOCK = "EN_STOCK", "En stock"
        AFFECTE = "AFFECTE", "Affecté"
        EN_TRANSIT = "EN_TRANSIT", "En transit"
        RECU = "RECU", "Reçu par la structure bénéficiaire"
        HORS_USAGE = "HORS_USAGE", "Hors usage"
        PROPOSE_REFORME = "PROPOSE_REFORME", "Proposé à la réforme"
        REFORME = "REFORME", "Réformé"

    materiel = models.ForeignKey(Material, on_delete=models.PROTECT, related_name="biens")
    code_matricule = models.CharField(max_length=120, unique=True)
    type_modele = models.CharField(max_length=160, blank=True)
    numero_serie = models.CharField(max_length=120, blank=True)
    immatriculation = models.CharField(max_length=120, blank=True)
    date_acquisition = models.DateField(null=True, blank=True)
    valeur_acquisition = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    etat = models.CharField(max_length=20, choices=Etat.choices, default=Etat.BON)
    statut = models.CharField(max_length=30, choices=Statut.choices, default=Statut.EN_STOCK)
    structure_actuelle = models.ForeignKey(
        Structure,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="biens",
    )
    detenteur = models.CharField(max_length=160, blank=True)
    observation = models.TextField(blank=True)

    class Meta:
        ordering = ["materiel__nom", "code_matricule"]
        verbose_name = "Bien non fongible"
        verbose_name_plural = "Biens non fongibles"

    def clean(self):
        if self.materiel and self.materiel.est_fongible:
            raise ValidationError("Un bien non fongible doit utiliser une catégorie durable.")

    def __str__(self):
        return f"{self.code_matricule} - {self.materiel.nom}"


class Reception(SoftDeleteModel):
    class Statut(models.TextChoices):
        BROUILLON = "BROUILLON", "Brouillon"
        RECU = "RECU", "Reçu"
        CONTROLE = "CONTROLE", "Contrôlé"
        CLOTURE = "CLOTURE", "Clôturé"

    reference = models.CharField(max_length=80, unique=True)
    date = models.DateField(default=timezone.localdate)
    fournisseur = models.CharField(max_length=180, blank=True)
    materiel = models.ForeignKey(Material, on_delete=models.PROTECT)
    quantite = models.DecimalField(max_digits=14, decimal_places=2, default=1)
    structure_destination = models.ForeignKey(
        Structure,
        on_delete=models.PROTECT,
        related_name="receptions",
    )
    responsable = models.CharField(max_length=160)
    statut = models.CharField(max_length=20, choices=Statut.choices, default=Statut.RECU)
    observation = models.TextField(blank=True)
    justificatif = models.FileField(
        upload_to="justificatifs/receptions/",
        blank=True,
        validators=[validate_upload],
    )

    class Meta:
        ordering = ["-date", "reference"]
        verbose_name = "Réception"
        verbose_name_plural = "Réceptions"

    def __str__(self):
        return self.reference


class StockMovement(SoftDeleteModel):
    class Type(models.TextChoices):
        RECEPTION = "RECEPTION", "Réception de matériel"
        ENTREE_MAGASIN = "ENTREE_MAGASIN", "Entrée au magasin"
        SORTIE_MAGASIN = "SORTIE_MAGASIN", "Sortie du magasin"
        AFFECTATION = "AFFECTATION", "Affectation"
        TRANSFERT = "TRANSFERT", "Transfert"
        TRANSIT = "TRANSIT", "Réception en transit"
        CONFIRMATION = "CONFIRMATION", "Confirmation de réception"
        RETOUR = "RETOUR", "Retour de matériel"
        HORS_USAGE = "HORS_USAGE", "Mise hors usage"
        REFORME = "REFORME", "Réforme"

    class Statut(models.TextChoices):
        ENREGISTRE = "ENREGISTRE", "Enregistré"
        EN_TRANSIT = "EN_TRANSIT", "En transit"
        CONFIRME = "CONFIRME", "Confirmé"
        ANNULE = "ANNULE", "Annulé"

    IN_TYPES = {Type.RECEPTION, Type.ENTREE_MAGASIN, Type.RETOUR}
    OUT_TYPES = {Type.SORTIE_MAGASIN, Type.AFFECTATION, Type.TRANSFERT}

    date = models.DateField(default=timezone.localdate)
    type = models.CharField(max_length=30, choices=Type.choices)
    materiel = models.ForeignKey(
        Material,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="mouvements",
    )
    bien = models.ForeignKey(
        Asset,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="mouvements",
    )
    quantite = models.DecimalField(max_digits=14, decimal_places=2, default=1)
    provenance = models.ForeignKey(
        Structure,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mouvements_sortants",
    )
    destination = models.ForeignKey(
        Structure,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mouvements_entrants",
    )
    responsable = models.CharField(max_length=160)
    observation = models.TextField(blank=True)
    document = models.FileField(
        upload_to="justificatifs/mouvements/",
        blank=True,
        validators=[validate_upload],
    )
    statut = models.CharField(
        max_length=20,
        choices=Statut.choices,
        default=Statut.ENREGISTRE,
    )
    is_applied = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mouvements_crees",
    )

    class Meta:
        ordering = ["-date", "-created_at"]
        verbose_name = "Mouvement"
        verbose_name_plural = "Mouvements"

    def clean(self):
        if self.type == self.Type.TRANSIT:
            raise ValidationError("Le suivi du matériel en transit a été retiré de l'application.")
        if not self.materiel and not self.bien:
            raise ValidationError("Indiquez un matériel fongible ou un bien non fongible.")
        if self.quantite <= 0:
            raise ValidationError("La quantité doit être supérieure à zéro.")
        if self.bien:
            self.materiel = self.bien.materiel
        if self.materiel and self.materiel.est_fongible and self.type in self.OUT_TYPES:
            try:
                stock = self.materiel.stock
            except StockItem.DoesNotExist as exc:
                raise ValidationError("Aucune fiche de stock n'existe pour cet article.") from exc
            if not self.pk and self.quantite > stock.quantite_disponible:
                raise ValidationError(
                    "La sortie demandée dépasse le stock disponible."
                )

    @transaction.atomic
    def apply(self):
        if self.is_applied:
            return
        if self.type == self.Type.TRANSIT:
            raise ValidationError("Le suivi du matériel en transit a été retiré de l'application.")
        if self.bien:
            self._apply_asset_movement()
        elif self.materiel and self.materiel.est_fongible:
            self._apply_stock_movement()
        self.is_applied = True
        if self.type == self.Type.TRANSIT:
            self.statut = self.Statut.EN_TRANSIT
        self.save(update_fields=["is_applied", "statut", "updated_at"])

    def _apply_stock_movement(self):
        stock = (
            StockItem.all_objects.select_for_update()
            .filter(materiel=self.materiel)
            .first()
        )
        if not stock:
            stock = StockItem.objects.create(
                materiel=self.materiel,
                quantite_disponible=Decimal("0"),
            )
        elif not stock.is_active:
            if self.type in self.OUT_TYPES:
                raise ValidationError("Aucune fiche active de stock n'existe pour cet article.")
            stock.is_active = True
            stock.quantite_disponible = Decimal("0")
            stock.save(update_fields=["is_active", "quantite_disponible", "updated_at"])
        if self.type in self.IN_TYPES:
            stock.quantite_disponible += self.quantite
        elif self.type in self.OUT_TYPES:
            if self.quantite > stock.quantite_disponible:
                raise ValidationError("Stock insuffisant pour appliquer ce mouvement.")
            stock.quantite_disponible -= self.quantite
        stock.save(update_fields=["quantite_disponible", "updated_at"])

    def _apply_asset_movement(self):
        asset = self.bien
        if self.type == self.Type.AFFECTATION:
            asset.statut = Asset.Statut.AFFECTE
            asset.structure_actuelle = self.destination
        elif self.type in {self.Type.TRANSFERT, self.Type.CONFIRMATION}:
            asset.statut = Asset.Statut.RECU
            asset.structure_actuelle = self.destination or asset.structure_actuelle
        elif self.type == self.Type.TRANSIT:
            asset.statut = Asset.Statut.EN_TRANSIT
            asset.structure_actuelle = self.destination or asset.structure_actuelle
        elif self.type == self.Type.RETOUR:
            asset.statut = Asset.Statut.EN_STOCK
            asset.structure_actuelle = self.destination or self.provenance
        elif self.type == self.Type.HORS_USAGE:
            asset.statut = Asset.Statut.HORS_USAGE
            asset.etat = Asset.Etat.HORS_USAGE
        elif self.type == self.Type.REFORME:
            asset.statut = Asset.Statut.REFORME
        asset.save(update_fields=["statut", "etat", "structure_actuelle", "updated_at"])

    @property
    def libelle_materiel(self):
        if self.bien_id and self.bien:
            return self.bien.materiel.nom
        if self.materiel_id and self.materiel:
            return self.materiel.nom
        return "-"

    def __str__(self):
        return f"{self.get_type_display()} - {self.libelle_materiel}"


class AnnualMaterialNeed(models.Model):
    annee = models.PositiveIntegerField("Année")
    materiel = models.ForeignKey(
        Material,
        on_delete=models.CASCADE,
        related_name="besoins_annuels",
    )
    quantite = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="besoins_matiere_mis_a_jour",
    )
    updated_at = models.DateTimeField("Mis à jour le", auto_now=True)

    class Meta:
        ordering = ["-annee", "materiel__nom"]
        unique_together = ("annee", "materiel")
        verbose_name = "Besoin annuel"
        verbose_name_plural = "Besoins annuels"

    def __str__(self):
        return f"{self.materiel} - {self.annee}"


class AuditLog(models.Model):
    class Action(models.TextChoices):
        CREATE = "CREATE", "Création"
        UPDATE = "UPDATE", "Modification"
        DELETE = "DELETE", "Suppression logique"
        APPLY = "APPLY", "Application"
        CONFIRM = "CONFIRM", "Confirmation"

    created_at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    action = models.CharField(max_length=20, choices=Action.choices)
    model_label = models.CharField(max_length=120)
    object_id = models.CharField(max_length=80, blank=True)
    object_repr = models.CharField(max_length=255)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Journal d'audit"
        verbose_name_plural = "Journal d'audit"

    def __str__(self):
        return f"{self.get_action_display()} - {self.object_repr}"
