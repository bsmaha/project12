from django.contrib import admin
from django.urls import include, path

from accounts import views as acc
from coach import views as coach_views
from core import views as core
from donations import views as donate
from health import api as health_api, views as hv
from training import api, exchange, settings_views as sv, views as tv

workouts = ([
    path("session/<int:pk>/start/", tv.start, name="start"),
    path("exercise/<int:pk>/", tv.attempt_view, name="attempt"),
    path("set/<int:pk>/log/", tv.log_set, name="log_set"),
    path("set/<int:pk>/hold/", tv.start_hold, name="start_hold"),
    path("exercise/<int:pk>/next/", tv.next_set, name="next_set"),
    path("exercise/<int:pk>/undo/", tv.undo_set, name="undo_set"),
    path("exercise/<int:pk>/swap/", tv.swap, name="swap"),
    path("exercise/<int:pk>/edit/", tv.edit_attempt, name="edit_attempt"),
    path("session/<int:pk>/stop/", tv.stop, name="stop"),
    path("session/<int:pk>/recap/", tv.recap, name="recap"),
    path("session/<int:pk>/finish/", tv.finish, name="finish"),
], "workouts")

schedule = ([
    path("session/<int:pk>/cant-train/", tv.cant_train, name="cant_train"),
    path("resume/", tv.resume_plan, name="resume"),
], "schedule")

videos = ([path("exercise/<int:pk>/skip/", tv.video_skip, name="skip"),
           path("exercise/<int:pk>/report/", tv.video_report, name="report")], "videos")
health = ([path("", hv.overview, name="overview"), path("code/", hv.new_code, name="new_code"),
           path("device/<int:pk>/disconnect/", hv.disconnect, name="disconnect"),
           path("delete/", hv.delete_data, name="delete")], "health")
coach = ([
    path("", coach_views.home, name="home"),
    path("key/", coach_views.key, name="key"),
    path("consent/", coach_views.consent, name="consent"),
    path("ask/", coach_views.ask, name="ask"),
    path("save/", coach_views.save_review, name="save"),
    path("discard/", coach_views.discard, name="discard"),
    path("review/<int:pk>/delete/", coach_views.delete_review, name="delete_review"),
    path("proposal/<int:pk>/apply/", coach_views.apply_proposal, name="apply"),
    path("proposal/<int:pk>/decline/", coach_views.reject_proposal, name="reject"),
    path("forget/", coach_views.forget, name="forget"),
], "coach")
support = ([path("dismiss/", tv.support_dismiss, name="dismiss")], "support")
donations = ([path("", donate.give, name="give")], "donations")
data = ([
    path("", exchange.data_home, name="home"),
    path("export/", exchange.export, name="export"),
    path("import/", exchange.import_upload, name="import_upload"),
    path("import/<str:token>/apply/", exchange.import_apply, name="import_apply"),
    path("import/<str:token>/", exchange.import_preview, name="import_preview"),
    path("rollback/<int:number>/", exchange.rollback, name="rollback"),
    path("schema/", exchange.schema, name="schema"),
], "data")

api_v1 = ([
    path("", api.index, name="index"),
    path("me", api.me, name="me"),
    path("today", api.today, name="today"),
    path("sessions", api.sessions, name="sessions"),
    path("sessions/<int:pk>", api.session_detail, name="session"),
    path("sets/<int:pk>/log", api.log_set, name="log_set"),
    path("export", api.export, name="export"),
    path("imports", api.imports, name="imports"),
    path("imports/<str:token>", api.import_detail, name="import"),
    path("imports/<str:token>/apply", api.import_apply, name="import_apply"),
    path("devices/pair", health_api.pair, name="device_pair"),
    path("devices/disconnect", health_api.disconnect, name="device_disconnect"),
    path("health/samples", health_api.samples, name="health_samples"),
    path("health/status", health_api.status, name="health_status"),
], "api")

urlpatterns = [
    path("", core.home, name="home"),
    path("program/", core.program, name="program"),
    path("exercises/", core.exercises, name="exercises"),
    path("exercises/<slug:slug>/", core.exercise, name="exercise"),
    path("equipment/", core.equipment, name="equipment"),
    path("privacy/", core.privacy, name="privacy"),
    path("safety/", core.safety, name="safety"),
    path("health", core.health, name="health"),

    path("account/signup/", acc.signup, name="signup"),
    path("account/verify/sent/", acc.verify_sent, name="verify_sent"),
    path("account/verify/resend/", acc.verify_resend, name="verify_resend"),
    path("account/verify/<str:token>/", acc.verify_email, name="verify_email"),
    path("account/unsubscribe/<str:token>/", acc.unsubscribe, name="unsubscribe"),
    path("account/login/", acc.LoginView.as_view(), name="login"),
    path("account/logout/", acc.logout_view, name="logout"),
    path("account/password/reset/", acc.PasswordResetView.as_view(), name="password_reset"),
    path("account/password/reset/sent/", acc.auth_views.PasswordResetDoneView.as_view(
        template_name="project12/account/password_reset_done.html"), name="password_reset_done"),
    path("account/reset/<uidb64>/<token>/", acc.PasswordResetConfirmView.as_view(), name="password_reset_confirm"),

    path("app/", tv.today, name="today"),
    path("app/start/", tv.onboarding, name="onboarding"),
    path("app/plan/", tv.plan, name="plan"),
    path("app/plan/adjust/", tv.plan_adjust, name="plan_adjust"),
    path("app/progress/", tv.progress, name="progress"),
    path("app/progress/test/", tv.log_test, name="log_test"),
    path("app/history/", tv.history, name="history"),
    path("app/profile/", sv.profile, name="profile"),
    path("app/profile/goal/", sv.goal, name="settings_goal"),
    path("app/profile/equipment/", sv.equipment, name="settings_equipment"),
    path("app/profile/schedule/", sv.schedule_settings, name="settings_schedule"),
    path("app/profile/reminders/", sv.reminders, name="settings_reminders"),
    path("app/profile/delete/", acc.delete_account, name="delete_account"),
    path("app/workout/", include(workouts)),
    path("app/schedule/", include(schedule)),
    path("app/videos/", include(videos)),
    path("api/v1/", include(api_v1)),
    path("app/coach/", include(coach)),
    path("app/support/", include(support)),
    path("app/data/", include(data)),
    path("app/data/health/", include(health)),
    path("app/support-project12/", include(donations)),
    path("stripe/webhook/", donate.webhook, name="stripe_webhook"),

    path("admin/", admin.site.urls),
]
