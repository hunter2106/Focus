"""
Telling the network this daemon exists, so the phone can find it.

Through avahi-publish-service rather than a library, for the same reason the
rest of this has no dependencies: avahi is already running on this machine and
is what answers mDNS queries here, so shelling out to its own tool is both
less code and less to go wrong than reimplementing the protocol.

The helper is a child of the daemon, which means it lives in the daemon's own
cgroup under /system.slice. That is not an accident: nothing there can satisfy
is_freezable_location(), so the thing announcing the session can never be
frozen by the session.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import threading
import time
from typing import Callable

SERVICE_TYPE = "_focus._tcp"
PUBLISHER = "avahi-publish-service"

# Long enough that a publisher failing immediately does not mean a tight
# respawn loop, short enough that the phone can find the PC soon after avahi
# comes back.
RETRY_SECONDS = 15

# A publisher that ran at least this long was working, so whatever ended it
# was an event rather than a misconfiguration.
SETTLED_SECONDS = 5.0


def retry_delay(ran_for: float, retry_seconds: float = RETRY_SECONDS,
                settled: float = SETTLED_SECONDS) -> float:
    """
    How long to wait before advertising again, given how long the last
    attempt lasted.

    Nothing, if it had been running a while: avahi being restarted underneath
    us should mean the phone can find this machine again in a second, not in
    fifteen. The backoff is for the other case, a publisher that fails the
    moment it starts, where retrying immediately would spin.

    Pure, because the distinction is the only thing here worth getting right
    and the rest is process plumbing.
    """
    return 0.0 if ran_for >= settled else float(retry_seconds)


def service_name(hostname: str | None = None) -> str:
    """What the phone sees in the list. The machine's name, so it is obvious."""
    return f"Focus on {hostname or socket.gethostname()}"


class Advertiser:
    """
    Keeps an avahi-publish-service running, and restarts it if it stops.

    It is restarted rather than merely reported, because avahi can be
    restarted underneath it, and a daemon whose advertisement quietly died is
    a phone that can no longer find the PC with nothing on screen to say why.
    """

    def __init__(
        self,
        port: int,
        name: str | None = None,
        log: Callable[[str], None] | None = None,
        retry_seconds: int = RETRY_SECONDS,
    ):
        self.port = port
        self.name = name or service_name()
        self.log = log or (lambda message: print(message, flush=True))
        self.retry_seconds = retry_seconds
        self._process: subprocess.Popen | None = None
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def available() -> bool:
        return shutil.which(PUBLISHER) is not None

    def command(self) -> list[str]:
        return [PUBLISHER, self.name, SERVICE_TYPE, str(self.port), "protocol=1"]

    def _spawn(self) -> bool:
        try:
            self._process = subprocess.Popen(
                self.command(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            return True
        except OSError as error:
            self.log(f"mdns: could not advertise: {error}")
            return False

    def _supervise(self) -> None:
        while not self._stopping.is_set():
            started = time.monotonic()
            spawned = self._spawn()
            if spawned:
                self._process.wait()
                if self._stopping.is_set():
                    return
            ran_for = time.monotonic() - started
            delay = retry_delay(ran_for, self.retry_seconds)
            if spawned:
                self.log(
                    "mdns: the advertisement stopped after "
                    f"{ran_for:.0f}s, restarting it"
                    + (f" in {delay:.0f}s" if delay else " now")
                )
            if delay and self._stopping.wait(delay):
                return
            if self._stopping.is_set():
                return

    def start(self) -> bool:
        if not self.available():
            self.log(
                f"mdns: {PUBLISHER} is not installed, so the phone will not find this "
                "machine on its own. The API still works if you give it the address."
            )
            return False
        self._thread = threading.Thread(target=self._supervise, daemon=True)
        self._thread.start()
        self.log(f"mdns: advertising {self.name} as {SERVICE_TYPE} on port {self.port}")
        return True

    def stop(self) -> None:
        self._stopping.set()
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
