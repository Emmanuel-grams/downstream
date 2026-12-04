"""The interface's text, for translating it.

    python -m tools.strings            write downstream/locales/_template.json and report on each language
    python -m tools.strings --check    the same report, failing on mistakes (as the tests do)

It finds every tr("..."), ntr("...", "...", n) and N_("...") in downstream/ (see downstream/i18n.py) and writes
them to _template.json, in the order they appear, for a translator to copy to a language's own file. For each
language it says how much is translated, what's missing, what's no longer used, and any translation whose
{values} don't match the English (a {value} the English doesn't have would show the English instead).
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "downstream"
LOCALES = SOURCE / "locales"
TEMPLATE = LOCALES / "_template.json"
FUNCTIONS = {"tr": 1, "N_": 1, "ntr": 2}  # how many leading arguments are text
# Where the windows' other texts are, written out in plain English (see ui/wording.py): all of these files' that read like
# something said, and what the others' errors say.
WINDOWS = ("ui",)
NOT_SAID = ("keys.py", "mp4.py", "ed25519.py", "settings_search.py", "wording.py", "theme.py", "fx.py", "touches.py", "logo.py", "accents.py", "drops.py", "cards.py", "chrome.py")
ERRORS = ("engine", "metalink.py", "install.py", "updates.py", "backup.py", "privacy.py", "quarantine.py", "incoming.py",
          "commands.py", "__main__.py")
NAMES_OF_THINGS = {"str | None", "tree headings", "Escape", "Return", "Prior", "Accent", "Danger", "Small", "Link", "Control", "Software", "Segoe UI", "EG Tessel", "Downstream", "Consolas", "Cascadia Mono", "Sam", "SHA256SUMS",
                   "Treeview", "search light", "search hint"}

_VALUE = re.compile(r"\{([^{}]*)\}")


def values_in(text: str) -> set[str]:
    """The {values} a text uses (their names, without any :format)."""
    return {m.group(1).split(":")[0].split("!")[0] for m in _VALUE.finditer(text.replace("{{", "").replace("}}", ""))}


def collect(source: Path = SOURCE) -> tuple[dict[str, dict], list[str]]:
    """Every text to translate: {english: {"plural": the English plural or None, "where": ["file:line", ...]}},
    and the calls whose text isn't written out (which no translator would see)."""
    found: dict[str, dict] = {}
    problems: list[str] = []
    for path in sorted(source.rglob("*.py")):
        rel = path.relative_to(source.parent).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        calls = sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call)), key=lambda n: (n.lineno, n.col_offset))
        for node in calls:
            name = node.func.id if isinstance(node.func, ast.Name) else \
                node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if name not in FUNCTIONS:
                continue
            where = f"{rel}:{node.lineno}"
            args = node.args[:FUNCTIONS[name]]
            if len(args) < FUNCTIONS[name] or not all(isinstance(a, ast.Constant) and isinstance(a.value, str)
                                                      for a in args):
                if name == "tr" and args and isinstance(args[0], ast.Name):
                    continue  # tr(text) of text marked with N_() where it was written down
                problems.append(f"{where}: {name}() needs its text written out, so it can be found to translate")
                continue
            english = args[0].value
            entry = found.setdefault(english, {"plural": None, "where": []})
            entry["where"].append(where)
            if name == "ntr":
                if entry["plural"] not in (None, args[1].value):
                    problems.append(f"{where}: {english!r} has two different plurals")
                entry["plural"] = args[1].value
    return found, problems


def _reads(text: str) -> bool:
    """It reads like something said, rather than an option's value, a style, an event or a pattern."""
    plain = _VALUE.sub("", text)
    if len(re.findall(r"[A-Za-z]", plain)) < 2 or text.strip() in NAMES_OF_THINGS:
        return False
    if re.search(r"^[<*#.\\\[(]|\(\?|\\[dwsSbn]|\.T[A-Z]|%[sd]|://|^--|\w+=\w|^[\w.-]+\.(py|json|exe|png|ico|txt|log|url|lnk)$", text):
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'’]+", plain)
    if re.match(r"\{\d\} [a-z]{4,}", text):
        return True
    if " " not in plain.strip() and not re.match(r"\s*[A-Z][a-z]+[a-z.…:?!]*\s*$", plain):
        return False
    return len(words) > 1 or bool(re.match(r"\W*[A-Z]", plain.strip()))


def _said(node) -> str | None:
    """A constant's or an f-string's text, its values as {0}, {1}…"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        n, out = 0, ""
        for v in node.values:
            if isinstance(v, ast.Constant):
                out += str(v.value).replace("{", "{{").replace("}", "}}")
            else:
                out, n = out + f"{{{n}}}", n + 1
        return out if n else None
    return None


def collect_plain(source: Path = SOURCE) -> dict[str, list[str]]:
    """The texts in plain English: {english: ["file:line", ...]}"""
    found: dict[str, list[str]] = {}
    for path in sorted(source.rglob("*.py")):
        rel = path.relative_to(source)
        windows = rel.parts[0] in WINDOWS and rel.name not in NOT_SAID
        if not windows and (rel.parts[0] not in ERRORS or rel.name in NOT_SAID):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        skip: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body and \
                    isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                skip.add(id(node.body[0].value))  # (what it says about itself)
            elif isinstance(node, ast.JoinedStr):
                skip.update(id(v) for v in node.values)
            elif isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in FUNCTIONS:
                    skip.update(id(a) for a in node.args)
                if name in ("log", "info", "debug", "exception", "compile", "fullmatch", "match", "search", "sub", "bind", "trace",
                            "getattr", "setattr", "startswith", "endswith", "split", "Thread", "strftime", "event_generate"):
                    for a in (*node.args, *(k.value for k in node.keywords)):
                        skip.update(id(x) for x in ast.walk(a))
            elif isinstance(node, ast.arg) and node.annotation is not None:
                skip.update(id(x) for x in ast.walk(node.annotation))
            elif isinstance(node, (ast.AnnAssign,)):
                skip.update(id(x) for x in ast.walk(node.annotation))
        nodes: list = []
        if windows:
            nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.Constant, ast.JoinedStr))]
        else:
            for n in ast.walk(tree):
                exc = n.exc if isinstance(n, ast.Raise) else n if isinstance(n, ast.Call) and (
                    getattr(n.func, "id", getattr(n.func, "attr", "")).endswith("Error") or
                    getattr(n.func, "attr", "") in ("_fail", "message_box", "error")) else None
                if isinstance(exc, ast.Call):
                    nodes += [x for a in exc.args[:1] for x in ast.walk(a) if isinstance(x, (ast.Constant, ast.JoinedStr))]
                elif isinstance(n, ast.Assign) and any(getattr(t, "id", "").isupper() for t in n.targets):
                    nodes += [x for x in ast.walk(n.value) if isinstance(x, ast.Constant)] if isinstance(n.value, (ast.Dict, ast.Constant)) else []
        for n in sorted(nodes, key=lambda n: (n.lineno, n.col_offset)):
            text = _said(n)
            if id(n) not in skip and text is not None and _reads(text):
                found.setdefault(text, []).append(f"downstream/{rel.as_posix()}:{n.lineno}")
    return found


def everything(source: Path = SOURCE) -> tuple[dict[str, dict], list[str]]:
    found, problems = collect(source)
    for text, where in collect_plain(source).items():
        found.setdefault(text, {"plural": None, "where": where, "plain": True})
    return found, problems


def template(found: dict[str, dict]) -> dict:
    return {"name": "", "plural": "one_other",
            "strings": {text: ["", ""] if info["plural"] is not None else "" for text, info in found.items()}}


def check_table(code: str, table: dict, found: dict[str, dict]) -> tuple[list[str], list[str], list[str]]:
    """(mistakes, missing, unused) for one language's table."""
    mistakes, missing = [], []
    strings = table.get("strings") if isinstance(table, dict) else None
    if not isinstance(strings, dict):
        return [f"{code}: no \"strings\""], list(found), []
    sys.path.insert(0, str(ROOT))
    try:
        from downstream.i18n import PLURALS
    finally:
        sys.path.pop(0)
    if table.get("plural", "one_other") not in PLURALS:
        mistakes.append(f"{code}: unknown plural rule {table.get('plural')!r} (one of {', '.join(PLURALS)})")
    for english, info in found.items():
        value = strings.get(english)
        if value in (None, "", [], ["", ""]):
            missing.append(english)
            continue
        allowed = values_in(english) | (values_in(info["plural"]) if info["plural"] else set()) | (
            {"n"} if info["plural"] else set())
        forms = value if isinstance(value, list) else [value]
        if not all(isinstance(f, str) for f in forms):
            mistakes.append(f"{code}: {english!r}: each translation must be text")
            continue
        for form in forms:
            extra = values_in(form) - allowed
            if extra:
                mistakes.append(f"{code}: {english!r}: the translation has {{{', '.join(sorted(extra))}}}, "
                                f"which the English doesn't")
            lost = values_in(english) - {"n"} - values_in(form)
            if lost and info["plural"] is None and not info.get("plain"):  # (some are only an English plural's s)
                mistakes.append(f"{code}: {english!r}: the translation leaves out {{{', '.join(sorted(lost))}}}")
    unused = [k for k in strings if k not in found]
    return mistakes, missing, unused


def main(argv: list[str]) -> int:
    found, problems = everything()
    LOCALES.mkdir(exist_ok=True)
    if "--check" not in argv:
        TEMPLATE.write_text(json.dumps(template(found), ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                            newline="\n")
        print(f"{len(found)} texts written to {TEMPLATE.relative_to(ROOT)}")
    for path in sorted(LOCALES.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            table = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            problems.append(f"{path.name}: not valid JSON ({e})")
            continue
        mistakes, missing, unused = check_table(path.stem, table, found)
        problems += mistakes
        done = len(found) - len(missing)
        print(f"{path.stem}: {done} of {len(found)} translated ({100 * done // max(1, len(found))}%)"
              + (f", {len(unused)} no longer used" if unused else ""))
        for text in missing[:10]:
            print(f"    missing: {text!r}")
        if len(missing) > 10:
            print(f"    ...and {len(missing) - 10} more")
    for p in problems:
        print(p)
    return 1 if problems and "--check" in argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
