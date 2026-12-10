#!/usr/bin/env python3
"""
Run the suite with every module in a process of its own.

The README said twice that this was the answer and that it was not done. It
is the answer to two separate things.

The first is CI. The window tests skip there because the runner has no
PyGObject and no display; installing both would run them and would also bring
the toolkit's aborts into the build that gates a release, which is why they
have stayed skipped.

The second is the abort itself. The suite went down with a segfault now and
then, and there turned out to be two causes rather than one. The AT-SPI
accessibility bridge was the first and is dealt with in __init__.py. The
second is GTK's own:

    Gtk:ERROR:gtkcssnode.c:319:lookup_in_global_parent_cache:
    assertion failed: (node->cache == NULL)

That cache is global to the process and keyed on style nodes, so it is not
something a test can clean up after itself: destroying the window does not
empty it. Building and destroying several dozen windows in one process is
what trips it, and the only reliable fix is to stop doing that. A process per
module means the window modules get a handful of windows each instead of all
of them landing in one interpreter, and a module that does crash takes its
own process down instead of the whole run.

Every module, not a list of the ones that touch the toolkit. A list would be
a second place to record which modules draw, it would be wrong the first time
somebody added a window test to a module that had none, and nothing would
say so. The cost is one interpreter start per module, a few seconds across
the suite, which is less than the cost of a run that has to be repeated.

    python3 tests/run.py            every module
    python3 tests/run.py overlay    only the modules whose name contains it
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent

RAN = re.compile(r"^Ran (\d+) test", re.MULTILINE)
SKIPPED = re.compile(r"skipped=(\d+)")


def modules(pattern: str = "") -> list[str]:
    found = sorted(path.stem for path in HERE.glob("test_*.py"))
    return [name for name in found if pattern in name]


def run(name: str) -> tuple[int, int, bool, str]:
    """(tests run, skipped, whether it passed, what it said when it did not)."""
    result = subprocess.run(
        [sys.executable, "-m", "unittest", f"tests.{name}"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    output = result.stdout + result.stderr
    match = RAN.search(output)
    count = int(match.group(1)) if match else 0
    skips = SKIPPED.search(output)
    if result.returncode == 0:
        return count, int(skips.group(1)) if skips else 0, True, ""
    if result.returncode < 0 or result.returncode == 139:
        # A signal, not a failing assertion. Said plainly, because a crash
        # reported as "tests failed" sends you looking for a bug in the code
        # under test rather than at the toolkit.
        return count, 0, False, f"crashed with signal {abs(result.returncode)}"
    return count, int(skips.group(1)) if skips else 0, False, output.strip()


def main(argv: list[str]) -> int:
    pattern = argv[1] if len(argv) > 1 else ""
    names = modules(pattern)
    if not names:
        print(f"No test module matches {pattern!r}", file=sys.stderr)
        return 2
    total, skipped, broken = 0, 0, []
    for name in names:
        count, skips, passed, why = run(name)
        total += count
        skipped += skips
        if not passed:
            broken.append((name, why))
            print(f"FAILED {name}", file=sys.stderr)
    print(f"Ran {total} tests in {len(names)} processes"
          f"{f', {skipped} skipped' if skipped else ''}")
    if not broken:
        print("OK")
        return 0
    for name, why in broken:
        print(f"\n=== {name} ===\n{why}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
