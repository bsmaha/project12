"""Website side of the companion: pair a phone, see and disconnect devices, view imported nights, delete the data."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from training.views import app_view

from . import services
from .models import Device


@app_view()
def overview(request):
    user = request.user
    nights, preferred = services.nightly(user)
    return render(request, "project12/app/health/overview.html", {
        "devices": Device.objects.filter(user=user, revoked_at__isnull=True),
        "nights": nights, "preferred": preferred, "has_data": user.health_samples.exists(),
        "code": request.session.pop("p12_pair_code", None), "code_minutes": services.CODE_MINUTES})


@require_POST
@app_view()
def new_code(request):
    request.session["p12_pair_code"] = services.new_pairing_code(request.user)
    return redirect("health:overview")


@require_POST
@app_view()
def disconnect(request, pk):
    services.revoke(get_object_or_404(Device, pk=pk, user=request.user))
    messages.info(request, "Disconnected. The phone can no longer send data. Data it already sent is kept until you delete it.")
    return redirect("health:overview")


@require_POST
@app_view()
def delete_data(request):
    if request.POST.get("confirm") != "delete":
        messages.info(request, "Nothing deleted: tick the box to confirm.")
        return redirect("health:overview")
    n = services.delete_all(request.user)
    messages.info(request, f"Deleted {n} imported record{'s' if n != 1 else ''}.")
    return redirect("health:overview")
