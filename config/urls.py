from django.contrib import admin
from django.urls import include, path

from accounts import views as acc
from coach import views as coach_views
from community import inbound as community_inbound
from connector import mcp as connector_mcp, oauth as connector_oauth
from core import launch, views as core
from donations import views as donate
from health import api as health_api, views as hv
from alcohol import views as alv
from measurements import views as mv
from nutrition import views as nv
from photos import views as pv
from supplements import views as supv
from training import api, exchange, program_views as prv, settings_views as sv, shared_views as shv, views as tv
from wellness import views as wv

workouts = ([
    path("session/<int:pk>/start/", tv.start, name="start"),
    path("exercise/<int:pk>/", tv.attempt_view, name="attempt"),
    path("set/<int:pk>/log/", tv.log_set, name="log_set"),
    path("set/<int:pk>/hold/", tv.start_hold, name="start_hold"),
    path("set/<int:pk>/reopen/", tv.reopen_set, name="reopen_set"),
    path("set/<int:pk>/done/", tv.mark_done, name="mark_done"),
    path("exercise/<int:pk>/weight/", tv.choose_weight, name="weight"),
    path("exercise/<int:pk>/next/", tv.next_set, name="next_set"),
    path("exercise/<int:pk>/undo/", tv.undo_set, name="undo_set"),
    path("exercise/<int:pk>/swap/", tv.swap, name="swap"),
    path("exercise/<int:pk>/edit/", tv.edit_attempt, name="edit_attempt"),
    path("session/<int:pk>/stop/", tv.stop, name="stop"),
    path("session/<int:pk>/recap/", tv.recap, name="recap"),
    path("session/<int:pk>/checkin/", tv.checkin, name="checkin"),
    path("session/<int:pk>/finish/", tv.finish, name="finish"),
], "workouts")

schedule = ([
    path("session/<int:pk>/cant-train/", tv.cant_train, name="cant_train"),
    path("session/<int:pk>/indoor/", tv.indoor_view, name="indoor"),
    path("resume/", tv.resume_plan, name="resume"),
], "schedule")

videos = ([path("exercise/<int:pk>/skip/", tv.video_skip, name="skip"),
           path("exercise/<int:pk>/report/", tv.video_report, name="report")], "videos")
health = ([path("", hv.overview, name="overview"), path("recovery/", hv.insights, name="insights"), path("companion/download/", hv.download_companion, name="download_companion"), path("code/", hv.new_code, name="new_code"),
           path("choices/", hv.preferences, name="preferences"),
           path("device/<int:pk>/disconnect/", hv.disconnect, name="disconnect"),
           path("delete/", hv.delete_data, name="delete")], "health")
wellness = ([
    path("add/", wv.add, name="add"),
    path("pick/", wv.day_pick, name="day_pick"),
    path("entry/<int:pk>/", wv.edit, name="edit"),
    path("entry/<int:pk>/record/", wv.record, name="record"),
    path("entry/<int:pk>/delete/", wv.delete, name="delete"),
    path("<str:day>/", wv.day, name="day"),
], "wellness")
alcohol = ([
    path("", alv.day, name="day_today"),
    path("day/", alv.day_pick, name="day_pick"),
    path("day/<str:date>/", alv.day, name="day"),
    path("add/", alv.add, name="add"),
    path("drink/<int:pk>/", alv.edit, name="edit"),
    path("drink/<int:pk>/delete/", alv.delete, name="delete"),
    path("none/", alv.free, name="free"),
    path("none/undo/", alv.undo_free, name="undo_free"),
    path("look-back/", alv.history, name="history"),
    path("settings/", alv.settings, name="settings"),
    path("favorite/", alv.favorite, name="favorite_add"),
    path("favorite/<int:pk>/", alv.favorite, name="favorite_edit"),
    path("favorite/<int:pk>/delete/", alv.favorite_delete, name="favorite_delete"),
], "alcohol")
measurements = ([
    path("", mv.home, name="home"),
    path("add/<slug:group>/", mv.add, name="add"),
    path("reminder/<int:pk>/values/", mv.add_for_entry, name="add_for_entry"),
    path("custom/new/", mv.custom_new, name="custom_new"),
    path("custom/<int:pk>/add/", mv.custom_add, name="custom_add"),
    path("custom/<int:pk>/", mv.custom_series, name="custom_series"),
    path("custom/<int:pk>/rename/", mv.custom_rename, name="custom_rename"),
    path("custom/<int:pk>/remove/", mv.custom_remove, name="custom_remove"),
    path("value/<int:pk>/", mv.edit, name="edit"),
    path("value/<int:pk>/delete/", mv.delete, name="delete"),
    path("units/", mv.units, name="units"),
    path("repeat/new/", mv.cadence, name="cadence_new"),
    path("repeat/<int:pk>/", mv.cadence, name="cadence"),
    path("repeat/<int:pk>/delete/", mv.cadence_delete, name="cadence_delete"),
    path("<slug:metric>/", mv.series, name="series"),
], "measurements")
nutrition = ([
    path("", nv.week, name="week"),
    path("week/<str:day>/", nv.week, name="week_of"),
    path("copy/", nv.copy_week, name="copy_week"),
    path("add/", nv.add, name="add"),
    path("photo/", nv.log, name="log"),
    path("photo/<uuid:pk>/delete/", pv.delete_meal_photo, name="delete_photo"),
    path("<int:pk>/photo/", pv.add_to_meal, name="add_photo"),
    path("<int:pk>/", nv.meal, name="meal"),
    path("<int:pk>/edit/", nv.edit, name="edit"),
    path("<int:pk>/record/", nv.record, name="record"),
    path("<int:pk>/delete/", nv.delete, name="delete"),
    path("recipes/", nv.recipes, name="recipes"),
    path("recipes/add/", nv.recipe_edit, name="recipe_add"),
    path("recipes/<int:pk>/", nv.recipe, name="recipe"),
    path("recipes/<int:pk>/edit/", nv.recipe_edit, name="recipe_edit"),
    path("recipes/<int:pk>/delete/", nv.recipe_delete, name="recipe_delete"),
    path("shopping/", nv.shopping, name="shopping"),
    path("shopping/add/", nv.item_add, name="item_add"),
    path("shopping/<int:pk>/", nv.item, name="item"),
    path("preferences/", nv.preferences, name="preferences"),
], "nutrition")
supplements = ([
    path("", supv.home, name="home"),
    path("add/", supv.edit, name="add"),
    path("history/", supv.history, name="history"),
    path("<int:pk>/", supv.edit, name="edit"),
    path("<int:pk>/refill/", supv.refill, name="refill"),
    path("<int:pk>/delete/", supv.delete, name="delete"),
    path("log/<int:pk>/", supv.log, name="log"),
], "supplements")
cv = coach_views
coach = ([
    path("", cv.home, name="home"),
    path("review/", cv.review, name="review"),
    path("ask/", cv.ask, name="ask"),
    path("answer/<int:pk>/", cv.answer, name="answer"),
    path("answer/<int:pk>/retry/", cv.retry, name="retry"),
    path("answer/<int:pk>/cancel/", cv.cancel, name="cancel"),
    path("answer/<int:pk>/save/", cv.save, name="save"),
    path("answer/<int:pk>/discard/", cv.discard, name="discard"),
    path("saved/<int:pk>/delete/", cv.saved_delete, name="saved_delete"),
    path("proposal/<int:pk>/", cv.proposal, name="proposal"),
    path("proposal/<int:pk>/decide/", cv.decide, name="decide"),
], "coach")
ai = ([
    path("", cv.ai_home, name="home"),
    path("off/", cv.ai_off, name="off"),
    path("key/", cv.ai_key, name="key"),
    path("key/test/", cv.ai_key_test, name="key_test"),
    path("key/remove/", cv.ai_key_remove, name="key_remove"),
    path("key/cancel/", cv.ai_key_cancel, name="key_cancel"),
    path("key/limit/", cv.ai_key_limit, name="key_limit"),
    path("consent/", cv.ai_consent, name="consent"),
    path("apps/", cv.ai_external, name="external"),
    path("apps/<int:pk>/revoke/", cv.ai_revoke, name="revoke"),
], "ai")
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
    path("optional/schema/", wv.import_schema, name="optional_schema"),
    path("optional/<str:token>/", wv.import_preview, name="optional_preview"),
    path("optional/<str:token>/apply/", wv.import_apply, name="optional_apply"),
], "data")

photos = ([
    path("", pv.journal, name="journal"),
    path("new/", pv.new, name="new"),
    path("compare/", pv.compare, name="compare"),
    path("repeat/", pv.schedule, name="schedule"),
    path("check-in/<int:pk>/", pv.checkin, name="checkin"),
    path("check-in/<int:pk>/add/", pv.add, name="add"),
    path("check-in/<int:pk>/delete/", pv.delete_checkin, name="delete_checkin"),
    path("drive/connect/", pv.drive_connect, name="drive_connect"),
    path("drive/callback/", pv.drive_callback, name="drive_callback"),
    path("drive/disconnect/", pv.drive_disconnect, name="drive_disconnect"),
    path("drive/token/", pv.drive_token, name="drive_token"),
    path("photo/<uuid:pk>/delete/", pv.delete_photo, name="delete_photo"),
], "photos")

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
    path("plan/status", api.plan_status, name="plan_status"),
    path("devices/pair", health_api.pair, name="device_pair"),
    path("devices/disconnect", health_api.disconnect, name="device_disconnect"),
    path("health/samples", health_api.samples, name="health_samples"),
    path("health/status", health_api.status, name="health_status"),
    path("health/preferences", health_api.preferences, name="health_preferences"),
    path("health/workouts", health_api.workouts, name="health_workouts"),
], "api")

# AI apps over MCP (#6). Each is a 404 unless AI and the connector are on. Namespaced as django-oauth-toolkit expects,
# so its metadata views can reverse them.
oauth_patterns = ([
    path(".well-known/oauth-authorization-server", connector_oauth.server_metadata, name="oauth-server-metadata"),
    path(".well-known/oauth-protected-resource", connector_oauth.resource_metadata, name="oauth-resource-metadata"),
    path(".well-known/oauth-protected-resource/<path:resource_path>", connector_oauth.resource_metadata,
         name="oauth-resource-metadata-path"),
    path("o/authorize/", connector_oauth.authorize, name="authorize"),
    path("o/token/", connector_oauth.token, name="token"),
    path("o/revoke_token/", connector_oauth.revoke, name="revoke-token"),
    path("o/register/", connector_oauth.register, name="dcr-register"),
], "oauth2_provider")

urlpatterns = [
    path("", include(oauth_patterns)),
    path("mcp", connector_mcp.endpoint, name="mcp"),
    path("", core.home, name="home"),
    path("program/", core.program, name="program"),
    path("program/shared/<slug:key>/", shv.detail, name="shared_program"),
    path("program/shared/<slug:key>/file/", shv.download, name="shared_program_file"),
    path("exercises/", core.exercises, name="exercises"),
    path("exercises/<slug:slug>/", core.exercise, name="exercise"),
    path("equipment/", core.equipment, name="equipment"),
    path("privacy/", core.privacy, name="privacy"),
    path("safety/", core.safety, name="safety"),
    path("terms/", core.terms, name="terms"),
    path("health", core.health, name="health"),
    path("contact/", launch.contact, name="contact"),
    path("analytics/", launch.analytics_preferences, name="analytics_preferences"),
    path("analytics/choice/", launch.analytics_choice, name="analytics_choice"),
    path("app.webmanifest", core.web_manifest, name="web_manifest"),
    path("robots.txt", launch.robots, name="robots"),
    path("sitemap.xml", launch.sitemap, name="sitemap"),

    path("account/signup/", acc.signup, name="signup"),
    path("account/terms/", acc.accept_terms, name="accept_terms"),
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
    path("app/plan/year/", tv.year_ahead, name="year"),
    path("app/program/", prv.home, name="own_program"),
    path("app/program/questions/", prv.questions, name="own_program_questions"),
    path("app/program/load/", prv.load, name="own_program_load"),
    path("app/program/preview/", prv.preview, name="own_program_preview"),
    path("app/program/start/", prv.start, name="own_program_start"),
    path("app/program/leave/", prv.leave, name="own_program_leave"),
    path("app/program/discard/", prv.discard, name="own_program_discard"),
    path("app/program/file/", prv.download, name="own_program_file"),
    path("app/program/format/", prv.file_format, name="own_program_format"),
    path("app/program/exercise/<int:pk>/", prv.exercise, name="own_program_exercise"),
    path("app/program/share/", shv.share, name="share_program"),
    path("app/program/share/<slug:key>/withdraw/", shv.withdraw, name="withdraw_program"),
    path("app/program/use/<slug:key>/", shv.use, name="use_shared_program"),
    path("app/plan/adjust/", tv.plan_adjust, name="plan_adjust"),
    path("app/progress/", tv.progress, name="progress"),
    path("app/progress/test/", tv.log_test, name="log_test"),
    path("app/alcohol/", include(alcohol)),
    path("app/progress/measurements/", include(measurements)),
    path("app/history/", tv.history, name="history"),
    path("app/profile/", sv.profile, name="profile"),
    path("app/profile/goal/", sv.goal, name="settings_goal"),
    path("app/profile/equipment/", sv.equipment, name="settings_equipment"),
    path("app/profile/equipment/indoor/", sv.indoor_equipment, name="settings_indoor"),
    path("app/profile/full-body/", sv.full_body, name="settings_full_body"),
    path("app/profile/safety/", sv.safety_answers, name="settings_safety"),
    path("app/profile/schedule/", sv.schedule_settings, name="settings_schedule"),
    path("app/profile/reminders/", sv.reminders, name="settings_reminders"),
    path("app/profile/features/", wv.features, name="settings_features"),
    path("app/profile/review/", sv.review, name="settings_review"),
    path("app/profile/review/decide/", sv.review_decide, name="settings_review_decide"),
    path("app/profile/delete/", acc.delete_account, name="delete_account"),
    path("app/photos/", include(photos)),
    path("app/workout/", include(workouts)),
    path("app/schedule/", include(schedule)),
    path("app/videos/", include(videos)),
    path("api/v1/", include(api_v1)),
    path("app/community/", include("community.urls")),
    path("app/coach/", include(coach)),
    path("app/profile/ai/", include(ai)),
    path("app/support/", include(support)),
    path("app/day/", include(wellness)),
    path("app/meals/", include(nutrition)),
    path("app/supplements/", include(supplements)),
    path("app/data/features/delete/", wv.delete_stored, name="features_delete"),
    path("app/data/", include(data)),
    path("app/data/health/", include(health)),
    path("app/support-project12/", include(donations)),
    path("stripe/webhook/", donate.webhook, name="stripe_webhook"),
    path("hooks/community-mail/", community_inbound.webhook, name="community_mail"),

    path("admin/", admin.site.urls),
]
