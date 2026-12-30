from django.urls import path

from . import views as v

app_name = "community"
urlpatterns = [
    path("", v.index, name="index"),
    path("<slug:space>/", v.home, name="home"),
    path("<slug:space>/join/", v.join, name="join"),
    path("<slug:space>/guidelines/", v.guidelines, name="guidelines"),
    path("<slug:space>/new/", v.new, name="new"),
    path("<slug:space>/notices/", v.notices, name="notices"),
    path("<slug:space>/settings/", v.settings, name="settings"),
    path("<slug:space>/ask/", v.ask, name="ask"),
    path("<slug:space>/leave/", v.leave, name="leave"),
    path("<slug:space>/show/<slug:uid>/", v.unhide, name="unhide"),
    path("<slug:space>/topic/<slug:uid>/", v.topic, name="topic"),
    path("<slug:space>/topic/<slug:uid>/reply/", v.reply, name="reply"),
    path("<slug:space>/topic/<slug:uid>/follow/", v.follow, name="follow"),
    path("<slug:space>/topic/<slug:uid>/mark/", v.mark, name="mark"),
    path("<slug:space>/post/<slug:uid>/", v.post, name="post"),
    path("<slug:space>/post/<slug:uid>/edit/", v.edit, name="edit"),
    path("<slug:space>/post/<slug:uid>/delete/", v.delete, name="delete"),
    path("<slug:space>/post/<slug:uid>/react/", v.react, name="react"),
    path("<slug:space>/post/<slug:uid>/hide/", v.hide, name="hide"),
    path("<slug:space>/post/<slug:uid>/report/", v.report, name="report"),
    path("<slug:space>/post/<slug:uid>/remove/", v.remove, name="remove"),
    path("<slug:space>/post/<slug:uid>/restore/", v.restore, name="restore"),
    path("<slug:space>/reports/", v.reports, name="reports"),
    path("<slug:space>/reports/dismiss/", v.dismiss, name="dismiss"),
    path("<slug:space>/reports/pass/", v.pass_up, name="pass_up"),
    path("<slug:space>/member/<slug:uid>/", v.member, name="member"),
]
