import re

_SECRET_NAMES = frozenset(
    {
        "apikey",
        "accesstoken",
        "refreshtoken",
        "auth",
        "authorization",
        "cookie",
        "key",
        "password",
        "secret",
        "signature",
        "token",
    }
)
_SECRET_SUFFIXES = (
    "accesskey",
    "apikey",
    "password",
    "privatekey",
    "secret",
    "signature",
    "token",
)
_SECRET_PREFIXES = ("authorization", "bearer")


def is_secret_field(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", name.casefold())
    return (
        normalized in _SECRET_NAMES
        or normalized.endswith(_SECRET_SUFFIXES)
        or normalized.startswith(_SECRET_PREFIXES)
    )
