import uuid


def as_uuid(value):
    """The ``uuid.UUID`` *value* names (a UUID or its text in any form ``uuid.UUID`` reads), else ``None``."""
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None
