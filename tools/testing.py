"""Run every test, and the ones that fail once more, each in a process of its own.

    python -m tools.testing [names of tests]

A window test that fails can leave a window open that the next ones trip over, and a few time animations, which a busy PC can't
always keep up with. What fails twice, on its own the second time, is really broken.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LONGEST = 40 * 60  # seconds for all of them
ONE = 180


def failed(output: str) -> list[str]:
    """The tests that failed, by the names unittest gives them."""
    names = re.findall(r"^(?:FAIL|ERROR): \w+ \((tests\.[\w.]+)\)", output, re.M)
    return list(dict.fromkeys(names))


def main(argv: list[str]) -> int:
    names = argv or ["discover", "-s", "tests", "-t", "."]
    run = [sys.executable, "-X", "utf8", "-X", "faulthandler", "-W", "ignore", "-m", "unittest"]
    try:
        first = subprocess.run([*run, *names], cwd=ROOT, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                               timeout=LONGEST)
    except subprocess.TimeoutExpired as e:
        print((e.stderr or b"").decode("utf-8", "replace")[-6000:] if isinstance(e.stderr, bytes) else (e.stderr or "")[-6000:])
        print("The tests didn't finish in time.")
        return 1
    print(first.stderr[-200:].strip())
    if first.returncode == 0:
        return 0
    again = failed(first.stderr)
    crash = re.search(r"^(?:Fatal Python error|Windows fatal exception)", first.stderr, re.M)
    if not again or "Ran " not in first.stderr[-400:]:
        log = Path(tempfile.gettempdir()) / "downstream-tests.txt"
        log.write_text(first.stderr, encoding="utf-8")
        print(f"The tests stopped midway ({first.returncode}); all they said is in {log}")
        print(first.stderr[crash.start():crash.start() + 6000] if crash else first.stderr[-6000:])
        return first.returncode or 1
    print(f"{len(again)} failed. Once more, one at a time:")
    broken = []
    for name in again:
        try:
            second = subprocess.run([*run, name], cwd=ROOT, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=ONE)
            ok, output = second.returncode == 0, second.stderr
        except subprocess.TimeoutExpired:
            ok, output = False, "It didn't finish."
        print(f"  {'passes' if ok else 'FAILS '}  {name}")
        if not ok:
            broken.append(name)
            print(output[-3000:])
    print(f"{len(broken)} broken" if broken else "All of them pass on their own.")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
