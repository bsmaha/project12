from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm

from .models import User


class SignupForm(forms.Form):
    display_name = forms.CharField(max_length=60)
    email = forms.EmailField(max_length=254)
    password1 = forms.CharField(strip=False)
    accept_terms = forms.BooleanField(required=True, error_messages={
        "required": "To create an account, read and accept the Terms of Use."})

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            # Honest but not an enumeration oracle beyond what sign-in already reveals.
            raise forms.ValidationError("That email already has an account. Sign in or reset your password.")
        return email

    def clean(self):
        data = super().clean()
        pw = data.get("password1")
        if pw:
            probe = User(email=data.get("email") or "", display_name=data.get("display_name") or "")
            try:
                password_validation.validate_password(pw, probe)
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return data


class AcceptTermsForm(forms.Form):
    accept_terms = forms.BooleanField(required=True, error_messages={
        "required": "To use Project12, read and accept the Terms of Use."})


class EmailAuthForm(AuthenticationForm):
    def clean_username(self):
        return (self.cleaned_data.get("username") or "").strip().lower()


class DeleteAccountForm(forms.Form):
    confirm = forms.BooleanField()
    password = forms.CharField(strip=False)

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        pw = self.cleaned_data["password"]
        if not self.user.check_password(pw):
            raise forms.ValidationError("That password isn't right.")
        return pw
