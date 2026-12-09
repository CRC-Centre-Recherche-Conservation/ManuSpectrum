"""What counts as an empty stored value."""

EMPTY = (None, "", [], {})


def present(value):
    """Whether a stored value holds something (not ``None``, ``""``, ``[]`` or ``{}``)."""
    return value not in EMPTY
