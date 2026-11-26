"""Other languages.

Text in the interface goes through tr() (or ntr(), where a number decides the wording), which looks it up in
the chosen language's table and falls back to the English. The English text is the key, as with gettext, so
the code stays readable and a text nobody has translated yet simply shows in English:

    tr("Pause all")
    tr("Stop “{name}”", name=queue)                # values go in after the lookup, so a translation can move them
    ntr("{n} download", "{n} downloads", count)    # n is filled in as well

Text written down before a language is chosen, such as a table at the top of a module, is marked with N_(),
which changes nothing but lets tools/strings.py find it. It's translated where it's shown, with tr(text).

A language is a JSON file in downstream/locales named by its code (de.json, pt-BR.json):

    {"name": "Deutsch", "plural": "one_other",
     "strings": {"Pause all": "Alle anhalten", "{n} download": ["{n} Download", "{n} Downloads"]}}

A plural entry, keyed by the English singular, has one form for each group of its language's plural rule
(see PLURALS). `python -m tools.strings` writes the list of every text there is to translate, and says for
each language which are missing and which are no longer used.

"pseudo" is a made-up language for testing: each text comes out accented, longer and in brackets. Text that
doesn't go through tr() stands out in plain English, and so does a layout with no room for longer words.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

ENGLISH = "en"
PSEUDO = "pseudo"
MAX_TABLE = 4 * 1024 * 1024  # bytes: a table bigger than this is someone's mistake

# Which form of a plural each number takes, by the rules languages follow (from Unicode's CLDR).
PLURALS: dict[str, Callable[[int], int]] = {
    # English, German, Dutch, Swedish, Spanish, Italian, Greek...: [1 file, 2 files]
    "one_other": lambda n: 0 if n == 1 else 1,
    # French, Brazilian Portuguese: 0 and 1 take the singular
    "one_upto_1": lambda n: 0 if n in (0, 1) else 1,
    # Chinese, Japanese, Korean, Vietnamese, Thai: one form for every number
    "none": lambda n: 0,
    # Russian, Ukrainian, Belarusian: [1, 21, 31...] [2-4, 22-24...] [0, 5-20, 25-30...]
    "east_slavic": lambda n: 0 if n % 10 == 1 and n % 100 != 11 else
    1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2,
    # Polish: [1] [2-4, 22-24...] [0, 5-21, 25-31...]
    "polish": lambda n: 0 if n == 1 else 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2,
    # Czech, Slovak: [1] [2-4] [0, 5 and up]
    "czech": lambda n: 0 if n == 1 else 1 if 2 <= n <= 4 else 2,
}

LOCALES = Path(getattr(sys, "_MEIPASS", "")) / "downstream" / "locales" if getattr(sys, "frozen", False) \
    else Path(__file__).resolve().parent / "locales"

_code = ENGLISH
_strings: dict[str, str | list[str]] = {}
_rule: Callable[[int], int] = PLURALS["one_other"]


def N_(text: str) -> str:
    """Marks text to translate that's written down before a language is chosen (it's translated with tr()
    where it's shown). Changes nothing."""
    return text


def tr(text: str, /, **values) -> str:
    """The text in the chosen language (the English if it has no translation), with the values filled in."""
    found = _strings.get(text)
    if isinstance(found, list):  # a plural entry used without a number: its first form
        found = found[0] if found else None
    out = found if isinstance(found, str) and found else text
    if _code == PSEUDO:
        out = _pseudo(text)
    return _fill(out, values, text)


def ntr(one: str, other: str, n: int, /, **values) -> str:
    """The wording for a number of things: tr() of `one` or `other` in English, and in another language the
    form its plural rule picks for n. {n} is filled in with the number."""
    values.setdefault("n", n)
    english = one if n == 1 else other
    forms = _strings.get(one)
    if isinstance(forms, str):
        forms = [forms]
    if isinstance(forms, list) and forms and all(isinstance(f, str) and f for f in forms):
        out = forms[min(_rule(n), len(forms) - 1)]
    else:
        out = english
    if _code == PSEUDO:
        out = _pseudo(english)
    return _fill(out, values, english)


def _fill(text: str, values: dict, english: str) -> str:
    if not values:
        return text
    try:
        return text.format(**values)
    except (KeyError, IndexError, ValueError, AttributeError):
        if text is not english:  # a translation with a mistake in its {...}: the English, rather than nothing
            log.warning("Translation of %r doesn't fit its values", english)
            try:
                return english.format(**values)
            except (KeyError, IndexError, ValueError, AttributeError):
                pass
        return text


def current() -> str:
    """The code of the language in use ("en" for English)."""
    return _code


def set_language(wanted: str = "auto") -> str:
    """Use a language: its code, or "auto" for Windows' own (English when there's no table for it). Returns the
    code now in use. Text already on screen stays as it was: windows show the new language when built again."""
    global _code, _strings, _rule
    wanted = (wanted or "auto").strip()
    if wanted == PSEUDO:
        _code, _strings, _rule = PSEUDO, {}, PLURALS["one_other"]
        return _code
    if wanted.lower() == "auto":
        from .winapi import ui_language

        wanted = ui_language()
    code = match(wanted, [c for c, _ in available()])
    table = _load(code) if code != ENGLISH else None
    if table is None:
        code, table = ENGLISH, {"strings": {}, "plural": "one_other"}
    _code, _strings, _rule = code, table["strings"], PLURALS[table["plural"]]
    return _code


def match(wanted: str, codes: list[str]) -> str:
    """The best of `codes` for a language code: the same one, else the same language (de-AT gets de, and pt
    gets pt-BR when that's all there is), else English."""
    wanted = (wanted or "").replace("_", "-").strip().lower()
    by_lower = {c.lower(): c for c in codes}
    if wanted in by_lower:
        return by_lower[wanted]
    base = wanted.split("-")[0]
    if base in by_lower:
        return by_lower[base]
    for c in codes:
        if c.lower().split("-")[0] == base and base:
            return c
    return ENGLISH


def available() -> list[tuple[str, str]]:
    """[(code, name)]: English first, then each language there's a table for, by its name."""
    found = []
    try:
        files = sorted(LOCALES.glob("*.json"))
    except OSError:
        files = []
    for path in files:
        if path.stem.startswith("_") or path.stem in (ENGLISH, PSEUDO):
            continue
        table = _load(path.stem)
        if table is not None:
            found.append((path.stem, table["name"]))
    return [(ENGLISH, "English")] + sorted(found, key=lambda item: item[1].casefold())


def _load(code: str) -> dict | None:
    """A language's table, checked: {"name", "plural", "strings"}. None if it's missing or can't be used."""
    if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", code or ""):
        return None
    path = LOCALES / f"{code}.json"
    try:
        if path.stat().st_size > MAX_TABLE:
            log.warning("Language table %s is too big to load", path.name)
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.warning("Language table %s can't be read: %s", path.name, e)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("strings"), dict):
        log.warning("Language table %s has no strings", path.name)
        return None
    strings = {k: v for k, v in data["strings"].items() if isinstance(k, str) and (
        (isinstance(v, str) and v) or (isinstance(v, list) and v and all(isinstance(f, str) and f for f in v)))}
    name = data.get("name") if isinstance(data.get("name"), str) and data.get("name").strip() else code
    plural = data.get("plural") if data.get("plural") in PLURALS else "one_other"
    return {"name": name.strip(), "plural": plural, "strings": strings}


# ---------------------------------------------------------------------- the pseudo-language

_ACCENTED = str.maketrans("AaCcEeIiNnOoSsUuYyZz", "ÅåÇçÉéÎîÑñÖöŠšÜüÝýŽž")


def _pseudo(text: str) -> str:
    """'Pause all' -> '[Påüšé åll ~~~]': the letters accented, {values} left alone, a third longer."""
    if not text.strip():
        return text
    parts = re.split(r"(\{[^{}]*\})", text)
    body = "".join(p if p.startswith("{") and p.endswith("}") else p.translate(_ACCENTED) for p in parts)
    return f"[{body} {'~' * max(1, len(text) // 3)}]"
