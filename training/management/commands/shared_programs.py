from django.core.management.base import BaseCommand, CommandError

from training.models import SharedProgram


class Command(BaseCommand):
    help = "List the programs members made public, or hide or show one: shared_programs | shared_programs hide <id> | shared_programs show <id>"

    def add_arguments(self, parser):
        parser.add_argument("action", nargs="?", default="list", choices=["list", "hide", "show"])
        parser.add_argument("id", nargs="?", type=int)

    def handle(self, *args, action, id, **options):
        if action != "list":
            if id is None:
                raise CommandError(f"Which one? shared_programs {action} <id>. The ids are in the list: shared_programs")
            x = SharedProgram.objects.filter(pk=id).first()
            if x is None:
                raise CommandError(f"There is no shared program {id}. The ids are in the list: shared_programs")
            SharedProgram.objects.filter(pk=id).update(hidden=action == "hide")
            self.stdout.write(f"{id} \"{x}\" by {x.alias} is " + ("hidden. It stays hidden when its owner shares it again." if action == "hide" else "public."))
            return
        rows = SharedProgram.objects.select_related("owner")
        for x in rows:
            state = "hidden" if x.hidden else "public" if x.owner.is_active else "closed account"
            self.stdout.write(f"{x.pk:>5}  {state:<7} {x.updated_at:%Y-%m-%d}  \"{x}\" by {x.alias}: {x.description[:80]}")
        if not rows:
            self.stdout.write("No shared programs.")
