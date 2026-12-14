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
    screen at the size it really takes. That is a claim about the app and
    about a screen, so every number in it is held to the thing it came
    from rather than to a figure somebody typed into a stylesheet once.
    """

    def var(self, name: str) -> int:
        found = re.search(rf"--{name}: *([\d.]+);", PAGE)
        self.assertIsNotNone(found, f"the stage does not say what --{name} is")
        return int(found.group(1))

    def card_width(self) -> int:
        overlay = (ROOT / "desktop" / "focus" / "overlay.py").read_text()
        return int(re.search(r"^CARD_WIDTH = (\d+)$", overlay, re.M).group(1))

    def png_size(self, name: str) -> tuple:
        # A PNG says its own size in the IHDR, sixteen bytes in. Reading it
        # beats trusting a number beside the <img>.
        head = (ROOT / "docs" / "img" / f"{name}.png").read_bytes()[16:24]
        return int.from_bytes(head[:4], "big"), int.from_bytes(head[4:], "big")

    def test_the_width_it_draws_is_the_window_s_own(self):
        self.assertEqual(
            self.card_width(), self.var("card"),
            "the hero draws the window at a width the window does not have",
        )

    def test_the_render_it_places_is_the_render_it_measures(self):
        # --shot-* is how the picture's own height becomes a footprint on
        # the screen. Reshooting the window at another size without saying
        # so here would leave the comparison quietly wrong.
        self.assertEqual(
            self.png_size("laptop-timer"), (self.var("shot-w"), self.var("shot-h")),
            "the stage measures a render that is not the one on the page",
        )

    def test_the_caption_says_both_figures_the_comparison_is_made_of(self):
        self.assertIn(f"{self.card_width()} px wide", PAGE)
        self.assertIn(f"{self.var('screen')} px screen", PAGE)

    def test_the_footprint_is_derived_rather_than_measured_off_a_picture(self):
        # The one failure this guards against: a percentage that is right
        # today and wrong the first time a number above it moves, with
        # nothing to say so. Everything the zoom needs is a calc.
        for derived in (
            "--w: calc(var(--card) / var(--screen) * 100%)",
            "--ox: calc(100% - var(--edge) - var(--w) / 2)",
            "--oy: calc(var(--top) + var(--h) / 2)",
            "aspect-ratio: var(--screen) / var(--screen-h)",
            "width: var(--w)",
        ):
            with self.subTest(derived=derived):
                self.assertIn(derived, PAGE)

    def test_the_zoom_turns_about_the_window_and_leaves_it_centred(self):
        # Origin and travel both read the same box, so they cannot come
        # apart and leave the window sliding out of frame, and the box it
        # travels to is the middle of the screen.
        self.assertIn("transform-origin: var(--ox) var(--oy)", PAGE)
        self.assertIn("translate(calc(50% - var(--ox)), calc(50% - var(--oy)))", PAGE)

    def test_it_has_both_states_and_a_way_between_them(self):
        for piece in ('class="stage"', 'class="screen"', 'class="float"', 'id="stagePlay"'):
            with self.subTest(piece=piece):
                self.assertIn(piece, PAGE)
        self.assertIn(".stage.out .screen", PAGE, "nothing describes the second state")
        self.assertIn("classList.toggle('out'", PAGE, "nothing moves between them")

    def test_the_picture_comes_before_everything_it_is_selling(self):
        # The window at its real size is the argument. The version line, the
        # headline and the download buttons are all things you read once it
        # has been made, so the page opens on the screen and nothing else.
        for later in ('class="eyebrow"', "<h1>", 'class="cta"'):
            with self.subTest(later=later):
                self.assertLess(
                    PAGE.index('class="stage"'), PAGE.index(later),
                    f"the hero's picture has fallen below {later}",
                )

    def test_the_screen_is_drawn_inside_the_laptop_s_lid(self):
        # The frame is only honest while it holds the thing it frames: a
        # lid that drifts away from the stage is a picture of a laptop with
        # a screenshot beside it.
        frame = PAGE[PAGE.index('class="laptop"'):PAGE.index('class="hero"')]
        self.assertLess(
            frame.index('class="lid"'), frame.index('class="stage"'),
            "the stage is not inside the lid",
        )
        self.assertIn('class="deck"', frame)

    def test_motion_can_be_turned_off(self):
        # Both halves: the transitions go away, and the page lands in the
        # state that carries the information rather than the one that only
        # looks nice.
        self.assertIn("@media (prefers-reduced-motion: reduce)", PAGE)
        self.assertIn("prefers-reduced-motion: reduce", PAGE.split("<script>")[-1])


class ThePhoneShowsTheSameSessionAsTheLaptop(unittest.TestCase):
    """
    The hero's claim is one session on two devices, so the two pictures
    have to be the same instant. The laptop is a render, shot by
    tools/shoot_overlay.py at a particular point in a particular plan; the
    phone is markup. Reshooting the render at another moment and leaving
    the phone where it was would leave the page quietly showing two
    different sessions side by side, which is the one thing it says
    cannot happen.
    """

    def phone(self) -> str:
        return PAGE[PAGE.index('class="phone"'):PAGE.index('class="hero"')]

    def test_its_clock_is_the_render_s_own_instant(self):
        tool = (ROOT / "tools" / "shoot_overlay.py").read_text()
        minutes = int(re.search(r"focus_minutes=(\d+)", tool).group(1))
        whole, part = re.search(
            r"effort_ms=(\d+) \* MINUTE_MS \+ ([\d_]+)", tool,
        ).groups()
        earned = int(whole) * 60_000 + int(part.replace("_", ""))
        left = minutes * 60_000 - earned
        # formatClock in android/.../core/Format.kt, which is how the phone
        # writes this: whole seconds, rounded up, m:ss under an hour.
        seconds = (left + 999) // 1000
        self.assertIn(
            f"{seconds // 60}:{seconds % 60:02d}", self.phone(),
            "the phone and the laptop are showing different moments",
        )

    def test_its_words_are_the_app_s_own_words(self):
        strings = (ROOT / "android" / "app" / "src" / "main" / "res"
                   / "values" / "strings.xml").read_text()
        phone = self.phone()
        for name in ("phase_focus", "action_end_session",
                     "tab_timer", "tab_apps", "tab_pc", "tab_setup"):
            with self.subTest(string=name):
                said = re.search(
                    rf'<string name="{name}">([^<]+)</string>', strings,
                ).group(1)
                self.assertIn(
                    f">{said}<", phone,
                    f"the phone does not say what the app calls {name}",
                )


class TheStylesheetStillCoversThePage(unittest.TestCase):
    """
    One file holds the markup and the stylesheet, and editing it in place
    can take a rule out from under something that is still on the page.
    That failure is silent: the page loads, and a heading quietly falls
    back to the body font. Every class the markup uses has to be a class
    the stylesheet knows about.
    """

    def test_every_class_the_page_uses_is_styled(self):
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        body = PAGE[PAGE.index("</style>"):]
        used = set()
        for group in re.findall(r'class="([^"]+)"', body):
            used.update(group.split())
        self.assertGreater(len(used), 40, "the markup scan found almost nothing")
        for name in sorted(used):
            with self.subTest(css_class=name):
                # assertTrue, not assertRegex: a failure here should name
                # the class, not print the whole stylesheet back.
                self.assertTrue(
                    re.search(r"\." + re.escape(name) + r"(?![\w-])", style),
                    f"the page uses .{name} and nothing styles it",
                )


if __name__ == "__main__":
    unittest.main()
