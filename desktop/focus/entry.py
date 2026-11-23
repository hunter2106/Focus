"""
Finding this project's own commands, whether installed or run from a checkout.

The GUI has to launch the overlay and run focusctl, and those live in
/opt/focus/bin after an install and nowhere at all before one. Resolving it
here, once, keeps that awkwardness out of the window code and makes it
testable without a GUI.
"""

from __future__ import annotations

import pathlib
import sys

INSTALLED_BIN = pathlib.Path("/opt/focus/bin")
PACKAGE_ROOT = str(pathlib.Path(__file__).resolve().parent.parent)


def command(name: str, module: str, root: str = PACKAGE_ROOT) -> list[str]:
    """
    How to run one of this project's entry points.

    Prefers the installed wrapper, because that is the root owned copy and the
    only one a privileged action should ever run. Falls back to the interpreter
    with this package's own directory on the path, so the GUI works from a
    checkout during development without pretending it is installed.
    """
    installed = INSTALLED_BIN / name
    if installed.is_file():
        return [str(installed)]
    return [
        sys.executable,
        "-c",
        f"import sys; sys.path.insert(0, {root!r}); "
        f"from focus.{module} import main; sys.exit(main())",
    ]


def focusctl(root: str = PACKAGE_ROOT) -> list[str]:
    return command("focusctl", "cli", root)


def overlay(root: str = PACKAGE_ROOT) -> list[str]:
    return command("focus-overlay", "overlay", root)


def is_installed() -> bool:
    return (INSTALLED_BIN / "focusctl").is_file()
