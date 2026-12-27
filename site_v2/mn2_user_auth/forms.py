from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django import forms

from .models import UserProfile

User = get_user_model()


class RegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True, max_length=254)
    referral_code = forms.CharField(required=False, max_length=12)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean_referral_code(self):
        code = self.cleaned_data["referral_code"].strip().upper()
        self.referrer_profile = None
        if not code:
            return ""
        self.referrer_profile = UserProfile.objects.filter(referral_code__iexact=code).first()
        if self.referrer_profile is None:
            raise forms.ValidationError("That referral code is not valid.")
        return code

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user
