"""
What the timer should say, as a pure function.

The window code renders this and decides nothing. That split is the same one
the Android side uses for its ring: deciding what to show needs no toolkit, no
screen and no clock of its own, so it is a function over values with a test,
and the only thing left in the GTK file is drawing.

It also means the overlay and the main window cannot disagree about the time
remaining, because neither of them works it out.
"""

from __future__ import annotations

from dataclasses import dataclass

from .format import format_clock, format_span
from .plan import PhaseKind, Session

PHASE_LABELS = {
    PhaseKind.FOCUS: "Focus",
    PhaseKind.SHORT_BREAK: "Break",
    PhaseKind.LONG_BREAK: "Long break",
}

# Named roles rather than hex, so the window file owns the palette and this
# file stays free of anything to do with rendering.
ACCENT_FOCUS = "focus"
ACCENT_BREAK = "break"
ACCENT_IDLE = "idle"

# How often the overlay reads the session. It is autostarted at login and
# spends most of its life hidden with no session running, so it costs a file
# read a second then, and four a second only while there is a countdown on
# screen to keep smooth.
TICK_VISIBLE_MS = 250
TICK_HIDDEN_MS = 1_000


def tick_interval(visible: bool) -> int:
    return TICK_VISIBLE_MS if visible else TICK_HIDDEN_MS


@dataclass(frozen=True)
class OverlayState:
    """Everything on the floating timer, and whether it should be there."""

    visible: bool
    label: str
    clock: str
    detail: str
    accent: str
    progress: float
    blocking: tuple[str, ...] = ()

    @property
    def tooltip(self) -> str:
        if not self.visible:
            return "No focus session is running"
        held = ", ".join(self.blocking) if self.blocking else "nothing"
        return f"{self.label}, {self.clock} left. Holding: {held}"


def overlay_state(
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
    blocking: tuple[str, ...] = (),
) -> OverlayState:
    """
    The timer's contents at this instant.

    An absent session and a finished one both read as not visible, which is
    right here because the question is only what to draw. Everywhere a caller
    has to tell them apart, as the daemon must, the distinction is kept.
    """
    if session is None:
        return OverlayState(False, "Idle", "", "No session", ACCENT_IDLE, 0.0)

    snapshot = session.snapshot(now_wall_ms, now_boot_ms)
    if snapshot is None:
        return OverlayState(False, "Done", "", "Session finished", ACCENT_IDLE, 0.0)

    accent = ACCENT_FOCUS if snapshot.kind.is_focus else ACCENT_BREAK
    return OverlayState(
        visible=True,
        label=PHASE_LABELS[snapshot.kind],
        clock=format_clock(snapshot.remaining_ms),
        detail=f"{snapshot.human_index} of {snapshot.total_phases}",
        accent=accent,
        progress=snapshot.fraction_done,
        blocking=blocking if snapshot.kind.is_focus else (),
    )


@dataclass(frozen=True)
class SummaryLines:
    """The main window's text, which is the overlay plus what the plan is."""

    heading: str
    phase: str
    clock: str
    plan: str
    blocking: str


def summary(
    session: Session | None,
    now_wall_ms: int,
    now_boot_ms: int,
    task: str = "",
    blocking: tuple[str, ...] = (),
) -> SummaryLines:
    if session is None:
        return SummaryLines(
            heading="No session running",
            phase="Start one to begin holding apps",
            clock="",
            plan="",
            blocking=", ".join(blocking) or "nothing configured",
        )

    plan = session.settings.build_plan()
    plan_text = (
        f"{len(plan.phases)} phases, {format_span(plan.total_ms)}, "
        f"{session.settings.focus_minutes} min focus"
    )
    snapshot = session.snapshot(now_wall_ms, now_boot_ms)
    if snapshot is None:
        return SummaryLines(
            heading=task or "Session finished",
            phase="Finished, waiting to be cleared",
            clock="",
            plan=plan_text,
            blocking=", ".join(blocking) or "nothing",
        )

    return SummaryLines(
        heading=task or "Focus session",
        phase=f"{PHASE_LABELS[snapshot.kind]}, phase {snapshot.human_index} of {snapshot.total_phases}",
        clock=format_clock(snapshot.remaining_ms),
        plan=plan_text,
        blocking=", ".join(blocking) or "nothing",
    )
