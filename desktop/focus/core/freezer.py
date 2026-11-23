"""
Which cgroups may be frozen, as a pure decision.

Desktop apps are blocklisted, not allowlisted, and that asymmetry with
allowlist.py is the single most important design choice on this side.

Freezing is per process tree. An allowlist would mean "freeze everything not
named", and on a Wayland desktop the set of processes that must stay running
is large, not fully knowable in advance, and includes the compositor itself.
Getting it wrong does not block a distraction, it ends the login session and
can need a hard reboot. A blocklist of six chat and media apps cannot do that.

So: unbounded space with enumerable good entries gets an allowlist (sites),
bounded space with a large mandatory-alive set gets a blocklist (processes).

Everything in this file is pure. The caller supplies what it read from /proc
and /sys, and gets back a list of paths to write to.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# /proc/PID/comm is truncated to 15 characters by the kernel, so a long binary
# name arrives clipped: telegram-desktop is seen as telegram-deskto. Matching
# accounts for that rather than silently never matching.
COMM_MAX = 15

# Freezing any of these ends or cripples the session instead of a distraction.
# Written out by name because this is the one list whose incompleteness is
# dangerous, and because reading it should be enough to see what it protects:
# the compositor, the session bus, audio, input methods, accessibility, the
# network, the shells this is driven from, and the daemon itself.
NEVER_FREEZE = frozenset(
    {
        # init and the service manager
        "systemd", "systemd-journald", "systemd-logind", "systemd-udevd",
        "systemd-oomd", "systemd-resolved", "systemd-timesyncd", "init",
        # the graphical session
        "gnome-shell", "gnome-session-binary", "gnome-session-ctl", "gdm",
        "gdm3", "gdm-session-worker", "gdm-wayland-session", "gdm-x-session",
        "Xwayland", "Xorg", "mutter-x11-frames", "gnome-settings-daemon",
        # the buses, without which nothing on the desktop responds
        "dbus-daemon", "dbus-broker", "dbus-broker-launch", "dbus-run-session",
        # input methods and accessibility: freezing these stops typing
        "ibus-daemon", "ibus-x11", "ibus-extension-gtk3", "ibus-engine-simple",
        "at-spi-bus-launcher", "at-spi2-registryd",
        # audio
        "pipewire", "pipewire-media-session", "pipewire-pulse", "wireplumber",
        "pulseaudio",
        # network and discovery, including the transport this project syncs over
        "NetworkManager", "wpa_supplicant", "avahi-daemon", "systemd-networkd",
        # storage, power, policy, secrets
        "udisksd", "gvfsd", "gvfs-udisks2-volume-monitor", "polkitd",
        "upowerd", "thermald", "gnome-keyring-daemon", "ssh-agent",
        # package and container plumbing on Ubuntu
        "snapd", "snap-confine", "snap",
        # the shells and the terminal this is operated from, and sudo itself
        "bash", "zsh", "sh", "dash", "login", "sudo", "su",
        "gnome-terminal-server", "ptyxis-agent",
        # the daemon, its interpreter, and its command line tool
        "python3", "python", "focus-daemon", "focusd", "focusctl",
        # The browser, because the site allowlist is enforced inside it. A
        # frozen browser does not block a distraction, it takes the thing
        # doing the blocking down with it.
        "chrome", "google-chrome", "chromium", "chromium-browser",
        "firefox", "brave", "brave-browser", "msedge", "microsoft-edge",
        # The Claude desktop app, which is where the allowlist comes from.
        # On this machine the shell that drives all of this runs inside that
        # app's own cgroup, read out of /proc rather than assumed, so freezing
        # it would suspend the session that would have to thaw it.
        "claude", "claude-desktop", "cowork-linux-he",
    }
)

# Never written to even if nothing inside looks important. cgroup.procs is not
# recursive, so a careless reader sees these as nearly empty while freezing one
# of them would suspend the entire desktop underneath it. Callers are expected
# to pass recursive process sets; this is the second line, not the first.
REFUSE_PATHS = (
    "/",
    "/user.slice",
    "/system.slice",
    "/init.scope",
    "/machine.slice",
    "/dev-hugepages.mount",
)

# The one positive constraint, and the strongest guard in this file.
#
# Everything else here is a list of things not to freeze, and a list like that
# is only ever as good as its last update. This says instead where a freezable
# thing is allowed to live: one scope or slice below the logged in user's
# app.slice, which is where systemd puts launched applications. Nothing in
# session.slice, nothing in system.slice, nothing in init.scope and nothing
# the daemon runs can satisfy it, whatever it is called and whatever is in it.
#
# The uid is a pattern rather than 1000 so this does not quietly stop applying
# on a machine with a different first user.
FREEZABLE_LOCATION = re.compile(
    r"^/user\.slice/user-\d+\.slice/user@\d+\.service/app\.slice/.+"
)

# Substrings that mean "refuse", matched against the cgroup path itself.
#
# This is a third independent signal, after the process names and the
# location, and it exists because a process can rename itself: comm is
# writable through prctl, so a check that only reads comm can be defeated by
# the one thing it is protecting. A scope's name is assigned by systemd from
# the desktop file or the unit, and the application cannot change it.
#
# Matching is a lowercase substring test, which also covers the \x2d escaping
# systemd uses for a dash in a scope name.
PROTECTED_PATH_TOKENS = (
    "anthropic", "claude", "cowork",
    "chrome", "chromium", "firefox", "brave", "edge",
    "gnome-shell", "gnome-session", "session.slice", "gdm",
    "dbus", "pipewire", "wireplumber", "pulse",
    "terminal", "console", "ptyxis", "tmux", "screen",
    "polkit", "keyring", "ssh", "sudo",
    "ibus", "at-spi", "a11y",
    "focus-daemon", "focusd",
)


@dataclass(frozen=True)
class Scope:
    """
    One candidate cgroup.

    processes is the RECURSIVE set of process names in it, because freezing a
    cgroup freezes its whole subtree. Passing only the directly attached
    processes would let a slice holding the compositor in a child look empty
    and therefore safe.

    executables is the basename of each process's /proc/PID/exe, when it could
    be read. It is a second, independent name for the same processes, and it
    matters because comm is writable by the process itself while the exe link
    is not. Protection reads both; the blocklist reads only comm, so the bias
    is to protect readily and to freeze only on a narrow match.
    """

    path: str
    processes: tuple[str, ...]
    executables: tuple[str, ...] = ()

    @property
    def identities(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(self.processes + self.executables))


def name_matches(comm: str, name: str) -> bool:
    """Case insensitive, and tolerant of the kernel's 15 character clip."""
    left = comm.strip().lower()
    right = name.strip().lower()
    if not left or not right:
        return False
    if left == right:
        return True
    # Only a clipped comm can be a prefix of a longer real name. Kernel
    # threads can report more than COMM_MAX characters, so this compares with
    # >= rather than == to avoid depending on an exact kernel constant.
    return len(left) >= COMM_MAX and right.startswith(left)


def _any_matches(processes: tuple[str, ...], names) -> bool:
    return any(name_matches(comm, name) for comm in processes for name in names)


def _norm(path: str) -> str:
    stripped = path.rstrip("/")
    return stripped or "/"


def _is_ancestor_or_equal(ancestor: str, path: str) -> bool:
    """
    True if freezing ancestor would also freeze path, path itself included.

    The root case is spelled out rather than falling out of string surgery,
    because "/" plus "/" is "//" and a prefix test against that matches
    nothing. That silently made the root the one path nothing protected.
    """
    a, p = _norm(ancestor), _norm(path)
    if a == p or a == "/":
        return True
    return p.startswith(a + "/")


def is_freezable_location(path: str) -> bool:
    """
    True only for a cgroup below the logged in user's app.slice.

    Checked before anything else, and the reason is worth stating: a blocklist
    of dangerous paths can be out of date, while this cannot. If a path does
    not name a launched application, nothing about its contents can make it
    freezable.
    """
    # search() with an explicit ^ rather than match(), so the anchoring is
    # visible in the pattern instead of hiding in the choice of method. A
    # negative control caught this: with match() the ^ was decorative, and
    # deleting it changed nothing, which means nothing was testing it.
    return bool(FREEZABLE_LOCATION.search(_norm(path)))


def has_protected_token(path: str, tokens: tuple[str, ...] = PROTECTED_PATH_TOKENS) -> bool:
    """True if the cgroup's own name says it holds something that must run."""
    lowered = path.lower()
    return any(token in lowered for token in tokens)


def is_refused(path: str, refuse_paths: tuple[str, ...] = REFUSE_PATHS) -> bool:
    """
    True for the slices that hold the desktop, and for anything above them.

    Only upwards. A descendant of /user.slice is an ordinary app scope and is
    exactly what this is meant to freeze, so the test deliberately runs in one
    direction. Running it both ways refused every app on the machine.
    """
    return any(_is_ancestor_or_equal(path, refused) for refused in refuse_paths)


def is_protected(path: str, protected_paths: tuple[str, ...]) -> bool:
    """
    True if freezing path would touch something that must keep running.

    Both directions here, unlike is_refused. An ancestor of a protected path
    is protected because freezing it freezes the protected thing inside, and a
    descendant is protected because it is part of the protected thing. The
    daemon passes its own cgroup path, so it structurally cannot freeze itself
    and then be unable to thaw anything.
    """
    return any(
        _is_ancestor_or_equal(path, protected) or _is_ancestor_or_equal(protected, path)
        for protected in protected_paths
    )


def freeze_targets(
    scopes: tuple[Scope, ...],
    blocked: tuple[str, ...],
    never_freeze=NEVER_FREEZE,
    protected_paths: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """
    The cgroup paths to freeze, in the order given.

    The guards are checked before the match, in this order, so no bad entry in
    a blocklist and no future feature can suspend the desktop:

      1. the path must name a launched application under app.slice
      2. the path must not read as something that has to keep running
      3. a refused path, or one protecting the daemon, is never frozen
      4. a scope holding anything in never_freeze is never frozen, by either
         its process name or its executable name
      5. what is left is frozen only if its comm matches the blocklist

    Four of the five are refusals and only the last can say yes, which is the
    intended shape. Being wrong in the direction of freezing too little costs
    a distraction; being wrong the other way ends the login session.
    """
    targets = []
    for scope in scopes:
        if not is_freezable_location(scope.path):
            continue
        if has_protected_token(scope.path):
            continue
        if is_refused(scope.path) or is_protected(scope.path, protected_paths):
            continue
        if _any_matches(scope.identities, never_freeze):
            continue
        if _any_matches(scope.processes, blocked):
            targets.append(scope.path)
    return tuple(targets)


def refusal_reason(
    scope: Scope,
    never_freeze=NEVER_FREEZE,
    protected_paths: tuple[str, ...] = (),
) -> str | None:
    """
    Why a scope would not be frozen, or None if it would be.

    Separate from freeze_targets so a refusal can be reported and logged in
    the words of the guard that produced it. A guard that refuses silently is
    indistinguishable from a guard that is not running.
    """
    if not is_freezable_location(scope.path):
        return "not a launched application under the user's app.slice"
    if has_protected_token(scope.path):
        return "its cgroup name says it holds something that has to keep running"
    if is_refused(scope.path):
        return "it holds the desktop session, or everything under it"
    if is_protected(scope.path, protected_paths):
        return "it contains, or is contained by, whatever is doing the freezing"
    for name in scope.identities:
        for protected in never_freeze:
            if name_matches(name, protected):
                return f"it contains {name}, which has to keep running"
    return None
