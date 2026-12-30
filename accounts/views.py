from django.conf import settings
from django.db import transaction
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from community import kinds
from community.models import Member
from core.ratelimit import client_ip, rate_limited
from wellness.models import ModuleSetting

from . import emails, terms
from .forms import AcceptTermsForm, DeleteAccountForm, EmailAuthForm, SignupForm
from .models import Profile, User



@transaction.atomic
def delete_user(user):
    """Everything personal goes. Sessions first: they protect the plan versions they were built from. Payment
    records stay for bookkeeping, detached from the person and without their message."""
    from donations.models import Donation
    from training.models import ScheduledSession
    Donation.objects.filter(user=user).update(message="")
    ScheduledSession.objects.filter(user=user).delete()
    user.delete()


TOO_MANY = "Too many attempts. Wait a few minutes and try again."


def signup(request):
    if request.user.is_authenticated:
        return redirect("today")
    if not settings.PROJECT12_SIGNUP_OPEN:
        return render(request, "project12/account/closed.html", status=403)
    form = SignupForm(request.POST or None)
    if request.method == "POST":
        if rate_limited("signup-ip", client_ip(request), 10, 3600):
            return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
        if form.is_valid():
            d = form.cleaned_data
            user = User.objects.create_user(d["email"], d["password1"], display_name=d["display_name"].strip())
            Profile.objects.create(user=user)
            terms.record(user)
            emails.send_verification(user)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect("verify_sent")
    return render(request, "project12/account/signup.html", {"form": form})


@login_required
def accept_terms(request):
    """Asked once per terms version, before any use of the app: new accounts at signup, existing ones here."""
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = ""
    if terms.accepted(request.user):
        return redirect(nxt or "today")
    form = AcceptTermsForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        terms.record(request.user)
        return redirect(nxt or "today")
    return render(request, "project12/account/accept_terms.html", {"form": form, "next": nxt,
                                                                    "changed": request.user.terms_acceptances.exists(), "community": bool(kinds.open_kinds())})


@login_required
def verify_sent(request):
    return render(request, "project12/account/verify_sent.html")


def verify_email(request, token):
    """One-time confirmation of an address. It never signs anyone in: a link that leaks or is forwarded only confirms
    the address it was sent to, and once used (or once the address is confirmed another way) it stops working."""
    parsed = emails.read_verify_token(token)
    user = None
    if parsed:
        user = User.objects.filter(pk=parsed[0], email=parsed[1], email_verified_at__isnull=True).first()
    signed_in = request.user.is_authenticated
    if not user or (signed_in and request.user.pk != user.pk):
        # Expired, tampered, already used, or meant for a different account than the one signed in here.
        return render(request, "project12/account/email_verified.html",
                      {"verified": False, "can_resend": signed_in and not request.user.email_verified_at}, status=400)
    User.objects.filter(pk=user.pk, email_verified_at__isnull=True).update(email_verified_at=timezone.now())
    if not signed_in:
        messages.info(request, "Email confirmed. Sign in to continue.")
        return redirect("login")
    if user.profile.onboarded_at:
        return redirect("today")
    return render(request, "project12/account/email_verified.html", {"verified": True, "user": user})


@require_POST
def verify_resend(request):
    if not request.user.is_authenticated:
        return redirect("login")
    if rate_limited("verify-resend", request.user.pk, 3, 3600):
        return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
    if not request.user.email_verified_at:
        emails.send_verification(request.user)
    return redirect("verify_sent")


class LoginView(auth_views.LoginView):
    template_name = "project12/account/login.html"
    authentication_form = EmailAuthForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        email = str(request.POST.get("username") or "").strip().lower()[:254] or "-"
        if rate_limited("login-ip", client_ip(request), 20, 900) or rate_limited("login-email", email, 8, 900):
            return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        if not self.request.POST.get("remember"):
            self.request.session.set_expiry(0)
        return response


class PasswordResetView(auth_views.PasswordResetView):
    template_name = "project12/account/password_reset.html"
    email_template_name = "project12/email/password_reset.txt"
    html_email_template_name = "project12/email/password_reset.html"
    subject_template_name = "project12/email/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")

    def form_valid(self, form):
        if rate_limited("reset-ip", client_ip(self.request), 10, 3600) or \
                rate_limited("reset-email", form.cleaned_data["email"].lower(), 3, 3600):
            return redirect(self.success_url)  # same answer either way
        return super().form_valid(form)

    @property
    def extra_email_context(self):  # Django reads this attribute; it has no get_extra_email_context hook
        return {"base_url": settings.PUBLIC_BASE_URL, "subject": "Reset your Project12 password", **emails.layout_context()}


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "project12/account/password_reset_confirm.html"
    post_reset_login = True
    post_reset_login_backend = "django.contrib.auth.backends.ModelBackend"
    success_url = reverse_lazy("today")

    def form_valid(self, form):
        response = super().form_valid(form)
        # Someone who could reset the password controls the mailbox: the address is verified.
        user = form.user
        if not user.email_verified_at:
            user.email_verified_at = timezone.now()
            user.save(update_fields=["email_verified_at"])
        return response


@require_POST
def logout_view(request):
    logout(request)
    return redirect("home")


@login_required
def delete_account(request):
    from photos.drive import parting_words
    form = DeleteAccountForm(request.user, request.POST or None)
    if request.method == "POST":
        if rate_limited("delete", request.user.pk, 5, 900):
            return HttpResponse(TOO_MANY, status=429, content_type="text/plain")
        if form.is_valid():
            user = request.user
            logout(request)
            parting_words()
            delete_user(user)  # cascades to profile, plan, sessions, results, notes, imports
            messages.info(request, f"Your account and all its data here were deleted. {parting_words()}".strip())
            return redirect("home")
    from photos.services import connection as photo_drive
    return render(request, "project12/app/settings/delete_account.html", {"form": form, "photo_drive": photo_drive(request.user)})


@csrf_exempt  # the signed token is the credential; mail clients' one-click POST (RFC 8058) carries no CSRF token
def unsubscribe(request, token):
    """GET asks (link scanners must not unsubscribe anyone); POST turns reminder emails off. No sign-in needed."""
    pk = emails.read_unsubscribe_token(token)
    profile = Profile.objects.filter(user_id=pk).first() if pk else None
    if profile is None:
        return render(request, "project12/account/unsubscribe.html", {"state": "invalid"}, status=400)
    if request.method == "POST":
        Profile.objects.filter(pk=profile.pk).update(reminder_enabled=False)
        ModuleSetting.objects.filter(user_id=pk).update(reminders=False)
        Member.objects.filter(user_id=pk).update(emails=False, news=False)
        return render(request, "project12/account/unsubscribe.html", {"state": "done"})
    return render(request, "project12/account/unsubscribe.html", {"state": "ask"})
