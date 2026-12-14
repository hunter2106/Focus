"""
Keeps the website's claims about the app true.

docs/index.html is the one file here that nobody runs, so nothing finds out
when it stops matching the thing it describes. Three kinds of drift have
somewhere to be caught:

  * figures whose arrows were drawn from a render that no longer exists
  * the extension's two pages, rebuilt in the page's own markup rather than
    photographed, so they can quietly stop saying what the extension says
  * numbers the app owns, written out in words beside a screenshot

None of this checks that the page looks right. It checks that it is not
lying.
"""

import json
import pathlib
import re
import unittest


def repo_root() -> pathlib.Path:
    for candidate in pathlib.Path(__file__).resolve().parents:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("no .git above this file")


ROOT = repo_root()
PAGE = (ROOT / "docs" / "index.html").read_text()

#: The figures the drawing tool owns, and the probe each one is drawn from.
FIGURES = {
    "window": "laptop-timer",
    "start": "laptop-timer",
    "plan": "laptop-plan",
}


class TheFiguresAreDrawnFromTheRealWindow(unittest.TestCase):
    def test_every_figure_has_its_markers_and_was_filled(self):
        for slug in FIGURES:
            with self.subTest(slug=slug):
                block = re.search(
                    f"<!-- guide:{slug} -->(.*?)<!-- /guide:{slug} -->",
                    PAGE,
                    re.DOTALL,
                )
                self.assertIsNotNone(block, f"guide:{slug} has no markers")
                drawn = block.group(1)
                self.assertIn('<svg class="figure"', drawn)
                self.assertIn('<ol class="legend">', drawn, "no narrow screen fallback")

    def test_every_figure_shows_a_picture_that_exists(self):
        for name in set(FIGURES.values()):
            with self.subTest(name=name):
                self.assertTrue((ROOT / "docs" / "img" / f"{name}.png").is_file())
                self.assertTrue(
                    (ROOT / "docs" / "img" / f"{name}.json").is_file(),
                    "the probe is what the arrows are drawn from and is not optional",
                )

    def test_every_arrow_lands_inside_the_picture_it_points_at(self):
        # The one failure a drawing tool makes that still produces a figure:
        # a leader starting outside the screenshot, which reads as an arrow
        # pointing at nothing. The anchors come from the probe, so this is a
        # check that the probe and the picture are the same render.
        for slug, name in FIGURES.items():
            probe = json.loads((ROOT / "docs" / "img" / f"{name}.json").read_text())
            with self.subTest(slug=slug):
                for part, (x, y, wide, tall) in probe["parts"].items():
                    self.assertLessEqual(
                        x + wide, probe["width"], f"{part} is off the right edge"
                    )
                    self.assertLessEqual(
                        y + tall, probe["height"], f"{part} is below the picture"
                    )

    def test_the_example_day_is_nobody_s_real_day(self):
        # The screenshots used to carry the author's own task list. Three
        # plain words instead, checked here because the day lives in the
        # screenshot tool and the page is where it ends up.
        shooter = (ROOT / "tools" / "shoot_overlay.py").read_text()
        for task in ('Task(name="Study"', 'Task(name="Project"', 'Task(name="Work"'):
            self.assertIn(task, shooter)
        self.assertNotIn("DSA", PAGE)
        self.assertNotIn("segment trees", PAGE)


class TheBrowserPagesSayWhatTheExtensionSays(unittest.TestCase):
    """
    The blocked page and the popup are rebuilt in the page's own markup
    rather than photographed, so they stay sharp and the theme reaches them.
    The cost of a copy is that it can go stale, and this is what stops it.
    """

    def test_the_blocked_page_headline_is_the_extension_s(self):
        blocked = (ROOT / "extension" / "blocked.html").read_text()
        headline = re.search(r"<h1>(.*?)</h1>", blocked, re.DOTALL).group(1)
        words = re.sub(r"<[^>]+>", "", headline).strip()
        self.assertIn(words, re.sub(r"<[^>]+>", "", PAGE))

    def test_the_blocked_page_reason_is_the_one_the_code_writes(self):
        session = (ROOT / "extension" / "src" / "session.js").read_text()
        template = re.search(r"return `(Blocked because[^`]*)`", session).group(1)
        # `Blocked because it is not part of ${task}.` with a real task in it.
        shown = template.replace("${task}", '"Study"')
        self.assertIn(shown, PAGE)

    def test_every_button_the_popup_has_is_on_the_page(self):
        popup = (ROOT / "extension" / "popup.html").read_text()
        for label in re.findall(r"<button[^>]*>([^<]+)</button>", popup):
            with self.subTest(label=label):
                self.assertIn(label.strip(), PAGE)


class TheNumbersItQuotesAreTheRealOnes(unittest.TestCase):
    def test_the_stillness_it_names_is_the_threshold(self):
        import sys

        sys.path.insert(0, str(ROOT / "desktop"))
        from focus.core.activity import IDLE_THRESHOLD_MS

        words = {10: "Ten", 15: "Fifteen", 20: "Twenty", 30: "Thirty"}
        seconds = IDLE_THRESHOLD_MS // 1000
        self.assertIn(
            f"{words.get(seconds, seconds)} seconds of stillness",
            PAGE,
            "the page names a threshold the app does not use",
        )

    def test_every_command_it_shows_is_a_command_focusctl_has(self):
        # Read off the source rather than off a built parser, because the
        # parser is built inside main() and building one here would mean
        # exporting a function for a test to call. The page quoting a
        # command that does not exist is the failure worth catching.
        cli = (ROOT / "desktop" / "focus" / "cli.py").read_text()
        # The table main() builds the subcommands from: ("name", handler,
        # "help"). add_parser takes a variable, so there is nothing to match
        # at the call itself.
        known = set(re.findall(r'\(\s*"([a-z-]+)",\s*cmd_[a-z_]+,', cli))
        self.assertIn("start", known, "nothing was read out of the cli at all")
        shown = set(re.findall(r"focusctl ([a-z-]+)", PAGE)) - {""}
        unknown = sorted(name for name in shown if name not in known)
        self.assertEqual(
            unknown, [], f"the page shows focusctl commands that do not exist: {unknown}"
        )


class TheHeroShowsTheWindowAtItsRealSize(unittest.TestCase):
    """
    The hero's whole point is the second state: the timer parked on a
    screen at the size it really takes. That is a claim about the app, so
    it is held to the app's own figure rather than to a number somebody
    typed into a stylesheet once.
    """

    def card_width(self) -> int:
        overlay = (ROOT / "desktop" / "focus" / "overlay.py").read_text()
        return int(re.search(r"^CARD_WIDTH = (\d+)$", overlay, re.M).group(1))

    def test_the_width_it_draws_is_the_window_s_own(self):
        drawn = int(re.search(r"--card: (\d+)", PAGE).group(1))
        self.assertEqual(
            self.card_width(), drawn,
            "the hero draws the window at a width the window does not have",
        )

    def test_and_the_caption_says_that_same_number(self):
        self.assertIn(f"{self.card_width()} px wide", PAGE)

    def test_the_picture_is_sized_from_those_numbers_rather_than_typed(self):
        # A percentage typed in by hand would be right today and wrong the
        # first time either number moves, with nothing to say so.
        self.assertIn("width: calc(var(--card) / var(--screen) * 100%)", PAGE)

    def test_it_has_both_states_and_a_way_between_them(self):
        for piece in ('class="stage"', 'class="screen"', 'class="float"', 'id="stagePlay"'):
            with self.subTest(piece=piece):
                self.assertIn(piece, PAGE)
        self.assertIn(".stage.out .screen", PAGE, "nothing describes the second state")
        self.assertIn("classList.toggle('out'", PAGE, "nothing moves between them")

    def test_motion_can_be_turned_off(self):
        # Both halves: the transitions go away, and the page lands in the
        # state that carries the information rather than the one that only
        # looks nice.
        self.assertIn("@media (prefers-reduced-motion: reduce)", PAGE)
        self.assertIn("prefers-reduced-motion: reduce", PAGE.split("<script>")[-1])


if __name__ == "__main__":
    unittest.main()
