import re

_SECRET = re.compile(r"(api_?key|apikey|token|password|passkey|passwd)=[^&\s'\"]+", re.I)
_HEADER = re.compile(r"(Unexpected char \S+ at \d+ in [\w-]+ value): .*", re.S)  # a mistyped key of a Suwayomi source
_MDN = re.compile(r"\s*For more information check:\s*\S+")


def safe_error(exc: BaseException | str) -> str:
    """An error as text that is safe to show or store.

    HTTP libraries put the request address in their messages, and for ComicVine,
    Jackett and Prowlarr that address holds the API key.
    """
    text = _HEADER.sub(r"\1", _MDN.sub("", _SECRET.sub(r"\1=(hidden)", str(exc))))
    return text[:400]
