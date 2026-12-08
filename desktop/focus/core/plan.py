"""
The session, as one immutable fact plus pure functions over it.

This is a deliberate mirror of android/app/src/main/java/dev/rakshit/focuslock/
core/FocusPlan.kt. The two devices enforce one session, so they must agree on
which phase is running without talking to each other continuously. They can,
because the phase is never stored: it is derived from the plan and the start
time, both of which fit in a single small message. Sync therefore sends two
facts once, not a stream of state that could drift.

If you change the phase arithmetic here, change it there in the same commit,
or the phone and the PC will disagree about when a break starts. The shape
test in tests/test_plan.py pins the numbers the Kotlin produces.

Everything in this file is pure. Time is passed in.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Mapping

MINUTE_MS = 60_000


class PhaseKind(enum.Enum):
    FOCUS = "focus"
    SHORT_BREAK = "short_break"
    LONG_BREAK = "long_break"

    @property
    def is_focus(self) -> bool:
        return self is PhaseKind.FOCUS

    @property
    def is_break(self) -> bool:
        return not self.is_focus


@dataclass(frozen=True)
class Phase:
    kind: PhaseKind
    duration_ms: int

    def __post_init__(self) -> None:
        if self.duration_ms <= 0:
            raise ValueError(f"A phase must be longer than zero, got {self.duration_ms} ms")


# Ranges are clamped rather than rejected, so a bad value written by an older
# build or a typo in a config file cannot produce a zero length phase later.
FOCUS_RANGE = (5, 180)
SHORT_BREAK_RANGE = (1, 60)
LONG_BREAK_RANGE = (5, 120)
BLOCKS_RANGE = (1, 12)
SETS_RANGE = (1, 6)


def _clamp(value: int, bounds: tuple[int, int]) -> int:
    low, high = bounds
    return max(low, min(high, int(value)))


@dataclass(frozen=True)
class FocusSettings:
    focus_minutes: int = 25
    short_break_minutes: int = 5
    long_break_minutes: int = 15
    focus_blocks_per_set: int = 4
    sets: int = 1

    def sanitized(self) -> "FocusSettings":
        return FocusSettings(
            focus_minutes=_clamp(self.focus_minutes, FOCUS_RANGE),
            short_break_minutes=_clamp(self.short_break_minutes, SHORT_BREAK_RANGE),
            long_break_minutes=_clamp(self.long_break_minutes, LONG_BREAK_RANGE),
            focus_blocks_per_set=_clamp(self.focus_blocks_per_set, BLOCKS_RANGE),
            sets=_clamp(self.sets, SETS_RANGE),
        )

    @staticmethod
    def from_dict(raw: Mapping) -> "FocusSettings":
        d = FocusSettings()
        return FocusSettings(
            focus_minutes=int(raw.get("focus_minutes", d.focus_minutes)),
            short_break_minutes=int(raw.get("short_break_minutes", d.short_break_minutes)),
            long_break_minutes=int(raw.get("long_break_minutes", d.long_break_minutes)),
            focus_blocks_per_set=int(raw.get("focus_blocks_per_set", d.focus_blocks_per_set)),
            sets=int(raw.get("sets", d.sets)),
        ).sanitized()

    def to_dict(self) -> dict:
        return {
            "focus_minutes": self.focus_minutes,
            "short_break_minutes": self.short_break_minutes,
            "long_break_minutes": self.long_break_minutes,
            "focus_blocks_per_set": self.focus_blocks_per_set,
            "sets": self.sets,
        }

    def build_plan(self) -> "FocusPlan":
        """
        A set is a run of focus blocks separated by short breaks and closed by
        a long break. The session ends on a focus block rather than a break, so
        finishing the plan always means the work is done.
        """
        s = self.sanitized()
        phases: list[Phase] = []
        for set_index in range(s.sets):
            for block_index in range(s.focus_blocks_per_set):
                phases.append(Phase(PhaseKind.FOCUS, s.focus_minutes * MINUTE_MS))
                last_block = block_index == s.focus_blocks_per_set - 1
                last_set = set_index == s.sets - 1
                if last_block and last_set:
                    continue
                if last_block:
                    phases.append(Phase(PhaseKind.LONG_BREAK, s.long_break_minutes * MINUTE_MS))
                else:
                    phases.append(Phase(PhaseKind.SHORT_BREAK, s.short_break_minutes * MINUTE_MS))
        return FocusPlan(tuple(phases))


@dataclass(frozen=True)
class PhaseSnapshot:
    index: int
    kind: PhaseKind
    elapsed_in_phase_ms: int
    phase_duration_ms: int
    total_phases: int

    @property
    def remaining_ms(self) -> int:
        return max(0, self.phase_duration_ms - self.elapsed_in_phase_ms)

    @property
    def fraction_done(self) -> float:
        return min(1.0, max(0.0, self.elapsed_in_phase_ms / self.phase_duration_ms))

    @property
    def human_index(self) -> int:
        return self.index + 1


@dataclass(frozen=True)
class FocusPlan:
    phases: tuple[Phase, ...]

    def __post_init__(self) -> None:
        if not self.phases:
            raise ValueError("A plan needs at least one phase")

    @property
    def total_ms(self) -> int:
        return sum(p.duration_ms for p in self.phases)

    @property
    def focus_ms(self) -> int:
        return sum(p.duration_ms for p in self.phases if p.kind.is_focus)

    def start_of_phase_ms(self, index: int) -> int:
        return sum(p.duration_ms for p in self.phases[:index])

    def snapshot_at(self, elapsed_ms: int) -> PhaseSnapshot | None:
        """
        Which phase is running after elapsed_ms of session time, or None once
        the plan has run out. Negative input is treated as the start, never as
        an error, because a clock that moves backwards must not end a session.

        None always means finished and never means "not computed yet". Callers
        rely on that distinction; conflating the two is the exact bug that cost
        the Android side two attempts.
        """
        elapsed = max(0, int(elapsed_ms))
        consumed = 0
        for index, phase in enumerate(self.phases):
            if elapsed < consumed + phase.duration_ms:
                return PhaseSnapshot(
                    index=index,
                    kind=phase.kind,
                    elapsed_in_phase_ms=elapsed - consumed,
                    phase_duration_ms=phase.duration_ms,
                    total_phases=len(self.phases),
                )
            consumed += phase.duration_ms
        return None

    def next_boundary_ms(self, elapsed_ms: int) -> int | None:
        """
        The elapsed offset of the next phase change, or None if the plan has
        finished. This is the only thing a timer needs to know, which is why
        nothing here has to tick once per second.
        """
        snapshot = self.snapshot_at(elapsed_ms)
        if snapshot is None:
            return None
        return self.start_of_phase_ms(snapshot.index) + snapshot.phase_duration_ms


@dataclass(frozen=True)
class SessionStart:
    """
    When a session began, recorded twice on purpose.

    boot_ms is CLOCK_BOOTTIME, which counts suspended time and cannot be
    changed by editing the system clock, so it is the honest source while the
    machine stays up. wall_ms is the normal clock, which survives a reboot.
    Preferring boot time and falling back to wall means winding the clock
    forward does not buy an early end to a focus phase.

    This is the same pair the Android side keeps, where boot_ms is
    SystemClock.elapsedRealtime().
    """

    wall_ms: int
    boot_ms: int


def elapsed_ms(start: SessionStart, now_wall_ms: int, now_boot_ms: int) -> int:
    rebooted = now_boot_ms < start.boot_ms
    raw = (now_wall_ms - start.wall_ms) if rebooted else (now_boot_ms - start.boot_ms)
    return max(0, raw)


def adopt(start_wall_ms: int, now_wall_ms: int, now_boot_ms: int) -> SessionStart:
    """
    Rebuild a SessionStart for this machine from a session that began on
    another one.

    Only the wall clock can travel between devices, because boot times are
    local and unrelated. The local boot_ms is reconstructed by subtracting the
    age of the session, so a session adopted ten minutes in is ten minutes in
    here too, and stays tamper resistant locally from then on.
    """
    age = max(0, now_wall_ms - start_wall_ms)
    return SessionStart(wall_ms=int(start_wall_ms), boot_ms=int(now_boot_ms) - age)


def offered_start(raw: object, now_wall_ms: int) -> int:
    """
    When a session another device is offering began, as a wall clock time this
    machine can record.

    This exists because the daemon used to stamp an incoming session with its
    own clock, which threw away however long the session had already been
    running. Starting one on the phone takes a few seconds to reach the PC,
    and those seconds were not a rounding error: the PC began the plan again
    from zero, the phone adopted the PC's newer start time back, and a session
    you had already begun restarted in front of you.

    Two things are sanitised rather than trusted, and only two.

    A time in the future becomes now, so a phone whose clock runs fast cannot
    buy itself a head start on the plan: a focus phase that ends early is the
    one failure this project cannot tolerate.

    Anything that is not a usable number becomes now, which is also what an
    older build sending no start time at all gets. That is the previous
    behaviour, kept on purpose, so a phone that has not been updated still
    pairs and still starts sessions rather than failing in a way that looks
    like the network.

    A time in the past is taken as given, however old. A session older than
    its own plan is already over, and is refused where that is decided rather
    than quietly moved forward to a time that would make it look live.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return int(now_wall_ms)
    try:
        value = int(raw)
    except (OverflowError, ValueError):
        return int(now_wall_ms)
    if value <= 0 or value > now_wall_ms:
        return int(now_wall_ms)
    return value


@dataclass(frozen=True)
class Session:
    """The whole session: one plan, one start. Nothing derived is stored."""

    settings: FocusSettings
    start: SessionStart

    def snapshot(self, effective_ms: int) -> PhaseSnapshot | None:
        """
        Which phase this session is in after effective_ms of effort.

        Effort, not time since the start. A focus phase advances only while
        something is reporting that you are working, so the number handed in
        here is accumulated by whoever owns the clock and is not derivable
        from this session and a reading of the wall.

        The method stays because the plan still belongs to the session, and
        it takes one argument rather than two clocks so that a caller which
        has not been told about the effort clock cannot accidentally keep
        working: passing a pair of timestamps is now a TypeError rather than
        a session that quietly advances on its own.
        """
        return self.settings.build_plan().snapshot_at(effective_ms)
