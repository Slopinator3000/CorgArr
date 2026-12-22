"""Settings an installed Suwayomi source has of its own, such as a server address or a login.

Suwayomi names a setting by its place in the list, and one change can move the others: a login
mode can bring up a password. Here they go by key, and the place is looked up before each change.
"""
import re
import threading

from ..config import MASK
from .suwayomi import Suwayomi

# Suwayomi's type: what CorgArr calls it, the field of its value, and how a change is sent.
TYPES = {
    "SwitchPreference": ("toggle", "on", "switchState", "Boolean"),
    "CheckBoxPreference": ("toggle", "on", "checkBoxState", "Boolean"),
    "EditTextPreference": ("text", "text", "editTextState", "String"),
    "ListPreference": ("choice", "text", "listState", "String"),
    "MultiSelectListPreference": ("choices", "many", "multiSelectState", "[String!]"),
}
# Suwayomi does not say which texts are secret, so the name has to tell. An OPDS address ends in the API key.
_SECRET = re.compile(r"passw|passphrase|token|secret|api[\s_-]?key|opds|cookie|contrase|senha|mot de passe|парол", re.I)
_lock = threading.Lock()  # a place in the list holds only until the next change


class Invalid(ValueError):
    """A value the setting cannot have. Nothing was changed."""


def _name(pref: dict) -> str:
    return pref["title"] or pref["key"] or ""


def _value(pref: dict):
    return pref[TYPES[pref["__typename"]][1]]


def _is_secret(pref: dict) -> bool:
    return pref["__typename"] == "EditTextPreference" and bool(_SECRET.search(f"{pref['key']} {pref['title']}"))


def _shown(pref: dict) -> dict:
    kind, value, secret = TYPES[pref["__typename"]][0], _value(pref), _is_secret(pref)
    options = [{"value": v, "label": label} for v, label in zip(pref.get("entryValues") or [], pref.get("entries") or [])]
    chosen = next((o["label"] for o in options if o["value"] == value), "") if kind == "choice" else value if kind == "text" else ""
    # Many sources repeat the value below the name. The form shows it already, and a password has to stay hidden.
    notes = []
    for text in (pref.get("summary"), pref.get("dialogMessage")):
        text = (text or "").replace("%s", chosen if kind == "choice" else "%s").strip()  # Android puts the choice there
        if secret and value and (value.strip() in text or not text.strip("*•●")):
            continue  # stars tell how long it is
        if text and text not in (chosen, _name(pref), *notes):
            notes.append(text)
    lines = kind == "text" and not secret and ("\n" in (value or "") or bool(re.search(r"\b(?:per|each|every|new) line\b", " ".join(notes), re.I)))
    return {"key": pref["key"], "label": _name(pref), "help": "\n".join(notes), "kind": kind if pref["key"] else "note",
            "value": MASK if secret and value else value, "secret": secret, "lines": lines, "options": options, "enabled": pref["enabled"]}


def _show(source: dict) -> dict:
    return {"id": source["id"], "name": source["displayName"], "settings": [_shown(p) for p in source["preferences"] if p["visible"]]}


def read(sw: Suwayomi, source_id: str) -> dict:
    with _lock:
        return _show(sw.preferences(source_id))


def _check(pref: dict, value) -> None:
    kind = TYPES[pref["__typename"]][0]
    fits = {"toggle": isinstance(value, bool), "text": isinstance(value, str),
            "choice": isinstance(value, str) and value in (pref.get("entryValues") or []),
            "choices": isinstance(value, list) and set(value) <= set(pref.get("entryValues") or [])}[kind]
    if not fits:
        raise Invalid(f"“{_name(pref)}” cannot have this value")


def _same(a, b) -> bool:
    return set(a or []) == set(b or []) if isinstance(a, list) or isinstance(b, list) else a == b


def save(sw: Suwayomi, source_id: str, values: dict) -> dict:
    """Change the given settings, by key. Returns what the source has now, with the names of those it did not take."""
    with _lock:
        source = sw.preferences(source_id)
        known = {p["key"]: p for p in source["preferences"] if p["key"]}
        values = {k: v for k, v in values.items() if not (k in known and _is_secret(known[k]) and v == MASK)}
        for key, value in values.items():
            if key not in known:
                raise Invalid(f"This source has no setting “{key}”. Open its settings again.")
            _check(known[key], value)
        refused, changed = [], False
        for key in [k for k in known if k in values]:  # from top to bottom, as they stand in the form
            place, pref = next(((i, p) for i, p in enumerate(source["preferences"]) if p["key"] == key), (None, None))
            if pref and _same(_value(pref), values[key]):
                continue
            if not pref or not pref["enabled"]:  # an earlier change took it away
                refused.append(_name(pref or known[key]))
                continue
            _, _, field, gql_type = TYPES[pref["__typename"]]
            source = sw.set_preference(source_id, place, field, gql_type, values[key])
            changed = True
            now = next((p for p in source["preferences"] if p["key"] == key), None)
            if now and _same(_value(now), _value(pref)):
                refused.append(_name(pref))
        return _show(source) | {"refused": refused, "changed": changed}
