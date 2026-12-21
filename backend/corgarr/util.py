import re

_SECRET = re.compile(r"(api_?key|apikey|token|password|passkey|passwd)=[^&\s'\"]+", re.I)
_MDN = re.compile(r"\s*For more information check:\s*\S+")


def safe_error(exc: BaseException | str) -> str:
    """An error as text that is safe to show or store.

    HTTP libraries put the request address in their messages, and for ComicVine,
    Jackett and Prowlarr that address holds the API key.
    """
    text = _MDN.sub("", _SECRET.sub(r"\1=(hidden)", str(exc)))
    return text[:400]
