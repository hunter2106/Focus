"""
What the browser may open while a focus phase is running.

Everything in this file is pure. No network, no clock, no file reads. The
allowlist is a value, the URL is a value, the answer is a value.

That is deliberate rather than tidy. The enforcing half of this project runs
as root and freezes processes, so the decision it acts on has to be something
a test can pin down completely, with no timing anywhere near it. The Android
side learned this the hard way: a decision taken before its input had loaded
cost two failed attempts, and the fix was to make "not known yet" a value
instead of a null.

Sites are allowlisted rather than blocklisted because the space is unbounded.
Desktop processes are the other way round, for a reason written in freezer.py.

One thing this does not model: the extension keeps a short list of hosts it
never blocks whatever the allowlist says, ALWAYS_ALLOWED_DOMAINS in
extension/src/rules.js. It holds loopback, without which the extension would
block its own polling, and claude.ai, which is where the work happens. They
are not here because nothing on this side asks this function about them, and
a second copy of a list with nothing checking the two agree would be worse
than naming where the first one lives.
"""

from __future__ import annotations

import enum
import json
from dataclasses import dataclass, field
from typing import Iterable, Mapping
from urllib.parse import parse_qsl, urlsplit

# Schemes that are not the web and are never a distraction: about:blank, the
# browser's own settings, the extension pages, devtools, local files opened by
# a build. Blocking these breaks the browser rather than your focus.
WEB_SCHEMES = frozenset({"http", "https"})


class Reason(enum.Enum):
    """Why a URL was allowed or blocked. The extension shows this."""

    NOT_WEB = "not_web"
    DOMAIN = "domain"
    URL = "url"
    NOT_ON_LIST = "not_on_list"
    MALFORMED = "malformed"

    @property
    def allowed(self) -> bool:
        return self in (Reason.NOT_WEB, Reason.DOMAIN, Reason.URL)


@dataclass(frozen=True)
class Allowlist:
    """
    One task, and the sites that task needs.

    A domain entry allows the whole site including its subdomains. A url entry
    allows one page. Both kinds exist because youtube.com is a lecture and a
    Netflix substitute at the same time, and no single granularity can tell
    those apart.
    """

    task: str = ""
    domains: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()
    freeze: tuple[str, ...] = ()

    @staticmethod
    def from_dict(raw: Mapping) -> "Allowlist":
        sites = raw.get("sites") or {}
        return Allowlist(
            task=str(raw.get("task") or ""),
            domains=_clean(sites.get("domains")),
            urls=_clean(sites.get("urls")),
            freeze=_clean(raw.get("freeze")),
        )

    @staticmethod
    def from_json(text: str) -> "Allowlist":
        return Allowlist.from_dict(json.loads(text))

    def to_dict(self) -> dict:
        return {
            "task": self.task,
            "sites": {"domains": list(self.domains), "urls": list(self.urls)},
            "freeze": list(self.freeze),
        }


def _clean(values: Iterable | None) -> tuple[str, ...]:
    if not values:
        return ()
    out = []
    for value in values:
        text = str(value).strip()
        if text:
            out.append(text)
    return tuple(out)


def explain(allowlist: Allowlist, url: str) -> Reason:
    """The single decision, with its reason."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return Reason.MALFORMED

    scheme = parts.scheme.lower()
    if scheme and scheme not in WEB_SCHEMES:
        return Reason.NOT_WEB

    host = _host(parts.netloc)
    if not host or not scheme:
        return Reason.MALFORMED

    for domain in allowlist.domains:
        if _host_matches(host, _domain_key(domain)):
            return Reason.DOMAIN

    for entry in allowlist.urls:
        if _url_matches(entry, host, parts.path, parts.query):
            return Reason.URL

    return Reason.NOT_ON_LIST


def is_allowed(allowlist: Allowlist, url: str) -> bool:
    return explain(allowlist, url).allowed


def _host(netloc: str) -> str:
    """Lowercase, no credentials, no port, no trailing dot."""
    host = netloc.strip().lower()
    if "@" in host:
        host = host.rsplit("@", 1)[1]
    if host.startswith("["):  # IPv6 literal
        closing = host.find("]")
        if closing != -1:
            return host[: closing + 1]
    if ":" in host:
        host = host.split(":", 1)[0]
    return host.rstrip(".")


def _domain_key(entry: str) -> str:
    """
    The bare site a domain entry refers to.

    Accepts what a person actually pastes: a scheme, a www, a trailing path.
    The leading www is dropped because an entry for www.leetcode.com means the
    site, and keeping it would have excluded the bare host it redirects from.
    """
    text = entry.strip()
    if "//" in text:
        text = text.split("//", 1)[1]
    text = text.split("/", 1)[0]
    return _strip_www(_host(text))


def _host_matches(host: str, domain: str) -> bool:
    """
    A domain entry covers the site and its subdomains, and nothing else.

    The dot is the whole point. Without it, an entry for leetcode.com would
    also match leetcode.com.attacker.net, which is the oldest hole in this
    kind of check and the reason a test pins it.
    """
    if not domain:
        return False
    return host == domain or host.endswith("." + domain)


def _strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def _path(path: str) -> str:
    stripped = path.rstrip("/")
    return stripped or "/"


def _url_matches(entry: str, host: str, path: str, query: str) -> bool:
    """
    A url entry matches one page, not a subdomain tree.

    The entry's query parameters must all be present with the same value, and
    extras on the visited URL are ignored. That is what makes a pasted YouTube
    link keep working after the player appends a timestamp or a playlist id,
    while still refusing a different video.
    """
    parts = urlsplit(entry.strip())
    if parts.scheme.lower() not in WEB_SCHEMES:
        return False
    if _strip_www(_host(parts.netloc)) != _strip_www(host):
        return False
    if _path(parts.path) != _path(path):
        return False

    wanted = parse_qsl(parts.query, keep_blank_values=True)
    if not wanted:
        return True
    have = set(parse_qsl(query, keep_blank_values=True))
    return all(pair in have for pair in wanted)
