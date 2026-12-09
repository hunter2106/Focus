"""
The window behind the "more details" button: a bar a day, and the figures.

The floating timer says what is happening now. This says what the last few
weeks looked like, which is a different question and does not belong in a
window that has to stay out of the way.

Nothing here decides anything. How tall a bar is and what colour it should be
are both answered in core/history.py, which is pure, tested, and tested
against the phone through a fixture so the two devices cannot draw the same
records differently. What is left here is pixels, which is the one part that
is allowed to differ between a cairo context and a Compose canvas.

The day labels are the exception and are built here rather than in core. A
label needs to know what weekday a timestamp falls on, which needs a timezone,
and keeping core free of that is what lets the fixture be trusted on a machine
in IST and in CI in UTC. The cost is that the labels are not pinned by the
fixture; they are a date formatted two ways, which is the least interesting
thing in this file.
"""

from __future__ import annotations

import datetime

# Before gi. This module is imported on its own by the test that opens the
# history window, so it is a way into GDK that does not pass through
# overlay.py, and a display opened here with no lock and no backend pinned is
# what made the suite abort one run in four. See focus/x11.py.
from . import x11  # noqa: F401

import gi

gi.require_version("Gtk", "3.0")

from gi.repository import Gtk  # noqa: E402

from .core.activity import format_worked
from .core.history import (
    MONTH_DAYS,
    WEEK_DAYS,
    DayState,
    History,
    history_for,
    window,
)
from .core.tasks import Day
from .daemon import now_wall_ms
from .tracking import ActivityStore, config_path, day_start_wall_ms, load_day

#: The palette, matching the floating timer's own so the two windows look
#: like one application. Green, orange and red are the three states; the
#: numbers are the same ones the timer already uses for a filled bar and a
#: focus phase, with a red of the same family added for a day that got away.
INK = (0.98, 0.98, 0.98)
MUTED = (0.98, 0.98, 0.98, 0.45)
GRID = (1.0, 1.0, 1.0, 0.10)
BACKGROUND = (0.086, 0.086, 0.102)

STATE_COLOURS = {
    DayState.MET: (0.29, 0.87, 0.50),
    DayState.PARTIAL: (0.98, 0.57, 0.24),
    DayState.MISSED: (0.97, 0.44, 0.44),
}

#: The backdrop: time inside a focus block that something was watching, which
#: the solid bar in front of it is the worked part of. Grey rather than a
#: paler green, because it is not a weaker version of having met the goal, it
#: is a different fact. Dim enough that a chart of full bars still reads as
#: bars rather than as a grey field.
BACKDROP = (1.0, 1.0, 1.0, 0.13)

#: The goal line. Brighter than the grid, because it is the one line on the
#: chart that means something, and dashed so it reads as a target rather than
#: as the top of the chart.
GOAL_LINE = (0.98, 0.98, 0.98, 0.55)
GOAL_DASH = (4.0, 4.0)

#: Room for the labels under the bars and the figure above them.
PAD_LEFT = 12
PAD_RIGHT = 12
PAD_TOP = 18
LABEL_HEIGHT = 18

#: The smallest bar a day with any work at all gets, in pixels. A twenty
#: minute day against a six hour goal is under one pixel, and drawing it as
#: nothing says you did not work, which is not the same thing.
MIN_VISIBLE = 2


def weekday_label(day_start_wall_ms_value: int) -> str:
    """
    Two letters for the weekday, for a week's worth of bars.

    Two rather than one. A single letter gives T for Tuesday and Thursday and
    S for Saturday and Sunday, so four of the seven labels on a week's chart
    are ambiguous, which is most of them.
    """
    moment = datetime.datetime.fromtimestamp(day_start_wall_ms_value / 1000)
    return moment.strftime("%a")[:2]


def date_label(day_start_wall_ms_value: int) -> str:
    """The day of the month, for a month's worth."""
    moment = datetime.datetime.fromtimestamp(day_start_wall_ms_value / 1000)
    return str(moment.day)


class Chart(Gtk.DrawingArea):
    """
    The bars, the dotted goal line, and a label under each day.

    A DrawingArea rather than a grid of widgets because thirty bars as thirty
    widgets is thirty style contexts to keep in step, and because the goal
    line has to cross them.
    """

    def __init__(self, history: History | None = None):
        super().__init__()
        self.history = history
        self.set_size_request(560, 180)
        self.connect("draw", self._on_draw)

    def show_history(self, history: History) -> None:
        self.history = history
        self.queue_draw()

    def _on_draw(self, _widget, context) -> bool:
        width = self.get_allocated_width()
        height = self.get_allocated_height()

        context.set_source_rgb(*BACKGROUND)
        context.paint()

        history = self.history
        if history is None or not history.bars:
            self._say(context, width, height, "Nothing tracked yet")
            return False
        if history.goal_ms <= 0:
            self._say(context, width, height, "No daily goal set")
            return False

        plot_height = height - LABEL_HEIGHT - PAD_TOP
        if plot_height <= 10 or width <= PAD_LEFT + PAD_RIGHT:
            return False

        baseline = PAD_TOP + plot_height
        # The scale is the chart's, not this window's: core decides what the
        # top is worth so the phone draws the same fortnight the same shape.
        scale_ms = history.scale_ms
        goal_y = baseline - plot_height * history.goal_height

        inner = width - PAD_LEFT - PAD_RIGHT
        count = len(history.bars)
        slot = inner / count
        # A quarter of the slot as the gap, floored so thirty bars still have
        # a visible body rather than becoming a gradient of gaps.
        bar_width = max(2.0, slot * 0.7)

        self._baseline(context, PAD_LEFT, baseline, width - PAD_RIGHT)

        for index, bar in enumerate(history.bars):
            centre = PAD_LEFT + slot * (index + 0.5)
            left = centre - bar_width / 2
            # height, not share: share is worked over the goal and caps at
            # the goal, which would draw an eight hour day and a six hour one
            # at the same height and make the target line decoration.
            # The backdrop first, so the worked bar sits in front of it and
            # the part that shows above is exactly the part you sat through
            # without working.
            sat = plot_height * bar.watched_height(scale_ms)
            if bar.watched_ms > 0:
                sat = max(sat, MIN_VISIBLE)
            if sat > 0:
                context.set_source_rgba(*BACKDROP)
                self._rounded(context, left, baseline - sat, bar_width, sat)
                context.fill()

            tall = plot_height * bar.height(scale_ms)
            if bar.worked_ms > 0:
                tall = max(tall, MIN_VISIBLE)
            if tall > 0:
                context.set_source_rgb(*STATE_COLOURS[bar.state])
                self._rounded(context, left, baseline - tall, bar_width, tall)
                context.fill()

            label = weekday_label(bar.day_start_wall_ms) if count <= WEEK_DAYS \
                else date_label(bar.day_start_wall_ms)
            self._label(context, label, centre, baseline + LABEL_HEIGHT - 5)

        # Last, so it sits over the bars: the line is the thing being compared
        # against and a bar drawn on top of it hides exactly the comparison.
        self._goal(context, PAD_LEFT, goal_y, width - PAD_RIGHT, history.goal_ms)
        return False

    # -- the pieces ----------------------------------------------------

    def _rounded(self, context, x, y, w, h) -> None:
        """A bar with a rounded top, or a plain one when it is too short."""
        radius = min(3.0, w / 2, h)
        if radius <= 1:
            context.rectangle(x, y, w, h)
            return
        context.new_path()
        context.move_to(x, y + h)
        context.line_to(x, y + radius)
        context.arc(x + radius, y + radius, radius, 3.14159, 4.71239)
        context.line_to(x + w - radius, y)
        context.arc(x + w - radius, y + radius, radius, 4.71239, 0)
        context.line_to(x + w, y + h)
        context.close_path()

    def _baseline(self, context, x0, y, x1) -> None:
        context.set_source_rgba(*GRID)
        context.set_line_width(1.0)
        context.move_to(x0, y + 0.5)
        context.line_to(x1, y + 0.5)
        context.stroke()

    def _goal(self, context, x0, y, x1, goal_ms) -> None:
        context.set_source_rgba(*GOAL_LINE)
        context.set_line_width(1.0)
        context.set_dash(list(GOAL_DASH))
        context.move_to(x0, y + 0.5)
        context.line_to(x1, y + 0.5)
        context.stroke()
        context.set_dash([])

        context.select_font_face("Sans")
        context.set_font_size(10)
        text = format_worked(goal_ms)
        extents = context.text_extents(text)
        context.set_source_rgba(*MUTED)
        context.move_to(x1 - extents.width, y - 4)
        context.show_text(text)

    def _label(self, context, text, centre_x, y) -> None:
        context.select_font_face("Sans")
        context.set_font_size(10)
        extents = context.text_extents(text)
        context.set_source_rgba(*MUTED)
        context.move_to(centre_x - extents.width / 2, y)
        context.show_text(text)

    def _say(self, context, width, height, text) -> None:
        context.select_font_face("Sans")
        context.set_font_size(12)
        extents = context.text_extents(text)
        context.set_source_rgba(*MUTED)
        context.move_to((width - extents.width) / 2, height / 2)
        context.show_text(text)


class DetailsWindow(Gtk.Window):
    """
    The window itself: a chart, a seven or thirty day switch, and the figures.

    It reads the activity file directly rather than asking the daemon. It runs
    as you, in the same process as the timer that owns that file, so going via
    a root owned daemon to read your own hours would be two hops to arrive
    back where it started.
    """

    def __init__(self, store: ActivityStore | None = None, day: Day | None = None):
        super().__init__(title="Focus · history")
        self.store = store or ActivityStore()
        self._day = day
        self.days_shown = WEEK_DAYS
        self.set_default_size(620, 400)
        self.set_border_width(0)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_margin_top(14)
        outer.set_margin_bottom(14)
        outer.set_margin_start(16)
        outer.set_margin_end(16)
        self.add(outer)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.heading = Gtk.Label(xalign=0.0)
        self.heading.get_style_context().add_class("details-heading")
        header.pack_start(self.heading, True, True, 0)

        self.week_button = Gtk.RadioButton.new_with_label_from_widget(None, "7 days")
        self.month_button = Gtk.RadioButton.new_with_label_from_widget(
            self.week_button, "30 days"
        )
        for button, count in ((self.week_button, WEEK_DAYS), (self.month_button, MONTH_DAYS)):
            button.set_mode(False)
            button.connect("toggled", self._on_window_changed, count)
            header.pack_start(button, False, False, 0)
        outer.pack_start(header, False, False, 0)

        self.chart = Chart()
        self.chart.set_margin_top(10)
        self.chart.set_margin_bottom(2)
        outer.pack_start(self.chart, True, True, 0)

        # A bar means two things now, so one line says which is which. The
        # figures below give the same fact as a number; this is for the
        # moment before you have read them.
        self.legend = Gtk.Label(xalign=0.0)
        self.legend.get_style_context().add_class("details-legend")
        self.legend.set_text(
            "Grey behind a bar is time in the block you were not working"
        )
        self.legend.set_margin_bottom(8)
        outer.pack_start(self.legend, False, False, 0)

        # The figures, one per line, in the order you would ask them: how
        # much, how fast, how often, how many in a row, this week, and how
        # much of the sitting was work.
        self.figures = {}
        grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for key in ("total", "average", "goal", "streak", "week", "effort"):
            label = Gtk.Label(xalign=0.0)
            label.get_style_context().add_class("details-figure")
            self.figures[key] = label
            grid.pack_start(label, False, False, 0)
        outer.pack_start(grid, False, False, 0)

        self._style()
        self.refresh()

    def _style(self) -> None:
        css = b"""
        window { background-color: #16161a; }
        label { color: #fafafa; }
        .details-heading { font-size: 14px; font-weight: 600; }
        .details-figure { font-size: 12px; color: rgba(250, 250, 250, 0.72); }
        .details-legend { font-size: 11px; color: rgba(250, 250, 250, 0.45); }
        radiobutton { color: rgba(250, 250, 250, 0.72); font-size: 11px; }
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _on_window_changed(self, button, count) -> None:
        # Both halves of a radio pair fire on a change, and only the one
        # being switched on is the answer.
        if button.get_active():
            self.days_shown = count
            self.refresh()

    def day(self) -> Day:
        """
        The day's settings, re-read each time rather than held.

        The goal can be edited in the config while this window is open, and a
        chart whose colours came from the goal as it was when the window
        opened would disagree with the line drawn beside them.
        """
        if self._day is not None:
            return self._day
        return load_day(config_path())

    def history(self) -> History:
        now = now_wall_ms()
        return history_for(
            self.store.load(),
            window(day_start_wall_ms(now), self.days_shown),
            self.day().daily_minutes,
        )

    def refresh(self) -> None:
        history = self.history()
        self.chart.show_history(history)
        self.heading.set_text(history.describe_total())
        self.figures["total"].set_text(f"Best day {format_worked(history.best_ms)}")
        self.figures["average"].set_text(history.describe_average())
        self.figures["goal"].set_text(history.describe_goal())
        self.figures["streak"].set_text(history.describe_streak())
        self.figures["week"].set_text(history.describe_week())
        self.figures["effort"].set_text(history.describe_effort())


def open_details(store: ActivityStore | None = None) -> DetailsWindow:
    """Build the window and show it. Returns it, so a caller can keep one."""
    window_ = DetailsWindow(store=store)
    window_.show_all()
    return window_
