from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import Badge, SocialSkill, UserBadge, UserProfile, UserSocialSkill
from .services import InsufficientBalance, adjust_internal_balance

User = get_user_model()


class AccountFlowTests(TestCase):
    def test_home_and_login_render_and_existing_fresh_user_can_log_in(self):
        user = User.objects.create_user(
            username="returningmember",
            email="returning@example.com",
            password="a-strong-password-2026",
        )
        UserProfile.objects.create(user=user)

        self.assertEqual(self.client.get(reverse("home")).status_code, 200)
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        response = self.client.post(
            reverse("login"),
            {"username": "returningmember", "password": "a-strong-password-2026"},
        )

        self.assertRedirects(response, reverse("profile"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

        self.client.post(
            reverse("logout"),
            {},
        )
        response = self.client.post(
            reverse("login"),
            {"username": "returningmember", "password": "incorrect-password"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_registration_creates_fresh_account_profile_and_session(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "newmember",
                "email": "newmember@example.com",
                "password1": "a-strong-password-2026",
                "password2": "a-strong-password-2026",
            },
        )

        self.assertRedirects(response, reverse("profile"))
        user = User.objects.get(username="newmember")
        self.assertEqual(user.email, "newmember@example.com")
        self.assertTrue(user.check_password("a-strong-password-2026"))
        self.assertTrue(UserProfile.objects.filter(user=user).exists())
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_duplicate_email_is_rejected_case_insensitively(self):
        User.objects.create_user(
            username="firstmember",
            email="same@example.com",
            password="a-strong-password-2026",
        )

        response = self.client.post(
            reverse("register"),
            {
                "username": "secondmember",
                "email": "SAME@example.com",
                "password1": "another-strong-password-2026",
                "password2": "another-strong-password-2026",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="secondmember").exists())

    def test_profile_requires_authentication_and_logout_is_post_only(self):
        response = self.client.get(reverse("profile"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('profile')}")

        user = User.objects.create_user(username="member", password="a-strong-password-2026")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("home"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_registration_requires_csrf_token(self):
        csrf_client = Client(enforce_csrf_checks=True)
        response = csrf_client.post(
            reverse("register"),
            {
                "username": "csrfmember",
                "email": "csrfmember@example.com",
                "password1": "a-strong-password-2026",
                "password2": "a-strong-password-2026",
            },
        )
        self.assertEqual(response.status_code, 403)


class ProfileProgressionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="socialmember",
            email="social@example.com",
            password="a-strong-password-2026",
        )
        self.profile = UserProfile.objects.create(user=self.user)
        self.client.force_login(self.user)

    def test_profile_displays_balance_rank_badges_skills_and_referrals(self):
        self.profile.internal_balance = Decimal("12.34567890")
        self.profile.xp = 1500
        self.profile.save()
        badge = Badge.objects.create(slug="early-node", name="Early Node", icon="N")
        UserBadge.objects.create(profile=self.profile, badge=badge, source="community")
        skill = SocialSkill.objects.create(slug="helping", name="Helping")
        UserSocialSkill.objects.create(profile=self.profile, skill=skill, xp=250)

        response = self.client.get(reverse("profile"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "12.34567890")
        self.assertContains(response, "Node Operator")
        self.assertContains(response, "Early Node")
        self.assertContains(response, "Helping")
        self.assertContains(response, "Level 3")

    def test_referral_code_links_new_account_to_referrer(self):
        self.client.logout()
        response = self.client.post(
            reverse("register"),
            {
                "username": "referredmember",
                "email": "referred@example.com",
                "password1": "another-strong-password-2026",
                "password2": "another-strong-password-2026",
                "referral_code": self.profile.referral_code,
            },
        )

        self.assertRedirects(response, reverse("profile"))
        referred = User.objects.get(username="referredmember").profile
        self.assertEqual(referred.referred_by, self.profile)
        self.assertEqual(self.profile.referred_profiles.count(), 1)

    def test_internal_balance_ledger_is_decimal_idempotent_and_prevents_overdraft(self):
        entry = adjust_internal_balance(
            profile_id=self.profile.pk,
            amount=Decimal("3.00000001"),
            source="test_credit",
            reference="test:credit:1",
        )
        replay = adjust_internal_balance(
            profile_id=self.profile.pk,
            amount=Decimal("3.00000001"),
            source="test_credit",
            reference="test:credit:1",
        )

        self.assertEqual(entry.pk, replay.pk)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("3.00000001"))
        with self.assertRaises(InsufficientBalance):
            adjust_internal_balance(
                profile_id=self.profile.pk,
                amount=Decimal("-3.00000002"),
                source="test_debit",
                reference="test:debit:1",
            )
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.internal_balance, Decimal("3.00000001"))
