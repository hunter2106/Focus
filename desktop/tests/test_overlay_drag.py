"""
The overlay's dragging, driven by synthetic events.

The arithmetic has its own tests in test_geometry.py. What this covers is the
wiring, which is the part that was wrong: the window used to ask the window
manager for an interactive move, and Mutter ignores that for a dock. Pure
tests would have passed throughout.

It needs a display, so it skips where there is none, which is the case on a CI
runner. It opens no visible window: the overlay is only shown by apply(), and
nothing here calls it.
"""

import os
import types
import unittest


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def press(button, x, y):
    return types.SimpleNamespace(button=button, x_root=x, y_root=y, time=0)


@unittest.skipUnless(have_display(), "needs a display")
class DraggingTheOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from focus import overlay
        except (ImportError, ValueError) as error:
            raise unittest.SkipTest(f"GTK unavailable: {error}")
        cls.overlay_module = overlay

    def setUp(self):
        import tempfile
        from pathlib import Path

        from focus.store import SessionStore

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = self.overlay_module.Overlay(
            SessionStore(Path(directory.name) / "session.json")
        )
        self.addCleanup(self.window.destroy)
        self.moved = []
        self.window.move = lambda x, y: self.moved.append((x, y))
        self.window.get_position = lambda: self.moved[-1] if self.moved else (500, 400)
        self.window.get_size = lambda: (178, 83)
        # One monitor, so the clamping in these cases is predictable.
        self.window._monitors = lambda: (self.overlay_module.Rect(0, 27, 2560, 1413),)

    def test_a_press_begins_a_drag_and_consumes_the_event(self):
        self.assertTrue(self.window._on_press(None, press(1, 550, 430)))
        self.assertIsNotNone(self.window._drag)
        self.assertEqual((self.window._drag.offset_x, self.window._drag.offset_y), (50, 30))

    def test_moving_the_pointer_moves_the_window_by_the_same_amount(self):
        self.window._on_press(None, press(1, 550, 430))
        self.window._on_motion(None, press(1, 750, 630))
        self.assertEqual(self.moved[-1], (700, 600))

    def test_the_window_keeps_its_grab_offset_for_the_whole_drag(self):
        # The corner must not snap to the cursor.
        self.window._on_press(None, press(1, 550, 430))
        for pointer, expected in (((600, 500), (550, 470)), ((900, 900), (850, 870))):
            self.window._on_motion(None, press(1, *pointer))
            with self.subTest(pointer=pointer):
                self.assertEqual(self.moved[-1], expected)

    def test_motion_without_a_press_does_nothing(self):
        self.assertFalse(self.window._on_motion(None, press(1, 900, 900)))
        self.assertEqual(self.moved, [])

    def test_a_drag_cannot_push_it_off_screen(self):
        self.window._on_press(None, press(1, 500, 400))
        self.window._on_motion(None, press(1, 9000, 9000))
        x, y = self.moved[-1]
        self.assertEqual(x, 2560 - 178)
        self.assertEqual(y, 27 + 1413 - 83)

    def test_a_drag_cannot_push_it_under_the_top_bar(self):
        # Clamped to the work area, not the whole screen, so it cannot hide
        # half way under the GNOME panel.
        self.window._on_press(None, press(1, 500, 400))
        self.window._on_motion(None, press(1, -500, -500))
        self.assertEqual(self.moved[-1], (0, 27))

    def test_releasing_ends_the_drag_and_saves_where_it_was_left(self):
        saved = []
        self.overlay_module._save_position = lambda x, y: saved.append((x, y))
        self.window._on_press(None, press(1, 550, 430))
        self.window._on_motion(None, press(1, 800, 700))
        self.assertTrue(self.window._on_release(None, press(1, 800, 700)))
        self.assertIsNone(self.window._drag)
        self.assertEqual(saved, [(750, 670)])

    def test_releasing_a_button_that_was_not_dragging_is_ignored(self):
        self.assertFalse(self.window._on_release(None, press(1, 0, 0)))

    def test_releasing_a_different_button_does_not_end_the_drag(self):
        self.window._on_press(None, press(1, 550, 430))
        self.assertFalse(self.window._on_release(None, press(3, 550, 430)))
        self.assertIsNotNone(self.window._drag)

    def test_a_right_click_closes_rather_than_dragging(self):
        closed = []
        self.window._on_close = lambda *_: closed.append(True)
        self.assertTrue(self.window._on_press(None, press(3, 550, 430)))
        self.assertEqual(closed, [True])
        self.assertIsNone(self.window._drag)

    def test_an_unknown_button_is_left_to_gtk(self):
        self.assertFalse(self.window._on_press(None, press(8, 550, 430)))


if __name__ == "__main__":
    unittest.main()
