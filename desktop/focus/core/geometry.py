"""
Dragging a window, as arithmetic rather than as a toolkit feature.

The overlay used to ask the window manager to move it, with
begin_move_drag(), which is the normal way and works for a normal window. It
is a dock, chosen so Mutter stops flagging it for attention, and a dock is
furniture the compositor positions itself: the request to be moved
interactively is not honoured. So the window moves itself instead, which works
whatever the window type and whatever the compositor thinks about it.

All of it is pure. A drag is three numbers and some subtraction, and keeping it
here means the parts that actually go wrong, which are the offset and the
clamping across two monitors of different sizes, have tests rather than a
mouse.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2, self.y + self.height / 2)

    def overlap(self, other: "Rect") -> int:
        """Area shared with another rectangle, zero if they do not touch."""
        wide = min(self.right, other.right) - max(self.x, other.x)
        tall = min(self.bottom, other.bottom) - max(self.y, other.y)
        return wide * tall if wide > 0 and tall > 0 else 0


@dataclass(frozen=True)
class Drag:
    """
    A drag in progress, as the gap between the pointer and the window corner.

    Holding the offset rather than the starting positions is what stops the
    window jumping when the drag begins: the corner keeps the same distance
    from the pointer for the whole gesture, so it moves with the cursor
    instead of snapping its corner to it.
    """

    offset_x: int
    offset_y: int

    @staticmethod
    def begin(pointer_x: int, pointer_y: int, window_x: int, window_y: int) -> "Drag":
        return Drag(offset_x=pointer_x - window_x, offset_y=pointer_y - window_y)

    def position(self, pointer_x: int, pointer_y: int) -> tuple[int, int]:
        return (pointer_x - self.offset_x, pointer_y - self.offset_y)


def nearest_monitor(window: Rect, monitors: tuple[Rect, ...]) -> Rect | None:
    """
    The monitor a window belongs to: the one it overlaps most, or if it
    overlaps none, the one whose centre is closest.

    Two monitors side by side at different heights leave gaps that are inside
    the bounding box of both and on neither screen, which is where a window
    dragged into the dead space would otherwise be lost. This machine is
    exactly that shape: 2560x1440 at the origin and 1920x1080 offset down by
    259 pixels.
    """
    if not monitors:
        return None
    best = max(monitors, key=lambda monitor: monitor.overlap(window))
    if best.overlap(window) > 0:
        return best

    window_center = window.center
    return min(
        monitors,
        key=lambda monitor: (monitor.center[0] - window_center[0]) ** 2
        + (monitor.center[1] - window_center[1]) ** 2,
    )


def clamp_to_monitors(window: Rect, monitors: tuple[Rect, ...]) -> tuple[int, int]:
    """
    A position that keeps the window on a screen.

    Clamped to one monitor rather than to the union of them all, so the window
    cannot be parked in the dead space between two screens of different
    heights. Moving between monitors still works, because the monitor is
    chosen by where the window mostly is, so it changes as the window crosses.

    A window larger than its monitor is pinned to the top left rather than
    pushed off the other side, which is the only sensible answer when it
    cannot fit.
    """
    monitor = nearest_monitor(window, monitors)
    if monitor is None:
        return (window.x, window.y)

    if window.width >= monitor.width:
        x = monitor.x
    else:
        x = min(max(window.x, monitor.x), monitor.right - window.width)
    if window.height >= monitor.height:
        y = monitor.y
    else:
        y = min(max(window.y, monitor.y), monitor.bottom - window.height)
    return (x, y)
