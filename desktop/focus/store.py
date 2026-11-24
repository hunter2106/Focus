"""
Where the running session lives on disk.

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

from .core.state import StoredState, decode, encode

CONFIG_DIR = pathlib.Path("/etc/focus")
SESSION_PATH = CONFIG_DIR / "session.json"
TOKEN_PATH = CONFIG_DIR / "token"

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
        _write_atomically(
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


def _write_atomically(path: pathlib.Path, text: str, mode: int) -> None:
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
        _write_atomically(self.path, token + "\n", 0o644)
        return token

    def writable(self) -> bool:
        if self.path.exists():
            return os.access(self.path, os.W_OK)
        parent = self.path.parent
        return os.access(parent, os.W_OK) if parent.is_dir() else False
