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
import tempfile

from .core.state import StoredState, decode, encode

CONFIG_DIR = pathlib.Path("/etc/focus")
SESSION_PATH = CONFIG_DIR / "session.json"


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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(encode(state), indent=2, sort_keys=True) + "\n"
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), prefix=".session-")
        try:
            with os.fdopen(handle, "w") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            # Readable by anyone, writable only by the owner, which is root
            # when the daemon wrote it.
            os.chmod(temporary, 0o644)
            os.replace(temporary, self.path)
        except BaseException:
            pathlib.Path(temporary).unlink(missing_ok=True)
            raise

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
