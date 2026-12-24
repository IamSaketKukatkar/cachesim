"""Exceptions that the command line turns into a one-line message."""


class CachesimError(Exception):
    """Base class for every expected failure."""


class InputError(CachesimError):
    """A trace file is missing, unreadable, unsupported, or (in strict mode) malformed."""


class UsageError(CachesimError):
    """A bad value was passed by the caller (cache size, policy name, column...)."""
