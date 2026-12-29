"""One look-up for every exercise a plan can name: the catalog's, and a member's own from their program (#66).

An own exercise is defined in the program file (`my-…`). When the program starts it becomes a private `Exercise` row, `own-<program>-…`,
that no public page, plan import or other member's plan can reach: `Exercise.objects` leaves those rows out.
"""
import contextlib
import contextvars
import functools

from . import catalog

LOCAL, STORED = "my-", "own-"
_file = contextvars.ContextVar("own_exercises", default=None)


def installed_slug(program_id, local):
    return f"{STORED}{program_id}-{local[len(LOCAL):]}"


def entry(slug, d):
    """A checked definition from a file in the catalog's shape."""
    from . import loads
    return {"slug": slug, "name": d["name"], "pattern": d["type"], "stage": 1, "unit": d["unit"], "per_side": d["each_side"],
            "equipment_any": loads.needs(d["weights"]), "equipment_all": d["equipment"], "overhead": d["overhead"],
            "default_rest_seconds": d["rest_seconds"], "loads": d["weights"], "own": True}


_starting = contextvars.ContextVar("starting_program", default=None)


@contextlib.contextmanager
def starting():
    """While a program starts, its exercises aren't committed yet. What is looked up then is forgotten at the end: if the start fails, the
    draft keeps its number, and another file with the same exercise IDs must not meet these definitions."""
    token = _starting.set({})
    try:
        yield
    finally:
        _starting.reset(token)


def _stored(slug):
    seen = _starting.get()
    if seen is None:
        return _committed(slug)
    if slug not in seen:
        seen[slug] = _read(slug)
    return seen[slug]


@functools.lru_cache(maxsize=2048)  # what is kept here never changes once a program has started
def _committed(slug):
    return _read(slug)


def _read(slug):
    from .models import Exercise
    e = Exercise.every.filter(slug=slug, program__isnull=False).first()
    if e is None:
        raise KeyError(slug)  # not cached
    return {"slug": slug, "name": e.name, "pattern": e.pattern, "stage": e.stage, "unit": e.unit, "per_side": e.per_side,
            "equipment_any": e.equipment_any, "equipment_all": e.equipment_all, "overhead": e.overhead,
            "default_rest_seconds": e.default_rest_seconds, "loads": e.takes, "own": True}


@contextlib.contextmanager
def using(definitions):
    """While a file is checked or previewed its own exercises can be looked up by their names in the file. Nothing is stored."""
    token = _file.set({d["id"]: entry(d["id"], d) for d in definitions or []})
    try:
        yield
    finally:
        _file.reset(token)


class Library(dict):
    def __missing__(self, slug):
        if isinstance(slug, str) and slug.startswith(LOCAL):
            return (_file.get() or {})[slug]
        if isinstance(slug, str) and slug.startswith(STORED):
            return _stored(slug)
        raise KeyError(slug)

    def get(self, slug, default=None):
        try:
            return self[slug]
        except KeyError:
            return default

    def __contains__(self, slug):
        return self.get(slug) is not None


EXERCISES = Library((e["slug"], e) for e in catalog.EXERCISES)


def takes(slug):
    """The kinds of weight an exercise can use: some of dumbbell, pair, kettlebell. Empty for one without."""
    return catalog.LOADED.get(slug) or tuple((EXERCISES.get(slug) or {}).get("loads") or ())
