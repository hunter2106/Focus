"""
Tests for dragging the overlay and keeping it on a screen.

The monitor layout used here is this machine's real one, read from xrandr:
2560x1440 at the origin and 1920x1080 offset 2560 across and 259 down. That
shape matters, because two screens of different heights side by side leave a
region that is inside the bounding box of both and on neither, and a window
dragged there would be lost.
"""

import unittest

from focus.core.geometry import Drag, Rect, clamp_to_monitors, nearest_monitor

LEFT = Rect(0, 0, 2560, 1440)
RIGHT = Rect(2560, 259, 1920, 1080)
MONITORS = (LEFT, RIGHT)
SIZE = (178, 83)


def window(x, y, width=SIZE[0], height=SIZE[1]):
    return Rect(x, y, width, height)


class Rectangles(unittest.TestCase):
    def test_edges_and_centre(self):
        rect = Rect(10, 20, 100, 50)
        self.assertEqual((rect.right, rect.bottom), (110, 70))
        self.assertEqual(rect.center, (60.0, 45.0))

    def test_overlap_is_the_shared_area(self):
        self.assertEqual(Rect(0, 0, 10, 10).overlap(Rect(5, 5, 10, 10)), 25)

    def test_rectangles_that_only_touch_do_not_overlap(self):
        self.assertEqual(Rect(0, 0, 10, 10).overlap(Rect(10, 0, 10, 10)), 0)

    def test_rectangles_apart_do_not_overlap(self):
        self.assertEqual(Rect(0, 0, 10, 10).overlap(Rect(50, 50, 10, 10)), 0)


class DraggingHoldsTheOffset(unittest.TestCase):
    def test_the_window_keeps_its_distance_from_the_pointer(self):
        # Holding the offset is what stops the corner snapping to the cursor
        # the instant the drag begins.
        drag = Drag.begin(pointer_x=2450, pointer_y=80, window_x=2400, window_y=51)
        self.assertEqual((drag.offset_x, drag.offset_y), (50, 29))
        self.assertEqual(drag.position(2450, 80), (2400, 51))

    def test_the_window_follows_the_pointer_exactly(self):
        drag = Drag.begin(100, 100, 90, 90)
        self.assertEqual(drag.position(200, 300), (190, 290))
        self.assertEqual(drag.position(0, 0), (-10, -10))

    def test_grabbing_the_very_corner_means_no_offset(self):
        drag = Drag.begin(400, 400, 400, 400)
        self.assertEqual((drag.offset_x, drag.offset_y), (0, 0))
        self.assertEqual(drag.position(10, 10), (10, 10))


class WhichMonitorAWindowIsOn(unittest.TestCase):
    def test_a_window_well_inside_one_belongs_to_it(self):
        self.assertEqual(nearest_monitor(window(100, 100), MONITORS), LEFT)
        self.assertEqual(nearest_monitor(window(3000, 500), MONITORS), RIGHT)

    def test_a_window_straddling_two_belongs_to_the_one_it_covers_most(self):
        # 20 pixels on the left screen, the rest on the right.
        self.assertEqual(nearest_monitor(window(2540, 500), MONITORS), RIGHT)
        # The other way round.
        self.assertEqual(nearest_monitor(window(2400, 500), MONITORS), LEFT)

    def test_a_window_in_the_dead_space_falls_back_to_the_nearest(self):
        # Below the right screen's top edge but past the left screen's width:
        # inside the bounding box of the pair, on neither panel.
        self.assertEqual(nearest_monitor(window(3000, 10), MONITORS), RIGHT)

    def test_with_no_monitors_there_is_no_answer(self):
        self.assertIsNone(nearest_monitor(window(0, 0), ()))


class KeepingItOnScreen(unittest.TestCase):
    def test_a_window_already_inside_is_left_alone(self):
        self.assertEqual(clamp_to_monitors(window(1000, 500), MONITORS), (1000, 500))

    def test_it_cannot_be_dragged_off_the_top_or_left(self):
        self.assertEqual(clamp_to_monitors(window(-200, -200), MONITORS), (0, 0))

    def test_it_cannot_be_dragged_off_the_right_of_its_monitor(self):
        # 2450 puts 110 of its 178 pixels on the left screen, so that is the
        # one it belongs to, and it gets pulled back to fit. At 2500 it is
        # mostly on the right screen instead and the answer changes, which is
        # the handover below.
        x, _ = clamp_to_monitors(window(2450, 500), MONITORS)
        self.assertEqual(x, LEFT.width - SIZE[0])

    def test_the_handover_between_monitors_happens_at_the_halfway_point(self):
        # Dragging rightwards across the seam: while most of the window is on
        # the left screen it is held there, and the moment most of it is on
        # the right screen it is released onto that one. Without this the
        # clamp either traps it on one screen or lets it sit in the seam.
        held_left = clamp_to_monitors(window(2470, 500), MONITORS)
        self.assertEqual(held_left[0], LEFT.right - SIZE[0])
        on_right = clamp_to_monitors(window(2480, 500), MONITORS)
        self.assertEqual(on_right[0], RIGHT.x)

    def test_it_cannot_be_dragged_off_the_bottom(self):
        _, y = clamp_to_monitors(window(100, 1430), MONITORS)
        self.assertEqual(y, LEFT.height - SIZE[1])

    def test_the_second_monitors_offset_is_respected(self):
        # The right screen starts 259 pixels down, so the top of it is not
        # zero, and a naive clamp would put the window above the panel.
        self.assertEqual(clamp_to_monitors(window(3000, 0), MONITORS), (3000, 259))
        x, _ = clamp_to_monitors(window(4400, 900), MONITORS)
        self.assertEqual(x, RIGHT.right - SIZE[0])

    def test_it_can_still_be_moved_between_monitors(self):
        # The clamp must not trap it on the screen it started on: once it is
        # mostly on the other one, it is clamped to that one instead.
        self.assertEqual(clamp_to_monitors(window(3000, 500), MONITORS), (3000, 500))

    def test_the_default_corner_on_this_machine_is_fully_on_screen(self):
        # This caught a real bug: the overlay was placed 160 pixels from the
        # right edge while being 178 wide, so it hung 18 pixels off the side.
        placed = clamp_to_monitors(window(LEFT.right - SIZE[0] - 24, 51), MONITORS)
        self.assertEqual(placed, (LEFT.right - SIZE[0] - 24, 51))
        self.assertLessEqual(placed[0] + SIZE[0], LEFT.right)

    def test_a_window_bigger_than_its_monitor_is_pinned_rather_than_pushed_away(self):
        huge = window(500, 500, width=3000, height=2000)
        self.assertEqual(clamp_to_monitors(huge, MONITORS), (LEFT.x, LEFT.y))

    def test_with_no_monitors_the_position_is_left_as_it_is(self):
        self.assertEqual(clamp_to_monitors(window(7, 9), ()), (7, 9))

    def test_a_single_monitor_setup_works_too(self):
        one = (Rect(0, 27, 1920, 1053),)
        self.assertEqual(clamp_to_monitors(window(-5, 0), one), (0, 27))
        x, y = clamp_to_monitors(window(5000, 5000), one)
        self.assertEqual((x, y), (1920 - SIZE[0], 27 + 1053 - SIZE[1]))


if __name__ == "__main__":
    unittest.main()
