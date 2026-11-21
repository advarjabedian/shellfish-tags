from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.db import transaction

from tags.reader.normalize import US_STATES

from .models import Company, Profile

STATE_CHOICES = [("", "Choose a state")] + sorted((code, name.title()) for name, code in US_STATES.items())


class SignupForm(forms.Form):
    company_name = forms.CharField(label="Business name", max_length=200)
    kind = forms.ChoiceField(label="Type of business", choices=Company.KINDS)
    state = forms.ChoiceField(label="State", choices=STATE_CHOICES)
    email = forms.EmailField(label="Your email")
    password = forms.CharField(label="Password", widget=forms.PasswordInput, strip=False)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model().objects.filter(username__iexact=email).exists():
            raise forms.ValidationError("There is already an account for this email. Sign in instead.")
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        password_validation.validate_password(password)
        return password

    @transaction.atomic
    def save(self):
        data = self.cleaned_data
        company = Company.objects.create(name=data["company_name"], kind=data["kind"], state=data["state"])
        user = get_user_model().objects.create_user(
            username=data["email"], email=data["email"], password=data["password"]
        )
        Profile.objects.create(user=user, company=company)
        return user


class BusinessForm(forms.Form):
    """Attach a login that has no business yet (an admin made with createsuperuser, say) to a new one."""

    company_name = forms.CharField(label="Business name", max_length=200)
    kind = forms.ChoiceField(label="Type of business", choices=Company.KINDS)
    state = forms.ChoiceField(label="State", choices=STATE_CHOICES)

    @transaction.atomic
    def save(self, user):
        data = self.cleaned_data
        company = Company.objects.create(name=data["company_name"], kind=data["kind"], state=data["state"])
        Profile.objects.create(user=user, company=company)
        return company
