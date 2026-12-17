"""
Where the running session, and the effort clock beside it, live on disk.

Root owned, and that is the point rather than a detail. The user chose a
session that needs sudo to stop, so the file that says a session is running
cannot be one the user can edit or delete. It is left world readable so
focusctl status works without sudo, since reading it changes nothing.

Writes are atomic. A session written as a temporary file and renamed into
place is either entirely the old one or entirely the new one, so a daemon
killed mid write cannot leave a session that decodes to something between two
plans.
"""

from __future__ import annotations

import json
import os
import pathlib
import secrets
import tempfile

from .core.devices import decode as decode_devices
from .core.devices import encode as encode_devices
from .core.effort import EffectiveClock
from .core.effort import decode as decode_clock
from .core.effort import encode as encode_clock
from .core.state import StoredState, decode, encode
from .core.unlock import Grant
from .core.unlock import decode as decode_grant
from .core.unlock import encode as encode_grant

CONFIG_DIR = pathlib.Path("/etc/focus")
SESSION_PATH = CONFIG_DIR / "session.json"
TOKEN_PATH = CONFIG_DIR / "token"
#: The unlocked browser window, beside the session rather than in it: a
#: session is the immutable fact of what was started, and the grant outlives
#: any one session by design.
UNLOCK_PATH = CONFIG_DIR / "unlock.json"

#: Where the effort clock lives. Service state rather than configuration, so
#: /var/lib and not /etc: nobody edits this by hand and it is meaningless
#: without the session beside it. Not /run either, because it has to survive
#: a reboot the way the session does.
STATE_DIR = pathlib.Path("/var/lib/focus")
CLOCK_PATH = STATE_DIR / "effective.json"

# Long enough that guessing it over a LAN is not a thing anyone does.
TOKEN_BYTES = 32


class SessionStore:
    def __init__(self, path: pathlib.Path | str = SESSION_PATH):
        self.path = pathlib.Path(path)

    def load(self) -> StoredState | None:
        """
        The running session, or None.

        None covers every way of not having a usable session: no file, an
        unreadable one, malformed json, a version this build does not know.
        They are all the same thing to a caller, and none of them is a reason
        to stop the daemon, because a daemon that exits on a bad file is a
        daemon that stops enforcing.
        """
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            return None
        return decode(raw)

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, state: StoredState) -> None:
        # Readable by anyone, writable only by the owner, which is root when
        # the daemon wrote it.
        write_atomically(
            self.path, json.dumps(encode(state), indent=2, sort_keys=True) + "\n", 0o644
        )

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def writable(self) -> bool:
        """Whether this process could save a session, without trying."""
        if self.path.exists():
            return os.access(self.path, os.W_OK)
        parent = self.path.parent
        if parent.is_dir():
            return os.access(parent, os.W_OK)
        return os.access(parent.parent, os.W_OK) if parent.parent.is_dir() else False


def write_atomically(path: pathlib.Path, text: str, mode: int) -> None:
    """
    Replace a file in one step, or not at all.

    A temporary file renamed into place is either entirely the old contents or
    entirely the new ones, so a process killed mid write cannot leave half of
    either behind.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + "-")
    try:
        with os.fdopen(handle, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        pathlib.Path(temporary).unlink(missing_ok=True)
        raise


class EffectiveStore:
    """
    Where the effort clock lives, and who may move it.

    Root owned and world readable, for exactly the reasons the session file
    is. The overlay, focusctl and the phone's answers all need to read how
    much of the block has been earned, and reading changes nothing. Writing
    needs root, and that is the whole guarantee: the figure that decides when
    a focus phase ends is not one the user can edit.

    It is a second file rather than a field on the session, because the
    session is the immutable fact and rewriting it every few seconds would
    destroy the one property it has.

    One writer, like the session and like the activity file. That writer is
    the daemon, and nothing else in the project may call save().
    """

    def __init__(self, path: pathlib.Path | str = CLOCK_PATH):
        self.path = pathlib.Path(path)

    def load(self) -> EffectiveClock | None:
        """
        The clock, or None for every way of not having a usable one.

        None is the safe answer in all of them: no clock means no effort
        banked, which means the session is at its beginning and a focus
        phase is held. A half read clock that defaulted its fields would be
        a focus phase skipped.
        """
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            return None
        return decode_clock(raw)

    def for_session(self, session_start_wall_ms: int) -> EffectiveClock | None:
        """
        The clock, but only if it belongs to the session that is running.

        A clock left behind by a previous session is not a usable clock, it
        is a head start. Checked here rather than at each caller, because one
        caller would forget.
        """
        clock = self.load()
        if clock is None or not clock.belongs_to(session_start_wall_ms):
            return None
        return clock

    def save(self, clock: EffectiveClock) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(
            self.path,
            json.dumps(encode_clock(clock), indent=2, sort_keys=True) + "\n",
            0o644,
        )

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def writable(self) -> bool:
        return os.access(self.path.parent, os.W_OK) if self.path.parent.exists() else False


class UnlockStore:
    """
    The one browser window that may be used while a focus phase runs.

    Root owned and world readable, like the session and the clock. Reading it
    changes nothing: the extension has to see the grant to apply it, the
    window has to see it to say it is there. Writing is where the cost is,
    and the cost is the point.

    Not symmetrical, and that asymmetry is the whole design. save() needs
    root, because granting an exemption is the thing that must be paid for.
    clear() does not, because taking an exemption back only ever makes the
    blocking stricter and a password on that would be a password standing
    between you and doing the right thing. The daemon clears it for anyone
    who asks over loopback, deliberately.
    """

    def __init__(self, path: pathlib.Path | str = UNLOCK_PATH):
        self.path = pathlib.Path(path)

    def load(self) -> Grant | None:
        """The grant, or None for every way of not having a usable one."""
        try:
            raw = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
            return None
        return decode_grant(raw)

    def save(self, grant: Grant) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(
            self.path,
            json.dumps(encode_grant(grant), indent=2, sort_keys=True) + "\n",
            0o644,
        )

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def writable(self) -> bool:
        return os.access(self.path.parent, os.W_OK) if self.path.parent.exists() else False


class DeviceStore:
    """
    The phones this daemon has let in, and the key it gave each one.

    Root only, unlike the shared token beside it, and for a reason that
    took the shared one's docstring to make clear: that file is readable
    because reading it buys you the ability to start a session on a machine
    you are already sitting at. This file is every paired device's key, and
    one of those reaches this machine from outside the house through the
    relay. Being able to read it is not the same capability at all.
    """

    def __init__(self, path: pathlib.Path | str = CONFIG_DIR / "devices.json"):
        self.path = pathlib.Path(path)

    def load(self) -> tuple:
        """The list, or nothing. Never raises."""
        try:
            return decode_devices(self.path.read_text())
        except (OSError, UnicodeDecodeError):
            return ()

    def save(self, devices) -> None:
        write_atomically(self.path, encode_devices(tuple(devices)), 0o600)


class TokenStore:
    """
    The shared secret the phone presents to this daemon.

    Readable by anyone on the machine, deliberately. The token authorises
    reading the session and starting one, and nothing else: there is no way to
    end a session over the API, by design. So a local process that reads it
    gains the ability to start a focus session on a machine it is already
    sitting on, which is not a capability worth a sudo prompt. Making it root
    only would mean `sudo focusctl pair` every time the phone needs setting
    up, for no gain.

    Written by root, though, so it cannot be replaced by anything but root.
    """

    def __init__(self, path: pathlib.Path | str = TOKEN_PATH):
        self.path = pathlib.Path(path)

    def read(self) -> str:
        """The token, or an empty string if there is not one yet."""
        try:
            return self.path.read_text().strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def ensure(self) -> str:
        """
        The token, generating one if this is the first run.

        Never regenerates. A new token on every start would unpair the phone
        every time the daemon restarted.
        """
        existing = self.read()
        if existing:
            return existing
        token = secrets.token_urlsafe(TOKEN_BYTES)
        write_atomically(self.path, token + "\n", 0o644)
        return token

    def writable(self) -> bool:
        if self.path.exists():
            return os.access(self.path, os.W_OK)
        parent = self.path.parent
        return os.access(parent, os.W_OK) if parent.is_dir() else False
