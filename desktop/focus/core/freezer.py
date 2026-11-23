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

from dataclasses import dataclass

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


@dataclass(frozen=True)
class Scope:
    """
    One freezable cgroup.

    processes is the RECURSIVE set of process names in it, because freezing a
    cgroup freezes its whole subtree. Passing only the directly attached
    processes would let a slice holding the compositor in a child look empty
    and therefore safe.
    """

    path: str
    processes: tuple[str, ...]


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

      1. a refused path, or one protecting the daemon, is never frozen
      2. a scope containing anything in never_freeze is never frozen
      3. what is left is frozen only if it contains a blocklisted process
    """
    targets = []
    for scope in scopes:
        if is_refused(scope.path) or is_protected(scope.path, protected_paths):
            continue
        if _any_matches(scope.processes, never_freeze):
            continue
        if _any_matches(scope.processes, blocked):
            targets.append(scope.path)
    return tuple(targets)
