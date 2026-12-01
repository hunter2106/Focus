"""
The tabs open on the laptop, as something the phone can be told about.

The ask was "if I open Claude and an interview tab on the laptop, it should
open that on the phone too". The second half of that sentence turns out not to
be ours to give. Android has restricted background activity starts since
Android 10, and the documented exemptions do not include running a foreground
service; the one route that is allowed is an activity started from a
PendingIntent the system sent, such as a notification tap. So the phone cannot
open a page by itself. It can hold the list and open one the moment you ask,
which is a tap rather than nothing, and is the honest shape of the feature.

Everything here is a function over values: what counts as a tab worth
carrying, how many to carry, and how long a published list stays believable.
The browser extension does the collecting and the daemon does the holding,
and neither of them decides any of this.

What is deliberately not carried:

    anything that is not http or https   chrome://, file:// and extension
                                         pages are either useless on a phone
                                         or a local path worth not sending
    more than MAX_TABS                   a list nobody can read is not a
                                         list, and the cap is what stops a
                                         browser with 300 tabs filling the
                                         daemon's memory and the wire
    a title longer than TITLE_LIMIT      page titles are attacker controlled
                                         in the sense that any site sets its
                                         own, and an unbounded one travels
                                         to a phone and into a notification

None of it is written to disk. The daemon holds the latest set in memory
beside the progress report, for the same reason: it is a cache of something
the browser already knows, and a root owned copy of your open tabs on disk is
not a thing this project is going to create.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

#: How many tabs travel. Past this the list stops being readable on a phone
#: screen, and the point is to find the page you were on rather than to
#: reproduce the browser.
MAX_TABS = 40

#: Longest title carried, in characters. Cut rather than dropped, because a
#: long title is still the best name that page has.
TITLE_LIMIT = 120

#: Longest url carried. Well past any real page, and short enough that a
#: pathological one cannot be used to fill anything.
URL_LIMIT = 2_000

#: Schemes worth sending to a phone. Everything else is either local to that
#: machine or meaningless on another one.
ALLOWED_SCHEMES = ("http://", "https://")

#: How long a published list stays believable. The extension republishes on
#: every tab change and at least once a minute, so two minutes means a
#: browser that was closed stops being reported as open rather than leaving
#: yesterday's tabs on the phone for ever.
TABS_STALE_MS = 120_000


@dataclass(frozen=True)
class Tab:
    """One page: what it calls itself, and where it is."""

    title: str
    url: str

    @property
    def shown(self) -> str:
        """The title if it has one, otherwise the url. Never empty."""
        return self.title or self.url

    def to_dict(self) -> dict:
        return {"title": self.title, "url": self.url}


@dataclass(frozen=True)
class TabSet:
    """What was open when the browser last said, and when that was."""

    tabs: tuple[Tab, ...] = ()
    seen_wall_ms: int = 0

    #: The url of the tab in front of you, or empty.
    #:
    #: Separate from the list rather than a flag on a Tab, because the phone
    #: asks a different question of it: the list answers "where was I", and
    #: this answers "where am I", which is the one that drives mirroring. It
    #: is also allowed to be a url that is not in the list, since the list is
    #: capped and the active tab must never be the one that got cut.
    active: str = ""

    def __len__(self) -> int:
        return len(self.tabs)

    def fresh(self, now_wall_ms: int, stale_ms: int = TABS_STALE_MS) -> bool:
        """
        Whether this is still worth showing.

        A list from the future reads as not fresh. That is a machine whose
        clock moved, not a browser that is unusually up to date.
        """
        age = now_wall_ms - self.seen_wall_ms
        return 0 <= age <= stale_ms

    def to_dict(self) -> dict:
        return {
            "tabs": [tab.to_dict() for tab in self.tabs],
            "seen_wall_ms": int(self.seen_wall_ms),
            "active": self.active,
        }


def clean_tab(raw: Any) -> Tab | None:
    """
    One tab from whatever the browser sent, or None if it is not one.

    Order matters here. The scheme is checked on the trimmed url and before
    the length cap, so a url that is only allowed because it was cut short
    cannot get through.
    """
    if not isinstance(raw, Mapping):
        return None
    url = str(raw.get("url") or "").strip()
    if not url.lower().startswith(ALLOWED_SCHEMES):
        return None
    title = " ".join(str(raw.get("title") or "").split())
    return Tab(title=title[:TITLE_LIMIT], url=url[:URL_LIMIT])


def clean_tabs(raw: Iterable[Any]) -> tuple[Tab, ...]:
    """
    The tabs worth carrying, in the order they arrived, without repeats.

    Deduplicated by url rather than by the whole tab, because the same page
    open twice is one page as far as "take me back to it" is concerned, and
    the first title seen is as good as the second.
    """
    found: list[Tab] = []
    seen: set[str] = set()
    for item in raw:
        tab = clean_tab(item)
        if tab is None or tab.url in seen:
            continue
        seen.add(tab.url)
        found.append(tab)
        if len(found) >= MAX_TABS:
            break
    return tuple(found)


def parse_tabs(raw: Any, now_wall_ms: int) -> TabSet | None:
    """
    A published list from a request body, or None if it cannot be read.

    The time is taken here rather than from the body, exactly as the progress
    report does it. A sender with a wrong clock would otherwise be able to
    make its list look fresh for ever, or stale on arrival, and the freshness
    rule exists precisely to notice a browser that has stopped saying.

    An empty list is a real answer and is not None: it means the browser is
    there and has nothing open worth carrying, which is different from no
    browser having spoken at all.
    """
    if not isinstance(raw, Mapping):
        return None
    tabs = raw.get("tabs")
    if not isinstance(tabs, list):
        return None
    # Through the same gate as every other url. The active one is the one
    # the phone may be told to open by itself, so if anything it deserves
    # the check more than the rest of the list does.
    active = clean_tab({"url": raw.get("active"), "title": ""})
    return TabSet(
        tabs=clean_tabs(tabs),
        seen_wall_ms=int(now_wall_ms),
        active=active.url if active is not None else "",
    )


# -- what is in front of you, when it is not a browser ------------------

#: How long a published focused app stays believable. Shorter than the tab
#: list, because this one changes every time you alt-tab and a stale answer
#: here opens the wrong page rather than merely showing an old list.
FOCUS_STALE_MS = 30_000


@dataclass(frozen=True)
class FocusedApp:
    """
    Which application is in front of you on the laptop, and where that maps.

    The url is resolved before it travels rather than here, because the map
    lives in the user's config and the daemon runs as root and cannot read
    it. The floating timer owns the file, knows the focus, and is already
    talking to the daemon, so it is the one thing that can answer this.

    An app with no mapping still travels, with an empty url. The daemon uses
    it to know that the browser is not in front, which is a different fact
    from not knowing what is.
    """

    app: str = ""
    url: str = ""
    seen_wall_ms: int = 0

    def fresh(self, now_wall_ms: int, stale_ms: int = FOCUS_STALE_MS) -> bool:
        age = now_wall_ms - self.seen_wall_ms
        return 0 <= age <= stale_ms

    def to_dict(self) -> dict:
        return {
            "app": self.app,
            "url": self.url,
            "seen_wall_ms": int(self.seen_wall_ms),
        }


def parse_focus(raw: Any, now_wall_ms: int) -> FocusedApp | None:
    """The focused app from a request body, or None if it cannot be read."""
    if not isinstance(raw, Mapping):
        return None
    app = " ".join(str(raw.get("app") or "").split())[:TITLE_LIMIT]
    if not app:
        return None
    # Through the same gate as every url that may reach the phone.
    mapped = clean_tab({"url": raw.get("url"), "title": ""})
    return FocusedApp(
        app=app,
        url=mapped.url if mapped is not None else "",
        seen_wall_ms=int(now_wall_ms),
    )


def url_to_mirror(
    tabs: TabSet | None,
    focused: FocusedApp | None,
    now_wall_ms: int,
) -> str:
    """
    The one url the phone should be on, from everything the laptop knows.

    Two sources and one answer, decided here rather than on the phone, so
    that the phone keeps opening whatever "active" says and needs no idea
    that applications exist.

    The focused application wins when it has a mapping, because it is the
    more specific fact: you are looking at that app right now. The browser's
    active tab is what it falls back to, and it is only right while the
    browser is actually in front, which is why a fresh focus naming some
    other unmapped app returns nothing at all rather than the tab you last
    had open behind it.
    """
    if focused is not None and focused.fresh(now_wall_ms):
        if focused.url:
            return focused.url
        if not _is_browser(focused.app):
            # Something else is in front and it maps nowhere. Offering the
            # browser's tab here is how the phone would end up opening a
            # page you walked away from twenty minutes ago.
            return ""
    if tabs is not None and tabs.fresh(now_wall_ms):
        return tabs.active
    return ""


#: Names the accessibility bus gives browsers, lowercased and matched loosely
#: because the same browser is "Google Chrome" on one machine and "chromium"
#: on another. Only used to decide whether the active tab is what is in
#: front of you, so a miss costs a mirror rather than anything worse.
BROWSERS = ("chrome", "chromium", "firefox", "brave", "edge", "vivaldi", "opera")


def _is_browser(app: str) -> bool:
    name = app.lower()
    return any(browser in name for browser in BROWSERS)
