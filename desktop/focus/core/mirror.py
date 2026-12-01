"""
Which page an application on the laptop stands for.

The phone can already follow the browser: the extension says which tab is
active and the phone opens it. This is the other half, for the things that
are not a browser. Switch to the Claude desktop app and the phone should be
on claude.ai, because the app and the page are the same thing wearing
different clothes.

The map is yours, in `~/.config/focus/allowlist.json`, because only you know
which of your applications has a web version worth opening:

    "mirror": {
      "claude-desktop": "https://claude.ai",
      "Obsidian": "https://obsidian.md"
    }

The key is the name the accessibility bus gives the application, which is
usually the binary rather than the pretty name. `focusctl apps` prints what
it sees, so the name can be copied rather than guessed.

Everything here is a function over values. Reading the config, listening for
focus changes and talking to the daemon happen elsewhere; this decides what
a name means, which is the part with judgement in it.
"""

from __future__ import annotations

from typing import Any, Mapping

#: The most entries worth keeping. Far past any real use, and bounded so a
#: hand edited config cannot make the lookup unbounded work.
MAX_MAPPINGS = 100

#: Schemes a mapping may point at. The same two the tabs use, for the same
#: reason: this url is opened on the phone without being asked about.
ALLOWED_SCHEMES = ("http://", "https://")


def read_mirror_map(raw: Any) -> dict[str, str]:
    """
    The app to url map from a parsed config, or an empty one.

    Never raises. A config with no map, a broken map, or a map full of
    rubbish all mean the same thing to the caller: nothing to mirror, and
    the browser remains the only thing the phone follows.

    Keys are matched without case, because the accessibility bus is not
    consistent about it between applications and nobody should have to
    discover that by their mapping silently not working.
    """
    if not isinstance(raw, Mapping):
        return {}
    section = raw.get("mirror")
    if not isinstance(section, Mapping):
        return {}
    found: dict[str, str] = {}
    for name, url in section.items():
        app = " ".join(str(name or "").split()).lower()
        target = str(url or "").strip()
        if not app or not target.lower().startswith(ALLOWED_SCHEMES):
            continue
        found[app] = target
        if len(found) >= MAX_MAPPINGS:
            break
    return found


def url_for_app(app: str, mirror_map: Mapping[str, str]) -> str:
    """
    Where this application points, or empty.

    Matched on the whole name without case rather than by substring. A
    substring match reads as helpful and is how "Code" would claim both your
    editor and every application with those four letters in its name, and
    the cost of a wrong match here is the phone opening a page you did not
    ask for.
    """
    return mirror_map.get(" ".join(str(app or "").split()).lower(), "")


def same_site(a: str, b: str) -> bool:
    """
    Whether two urls are the same host, ignoring scheme and path.

    Compared on the host alone rather than by prefix, because a prefix
    match treats https://claude.ai.evil.test as part of claude.ai, and the
    thing being decided is which of two pages the phone opens.
    """
    return bool(_host(a)) and _host(a) == _host(b)


def _host(url: str) -> str:
    text = str(url or "").strip().lower()
    for scheme in ALLOWED_SCHEMES:
        if text.startswith(scheme):
            text = text[len(scheme):]
            break
    else:
        return ""
    host = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    # Credentials and ports are not part of which site this is, and a url
    # with an @ in the authority is the oldest trick for making one site
    # look like another.
    return host.rsplit("@", 1)[-1].split(":", 1)[0]


def url_for_focus(app: str, mirror_map: Mapping[str, str], task_url: str = "") -> str:
    """
    The page to mirror when this application comes to the front.

    The application's own mapping is the base: Claude's desktop app means
    claude.ai. A task may name a page of its own, and when that page is on
    the same site it wins, because "the Claude app" and "the conversation I
    am working in" are the same screen and the conversation is the more
    useful of the two to arrive at.

    Same site rather than unconditionally, so that having a Claude chat on
    today's task does not send you there every time you switch to your
    editor. A task's page replaces the app's page; it does not become the
    answer for every app.
    """
    base = url_for_app(app, mirror_map)
    if not base:
        return ""
    target = str(task_url or "").strip()
    if target and same_site(target, base):
        return target
    return base
