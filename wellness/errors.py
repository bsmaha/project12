"""What the services of an optional feature raise. Apart from wellness.services, so that a feature's own services can build on them."""


class Refused(Exception):
    """Understood, but not possible for this entry as it is now."""


class ModuleOff(Exception):
    """A write to a module this member has not turned on."""
