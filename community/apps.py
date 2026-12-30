from django.apps import AppConfig


class CommunityConfig(AppConfig):
    name = "community"

    def ready(self):
        from accounts import terms

        from . import kinds, signals  # noqa: F401
        kinds.register("members", kinds.Members())
        terms.add_part(terms.Part("community", "2026-12-31", "the community", "project12/public/terms_community.html", kinds.any_on))
