import secrets
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


def new_referral_code():
    return secrets.token_hex(6).upper()


class User(AbstractUser):
    email = models.EmailField(unique=True)


class Badge(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=240, blank=True)
    icon = models.CharField(max_length=16, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class SocialSkill(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class UserProfile(models.Model):
    RANK_THRESHOLDS = (
        (0, "Novice Staker"),
        (1000, "Node Operator"),
        (10000, "Whale"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    display_name = models.CharField(max_length=80, blank=True)
    internal_balance = models.DecimalField(
        max_digits=24,
        decimal_places=8,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    xp = models.PositiveBigIntegerField(default=0)
    referral_code = models.CharField(max_length=12, unique=True, default=new_referral_code)
    referred_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="referred_profiles",
    )
    badges = models.ManyToManyField(Badge, through="UserBadge", related_name="profiles", blank=True)
    social_skills = models.ManyToManyField(
        SocialSkill,
        through="UserSocialSkill",
        related_name="profiles",
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(internal_balance__gte=Decimal("0")),
                name="profile_internal_balance_nonnegative",
            ),
        ]

    @property
    def level(self):
        return 1 + self.xp // 1000

    @property
    def rank(self):
        rank = self.RANK_THRESHOLDS[0][1]
        for threshold, label in self.RANK_THRESHOLDS:
            if self.xp < threshold:
                break
            rank = label
        return rank

    def __str__(self):
        return self.display_name or self.user.get_username()


class UserBadge(models.Model):
    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    badge = models.ForeignKey(Badge, on_delete=models.PROTECT)
    source = models.CharField(max_length=80, blank=True)
    awarded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("profile", "badge"), name="unique_profile_badge"),
        ]
        ordering = ("-awarded_at",)


class UserSocialSkill(models.Model):
    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    skill = models.ForeignKey(SocialSkill, on_delete=models.PROTECT)
    xp = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("profile", "skill"), name="unique_profile_social_skill"),
        ]
        ordering = ("skill__name",)

    @property
    def level(self):
        return 1 + self.xp // 100


class BalanceTransaction(models.Model):
    profile = models.ForeignKey(
        UserProfile,
        on_delete=models.PROTECT,
        related_name="balance_transactions",
    )
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    balance_before = models.DecimalField(max_digits=24, decimal_places=8)
    balance_after = models.DecimalField(max_digits=24, decimal_places=8)
    source = models.CharField(max_length=48)
    reference = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("profile", "reference"), name="unique_profile_balance_reference"),
            models.CheckConstraint(condition=~Q(amount=Decimal("0")), name="balance_tx_amount_nonzero"),
            models.CheckConstraint(
                condition=Q(balance_before__gte=Decimal("0")) & Q(balance_after__gte=Decimal("0")),
                name="balance_tx_balances_nonnegative",
            ),
        ]
        ordering = ("-created_at",)
