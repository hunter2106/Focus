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
from html.parser import HTMLParser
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
        # --shot-* is how the window's own height becomes a footprint on
        # the screen, and the card is drawn to it rather than to whatever
        # its contents happen to come to. The window on the hero is markup
        # because it has to be able to change phase, so the real render is
        # what holds it to a shape: reshoot it at another size without
        # saying so here and the comparison goes quietly wrong.
        self.assertEqual(
            self.png_size("laptop-timer"), (self.var("shot-w"), self.var("shot-h")),
            "the stage measures a render that is not the one on the page",
        )
        self.assertIn(
            ".tcard { aspect-ratio: var(--shot-w) / var(--shot-h)", PAGE,
            "the window on the hero is no longer the render's shape",
        )

    def test_the_phase_word_is_centred_by_construction(self):
        """
        Auto margins look like they centre a thing in a flex row, and do
        not when anything else in the row has one: the free space is split
        three ways instead of two and the word lands off centre by a third
        of the difference between the two sides. It did, in every phase,
        for as long as the window has been drawn, and nothing in the rule
        said so.

        Two equal tracks with the word between them cannot do that. The
        row is a grid, and a measurement either side of the word is the
        same measurement written once.
        """
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        self.assertIn(
            "grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr)", style,
            "the window's top row no longer has two equal sides",
        )
        for placed in (".ctop .worked { justify-self: start",
                       ".phaselabel { justify-self: center",
                       ".ctop .shut { justify-self: end"):
            with self.subTest(rule=placed):
                self.assertIn(placed, style, "something in the top row places itself")
        row = style[style.index("  .ctop {"):style.index("  .cclock {")]
        for wrong in ("margin: 0 auto", "margin-left: auto", "margin-right: auto"):
            with self.subTest(margin=wrong):
                self.assertNotIn(wrong, row,
                                 "the top row is centring with auto margins again")

    def test_the_phone_is_drawn_at_the_shape_of_a_phone_screen(self):
        # Six screens share one frame, so the frame cannot be allowed to
        # take its height from whichever of them is showing.
        self.assertIn("aspect-ratio: var(--phone-w) / var(--phone-h)", PAGE)
        found = re.search(r"--phone-w: (\d+); --phone-h: (\d+);", PAGE)
        self.assertIsNotNone(found, "the phone does not say what shape it is")
        self.assertEqual(
            self.png_size("phone-timer"), (int(found.group(1)), int(found.group(2))),
            "the phone is not the shape of the screenshot it was measured from",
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

    def test_the_headline_names_the_picture_and_the_buttons_follow_it(self):
        """
        Headline, then the picture, then the buttons.

        This used to be the other way round, picture first and everything
        else after it, and it read badly: a headline ranged left under a
        centred animation looks like a caption that has come loose, and
        the download buttons ended up a scroll away from the thing they
        download. The order here is the fix, so it is the order asserted.
        """
        order = ('class="eyebrow"', "<h1>", 'class="sub"',
                 'class="stage"', 'class="herocta"', 'class="cta"')
        found = [PAGE.index(piece) for piece in order]
        for before, after, a, b in zip(order, order[1:], found, found[1:]):
            with self.subTest(pair=f"{before} then {after}"):
                self.assertLess(a, b, f"{before} no longer comes before {after}")

    def test_the_buttons_are_not_a_scroll_away_from_the_picture(self):
        # Nothing between the animation and the thing it is selling.
        between = PAGE[PAGE.index('class="phone"'):PAGE.index('class="cta"')]
        self.assertNotIn("<section", between, "a section wandered in between")
        self.assertNotIn("<h2", between, "a heading wandered in between")

    def test_the_screen_is_drawn_inside_the_laptop_s_lid(self):
        # The frame is only honest while it holds the thing it frames: a
        # lid that drifts away from the stage is a picture of a laptop with
        # a screenshot beside it.
        frame = PAGE[PAGE.index('class="laptop"'):PAGE.index('class="herocta"')]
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


def reel() -> dict:
    """The storyboard the hero plays, as the page's own script reads it."""
    block = re.search(
        r'<script type="application/json" id="reel">(.*?)</script>', PAGE, re.DOTALL,
    )
    assert block, "the page has no reel"
    return json.loads(block.group(1))


REEL = reel()


def resolved():
    """
    Every beat with the keys earlier beats left standing, and the clock the
    painter would be showing when it arrives.

    Written here too because a test that only read what each beat says
    would miss the two things that go wrong: a key dropped three beats ago
    and still in force, and a clock that jumps without saying so. The model
    is the painter's. The figure counts down in real time from the last one
    declared, and only while a phase is actually running.
    """
    state, anchor, out = {}, None, []
    for beat in REEL["beats"]:
        for key, value in beat.items():
            if key not in ("at", "click", "still", "skip"):
                state[key] = value
        if anchor is None:
            ticked = None
        elif anchor["phase"] in ("focus", "break"):
            ticked = anchor["left"] - (beat["at"] - anchor["at"]) / 1000
        else:
            ticked = anchor["left"]
        out.append(dict(state, at=beat["at"], ticked=ticked,
                        declared=beat.get("left"), skip=bool(beat.get("skip"))))
        if "left" in beat:
            anchor = {"at": beat["at"], "left": beat["left"], "phase": state["phase"]}
    return out


def span_of(n: int) -> int:
    """How long phase n runs, in seconds. Odd phases are focus."""
    plan = REEL["plan"]
    return (plan["focusMinutes"] if n % 2 else plan["shortBreakMinutes"]) * 60


def session_left(n: int, left: float) -> float:
    """What the whole plan has left from the middle of phase n."""
    plan = REEL["plan"]
    phases = plan["focusBlocksPerSet"] * plan["sets"] * 2 - 1
    return left + sum(span_of(i) for i in range(n + 1, phases + 1))


class TheReelIsOneStoryboard(unittest.TestCase):
    """
    The hero is a reel of a whole session now, which is a lot of state to
    get wrong quietly: a clock that counts past the end of its own phase, a
    view nothing draws, a plan that is not the app's plan, a loop that
    lands somewhere other than where it started and jumps on the way round.

    None of it is written down twice. The beats say only what changes, the
    clock is declared at the ends of a phase and worked out in between, and
    the plan is the one in the app. These hold that to the sources.
    """

    def plan_defaults(self) -> dict:
        kotlin = (ROOT / "android" / "app" / "src" / "main" / "java" / "dev"
                  / "rakshit" / "focuslock" / "core" / "FocusPlan.kt").read_text()
        return {
            name: int(re.search(rf"val {name}: Int = (\d+)", kotlin).group(1))
            for name in ("focusMinutes", "shortBreakMinutes", "longBreakMinutes",
                         "focusBlocksPerSet", "sets")
        }

    def test_the_plan_it_runs_is_the_plan_the_app_starts_with(self):
        # "1 of 7" is not a number anybody typed: four blocks and the breaks
        # between them is seven phases, and it comes out of these.
        self.assertEqual(self.plan_defaults(), REEL["plan"])

    def test_the_words_for_a_phase_are_each_device_s_own(self):
        # They genuinely differ. The window says Idle, the phone says Ready,
        # and showing one device's word on the other would be a small lie
        # that nobody would ever notice by looking.
        display = (ROOT / "desktop" / "focus" / "core" / "display.py").read_text()
        laptop = REEL["labels"]["laptop"]
        for kind, said in re.findall(r"PhaseKind\.(\w+): \"([^\"]+)\"", display):
            if kind == "FOCUS":
                self.assertEqual(laptop["focus"], said)
            if kind == "SHORT_BREAK":
                self.assertEqual(laptop["break"], said)
        for word in (laptop["ready"], laptop["done"]):
            self.assertIn(f'"{word}"', display,
                          f"the window never says {word}")

        strings = (ROOT / "android" / "app" / "src" / "main" / "res"
                   / "values" / "strings.xml").read_text()
        phone = REEL["labels"]["phone"]
        for name, key in (("phase_focus", "focus"), ("phase_short_break", "break"),
                          ("phase_ready", "ready"), ("phase_ready", "done")):
            said = re.search(rf'<string name="{name}">([^<]+)</string>', strings).group(1)
            self.assertEqual(phone[key], said,
                             f"the phone does not say what the app calls {name}")

    def test_it_runs_forwards_and_fits_inside_its_own_loop(self):
        times = [beat["at"] for beat in REEL["beats"]]
        self.assertEqual(times, sorted(set(times)), "two beats share a moment")
        self.assertLess(times[-1], REEL["loop"], "a beat falls after the loop ends")

    def test_the_end_of_the_loop_is_the_start_of_it(self):
        # A reel that stops somewhere else and cuts back is a reel with a
        # flicker in it once a minute. The last beat has to leave every
        # piece of state where the first one puts it.
        first, last = resolved()[0], resolved()[-1]
        for key in sorted(set(first) | set(last)):
            if key in ("at", "ticked", "declared", "skip"):
                continue
            with self.subTest(key=key):
                self.assertEqual(first[key], last[key],
                                 f"the loop comes back round with a different {key}")

    def test_a_phase_never_changes_without_saying_what_is_left_of_it(self):
        # The clock runs from the last figure declared, so a phase change
        # with no figure of its own would carry the old one's countdown
        # into a phase it does not belong to.
        for beat in REEL["beats"]:
            if "phase" in beat or "n" in beat:
                with self.subTest(at=beat["at"]):
                    self.assertIn("left", beat,
                                  "a phase starts without a clock to run")

    def test_the_clock_runs_at_the_speed_of_a_clock(self):
        """
        The reel is not a recording played fast, and the page cannot afford
        to let it look like one: the whole claim is that the timer only
        moves while you work. So the digits count down in real time and the
        reel skips when it needs to be somewhere else. Every skip is
        announced on screen, which means every jump in this storyboard has
        to be declared, and nothing may be declared that does not jump.
        """
        for state in resolved():
            if state["declared"] is None or state["ticked"] is None:
                continue
            # A session that has not started has no clock to skip: the loop
            # coming back round to Ready is the plan at its start again.
            if state["phase"] == "ready":
                continue
            jumped = abs(state["declared"] - state["ticked"]) > 1
            with self.subTest(at=state["at"]):
                self.assertEqual(
                    jumped, state["skip"],
                    "a declared skip that does not jump" if state["skip"]
                    else "the clock jumps here and nothing says so",
                )

    def test_every_skip_goes_forwards_through_the_plan(self):
        # A skip that went backwards would be a reel running in two
        # directions, and the figure it announces would come out negative.
        timeline = resolved()
        for before, after in zip(timeline, timeline[1:]):
            if not after["skip"]:
                continue
            with self.subTest(at=after["at"]):
                was = session_left(before["n"], before["ticked"] or before["declared"])
                now = session_left(after["n"], after["declared"])
                self.assertGreater(was, now, "a skip goes back in time")

    def test_no_phase_counts_past_its_own_length(self):
        for state in resolved():
            if state["declared"] is None or state["phase"] not in ("focus", "break"):
                continue
            with self.subTest(at=state["at"]):
                self.assertLessEqual(
                    state["declared"], span_of(state["n"]),
                    "the clock starts above the length of the phase",
                )

    def test_what_a_skip_skipped_is_worked_out_rather_than_typed(self):
        # The one figure a reader can check against the clock either side
        # of it. If it were written in the storyboard it could disagree
        # with them, so it is not written anywhere.
        for beat in REEL["beats"]:
            with self.subTest(at=beat["at"]):
                self.assertNotIn("later", json.dumps(beat),
                                 "a skip says how far it went in words somebody typed")
        script = PAGE.split("</script>")[-2]
        self.assertIn("sessionLeft(was.n, was.left) - sessionLeft(now.n, now.left)", script)

    def test_every_screen_it_calls_for_is_a_screen_that_exists(self):
        drawn = set(re.findall(r'<div class="pview[^"]*" data-view="(\w+)"', PAGE))
        self.assertEqual(len(drawn), 6, "the phone has lost a screen")
        for state in resolved():
            with self.subTest(at=state["at"]):
                self.assertIn(state["view"], drawn)

    def test_the_desk_holds_what_the_blocker_does_to_a_desk(self):
        # Three held and two not. A desk with only a timer on it shows the
        # least interesting half of what this does.
        desk = PAGE[PAGE.index('class="desk"'):PAGE.index('class="float"')]
        self.assertEqual(desk.count('class="win dead'), 3, "the held windows have changed in number")
        self.assertEqual(desk.count('class="win live'), 2, "the open windows have changed in number")
        self.assertEqual(desk.count('class="cross"'), 3, "a held window has lost its cross")

    def test_the_windows_it_holds_are_the_ones_the_window_says_it_holds(self):
        # The desk and the timer's own last line are two statements of the
        # same fact, so they are not allowed to name different apps.
        desk = PAGE[PAGE.index('class="desk"'):PAGE.index('class="float"')]
        held = re.findall(r'<div class="win dead[^>]*>\s*<div class="wtitle"><i></i>([^<]+)</div>',
                          desk)
        self.assertEqual(len(held), 3, "the held windows have stopped naming apps")
        says = [name.strip() for name in REEL["holding"].split(",")]
        for name in held:
            with self.subTest(app=name):
                self.assertIn(name, says,
                              "a window is drawn as held that the timer does not hold")

    def test_the_desk_and_the_window_agree_about_what_is_held(self):
        """
        The bug this is here for: three windows sat crossed through in red
        all the way through the break, while the timer underneath them
        said, correctly, that it was holding nothing. Two statements of one
        fact, drawn from two places.

        They come from one value now. Everything that depends on whether
        the blocker is holding anything reads it, and the stylesheet has a
        picture for both answers.
        """
        script = PAGE.split("</script>")[-2]
        self.assertIn("var holding = state.phase === 'focus';", script,
                      "whether anything is held is no longer one value")
        for reader in ("desk.dataset.held = holding ? 'yes' : 'no';",
                       "(holding ? 'Holding ' + reel.holding : 'Holding nothing')"):
            with self.subTest(reader=reader):
                self.assertIn(reader, script, "something decides this for itself again")
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        self.assertIn('.desk[data-held="no"] .win.dead', style,
                      "nothing draws a window that has been let go")
        self.assertIn('.desk[data-held="no"] .cross', style,
                      "a window that has been let go keeps its cross")

    def test_nothing_on_the_card_outlives_the_session_it_belongs_to(self):
        """
        The same sweep, applied to the rest of the window. A figure that
        only exists inside a session is not drawn outside one: no clock, no
        phase, no block count, no effort badge, no desk row. What stays is
        the day, because a day outlives a session.
        """
        script = PAGE.split("</script>")[-2]
        self.assertIn(
            "running ? 'Block ' + Math.ceil(state.n / 2) + ' of ' + blocks : ''", script,
            "the window counts blocks of a session that is not running",
        )
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        for gone in (".worked", ".atdesk"):
            with self.subTest(part=gone):
                self.assertIn(f'.rig[data-running="no"] {gone}', style,
                              "a figure from inside a session is drawn outside one")
        card = PAGE[PAGE.index('class="tcard"'):PAGE.index('class="reeltext"')]
        self.assertIn('class="trow atdesk"', card, "the desk row is not marked as the session's")
        self.assertIn(">Today<", card, "the day's own row has gone with it")

    def test_two_tabs_of_one_window_cannot_argue_over_it(self):
        """
        The bug this is here for, which was visible and ran for a day:
        which window the reel had in front was decided once per thing that
        could put it there, and the first window has two tabs. They took
        turns, the later one's answer landed last, and opening the first
        tab left its own window dark while the second tab lit it.

        It is one value now. Both tabs name the same window, so there is
        nothing left for them to disagree about, and that is what these
        check rather than the symptom.
        """
        desk = PAGE[PAGE.index('class="desk"'):PAGE.index('class="float"')]
        named = re.findall(r'data-win="([^"]+)"', desk)
        inside = re.findall(r'data-in="([^"]+)"', desk)
        self.assertEqual(sorted(named), sorted(set(named)), "two windows share a name")
        for name in inside:
            with self.subTest(window=name):
                self.assertIn(name, named, "something opens a window that is not there")
        self.assertGreater(
            len(inside), len(named),
            "the laptop no longer has a window with more than one tab in it",
        )
        script = PAGE.split("</script>")[-2]
        self.assertIn("var live = spots[state.open].dataset.in;", script,
                      "the window in front is no longer one value")
        self.assertIn("win.dataset.win === live", script,
                      "a window is no longer asked whether it is the one in front")

    def test_everything_it_opens_is_something_on_the_screen(self):
        # Two tabs of one window and the other window itself: the reel can
        # only bring forward a thing that is drawn and carries a title, and
        # that title is what the phone opens.
        openable = re.findall(r'data-title="([^"]+)" data-url="([^"]+)"', PAGE)
        self.assertEqual(len(openable), 3, "the laptop no longer has three things to open")
        for state in resolved():
            with self.subTest(at=state["at"]):
                self.assertIn(state["open"], range(len(openable)))
                if state["cursor"]:
                    across, down = state["cursor"]
                    self.assertTrue(0 <= across <= 100 and 0 <= down <= 100,
                                    "the pointer leaves the screen")

    def test_it_never_looks_at_a_device_that_is_not_there(self):
        # The reel steps one device back while the other is doing the
        # talking. "both" is the ordinary case and has no rule of its own,
        # so the two that do are the ones to hold to the stylesheet.
        drawn = {"both"}
        for name in ("laptop", "phone"):
            if f'.rig[data-eye="{name}"]' in PAGE:
                drawn.add(name)
        self.assertEqual(drawn, {"both", "laptop", "phone"},
                         "the stylesheet has lost a way of looking")
        for state in resolved():
            with self.subTest(at=state["at"]):
                self.assertIn(state["eye"], drawn,
                              "the reel looks at something nothing draws")

    def test_there_is_one_frame_for_a_reader_who_wants_no_motion(self):
        still = [beat for beat in REEL["beats"] if beat.get("still")]
        self.assertEqual(len(still), 1, "reduced motion has no single frame to land on")
        self.assertIn("still", PAGE.split("</script>")[-2],
                      "nothing in the script looks for that frame")


class BothDevicesShowOneSession(unittest.TestCase):
    """
    The hero's claim is one session on two devices. The laptop's window and
    the phone are both markup now, which means the page could show two
    different moments side by side without anything breaking. It cannot,
    because neither clock is written in the markup: one line fills every
    one of them from the same figure.
    """

    def hero(self) -> str:
        """
        The animation, bounded by its own markup.

        It used to be sliced from the rig to the headline, which quietly
        became an empty string the day the headline moved above it: every
        assertion about the two devices then passed over nothing. Bounded
        by the thing that follows it instead, and asserted to be real.
        """
        found = PAGE[PAGE.index('id="rig"'):PAGE.index('class="herocta"')]
        self.assertGreater(len(found), 2000, "the animation is no longer where this looks")
        return found

    def script(self) -> str:
        return PAGE.split("</script>")[-2]

    def test_no_clock_on_the_page_is_written_by_hand(self):
        faces = self.hero().count("data-clock")
        self.assertGreaterEqual(faces, 3, "the devices have stopped sharing a clock")
        self.assertIn(
            "el.textContent = running ? face", self.script(),
            "the clocks are no longer filled from one figure",
        )

    def test_the_two_devices_disagree_only_where_the_apps_do(self):
        # With nothing running the window shows no digits and says so, and
        # the phone shows the length of a block. Both are their own code's
        # behaviour, and the page would be wrong to tidy them into one.
        display = (ROOT / "desktop" / "focus" / "core" / "display.py").read_text()
        for word in REEL["details"].values():
            with self.subTest(word=word):
                self.assertIn(f'"{word}"', display,
                              "the window never says this with nothing running")
        timer = (ROOT / "android" / "app" / "src" / "main" / "java" / "dev" / "rakshit"
                 / "focuslock" / "ui" / "TimerScreen.kt").read_text()
        self.assertIn("settings.focusMinutes * 60_000L", timer,
                      "the phone no longer shows a block's length with nothing running")
        self.assertIn("clock(plan.focusMinutes * 60)", self.script(),
                      "the page does not do what the phone does")

    def test_the_button_on_the_phone_says_what_the_app_s_button_says(self):
        strings = (ROOT / "android" / "app" / "src" / "main" / "res"
                   / "values" / "strings.xml").read_text()
        for name, key in (("action_start_session", "idle"), ("action_end_session", "running")):
            with self.subTest(string=name):
                said = re.search(
                    rf'<string name="{name}">([^<]+)</string>', strings,
                ).group(1)
                self.assertEqual(REEL["actions"][key], said)

    def test_the_window_s_own_lines_are_the_shapes_the_app_writes(self):
        display = (ROOT / "desktop" / "focus" / "core" / "display.py").read_text()
        for phrase in ("of work left", "earliest"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, display, "display.py no longer writes this")
                self.assertIn(phrase, self.hero(), "the window on the page has dropped it")
        overlay = (ROOT / "desktop" / "focus" / "overlay.py").read_text()
        self.assertIn('f"Holding {state.holding}"', overlay)
        self.assertIn("'Holding ' + reel.holding", self.script())

    def test_the_phone_s_words_are_the_app_s_own_words(self):
        strings = (ROOT / "android" / "app" / "src" / "main" / "res"
                   / "values" / "strings.xml").read_text()
        hero = self.hero()
        for name in ("action_start_session", "tab_timer", "tab_apps", "tab_pc",
                     "tab_setup", "block_heading", "notification_complete_title",
                     "notification_complete_text"):
            with self.subTest(string=name):
                said = re.search(
                    rf'<string name="{name}">([^<]+)</string>', strings,
                ).group(1)
                self.assertIn(
                    said, hero, f"the phone does not say what the app calls {name}",
                )

    def test_the_block_screen_says_what_the_block_screen_says(self):
        # The one screen on the page that is an argument rather than a
        # picture: an app opening and being turned away. Its two lines are
        # the activity's own, filled with the app the hand reaches for.
        strings = (ROOT / "android" / "app" / "src" / "main" / "res"
                   / "values" / "strings.xml").read_text()
        waits = re.search(
            r'<string name="block_app_waits">([^<]+)</string>', strings,
        ).group(1)
        hero = self.hero()
        self.assertIn('data-view="blocked"', hero, "the phone has no block screen")
        blocked = hero[hero.index('data-view="blocked"'):hero.index('data-view="social"')]
        named = re.search(r'<div class="says">(.*?)</div>', blocked).group(1)
        self.assertEqual(waits.replace("%1$s", "Social"), named)
        self.assertIn("Social", self.hero(), "nothing on the home screen is blocked")


class TheBorrowedArtIsCredited(unittest.TestCase):
    """
    The hands on the phone are the only thing on this page drawn by
    somebody else. CC-BY asks for a mention, and a mention in a comment
    nobody reads is not really one, so it is in the footer with the rest
    of the small print.
    """

    def test_the_hands_are_on_the_page_and_so_is_who_drew_them(self):
        hero = PAGE[PAGE.index('id="rig"'):PAGE.index('<footer')]
        self.assertIn('class="hand"', hero, "the phone has no hand")
        for part in ('class="point"', 'class="open"'):
            with self.subTest(part=part):
                self.assertIn(part, hero, "the hand has lost one of its two shapes")
        footer = PAGE[PAGE.index('<footer'):]
        for credit in ("twemoji", "cc-by", "github.com/jdecked/twemoji"):
            with self.subTest(credit=credit):
                self.assertIn(credit, footer.lower(),
                              "the borrowed drawing is not credited where it can be read")


class TheAccountPanelSaysWhatTheDatabaseKnows(unittest.TestCase):
    """
    The page and the database both have an opinion about what a
    subscription can be. The database's is the one that decides whether
    the relay carries you; the page's is only words. If they drift, the
    failure is silent and specific: an account in a state the page has no
    line for shows a blank where its state should be.

    So the words are data in the page rather than branches in a script,
    and these hold them to the statuses the database actually recognises.
    """

    def config(self) -> dict:
        found = re.search(
            r'<script type="application/json" id="account-config">(.*?)</script>',
            PAGE, re.DOTALL,
        )
        self.assertIsNotNone(found, "the page has no account config")
        return json.loads(found.group(1))

    def statuses(self) -> set:
        """Every status the database can hold, from the shared table."""
        table = json.loads(
            (ROOT / "cloud" / "functions" / "billing" / "states.json").read_text()
        )
        return set(table["ours"])

    def entitling(self) -> set:
        """The statuses that keep the relay carrying calls."""
        sql = (ROOT / "cloud" / "migrations" / "0003_billing.sql").read_text()
        rule = sql[sql.index("function is_entitled"):sql.index("grant execute on function public.is_entitled")]
        return {word for word in re.findall(r"'([a-z_]+)'", rule)}

    def test_every_status_the_database_can_hold_has_words_on_the_page(self):
        # Not only the ones that pay: a cancelled or expired account has
        # to be shown something too, and a status nobody wrote a line for
        # renders as a blank.
        for status in self.statuses():
            with self.subTest(status=status):
                self.assertIn(status, self.config()["says"],
                              "an account in this state would show a blank")

    def test_the_page_draws_every_status_it_has_words_for(self):
        # The other direction. A headline in the table that no branch
        # ever reaches is a status the page silently cannot show.
        page = PAGE[PAGE.index("function describe("):PAGE.index("async function signedIn")]
        for status in self.config()["says"]:
            with self.subTest(status=status):
                self.assertIn(f"headline('{status}')", page,
                              "nothing on the page ever shows this status")

    def test_the_page_does_not_work_out_entitlement_for_itself(self):
        """
        Whether somebody is paid up is the database's answer, not this
        page's opinion of a status and a date.

        It used to be both: SQL had the rule and the page had a copy in
        JavaScript. Two copies of a rule about money is one copy too
        many, and the day they disagree somebody is locked out of
        something they paid for with nothing in any log to say why.
        """
        script = PAGE[PAGE.index('id="account-config"'):]
        self.assertIn("rpc/my_billing", script,
                      "the page no longer asks the database")
        self.assertIn("row.entitled", script,
                      "the page is not using the answer it was given")
        for guess in ("'trialing', 'active'", "indexOf(status)", "status === 'active' &&"):
            with self.subTest(guess=guess):
                self.assertNotIn(guess, script,
                                 "the page is deciding entitlement again")

    def test_not_subscribed_is_a_state_with_words_rather_than_an_error(self):
        # An account that has never paid has no row at all, which is not a
        # failure and must not read as one.
        self.assertIn("none", self.config()["says"])
        self.assertIn("unknown", self.config(),
                      "a state nobody planned for has nothing to say")

    def test_the_key_in_the_page_is_the_one_meant_to_be_public(self):
        self.assertTrue(
            self.config()["key"].startswith("sb_publishable_"),
            "the page carries a key that is not the publishable one",
        )

    def test_no_secret_is_anywhere_on_this_page(self):
        """
        The page is served to the world, so anything in it is published.

        A service role key would bypass every row level security policy on
        the project, and the way it gets into a file like this is somebody
        pasting the wrong one of two keys that look alike.
        """
        for pattern, what in (
            (r"service_role", "a service role key"),
            (r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}", "a JWT"),
            (r"sb_secret_", "a secret key"),
            (r"client_secret", "an OAuth client secret"),
        ):
            with self.subTest(what=what):
                self.assertIsNone(re.search(pattern, PAGE), f"the page contains {what}")

    def test_signed_in_or_out_is_said_in_exactly_one_place(self):
        """
        Two places on the page answer to it: the control in the bar and
        the state in the section. One flag, on the root, so they cannot
        come to different conclusions about the same person.
        """
        self.assertIn('html[data-account="in"] .signin', PAGE)
        self.assertIn('html[data-account="out"] .avatar', PAGE)
        # Set once, in one line, each way.
        self.assertEqual(2, PAGE.count("documentElement.dataset.account"))

    def test_the_bar_does_not_flash_both_controls_before_the_script_runs(self):
        # Without a starting value the rules match nothing, so a reload
        # shows Sign in and Sign out side by side until the script lands.
        self.assertIn('<html lang="en" data-account="out">', PAGE)

    def test_signing_in_is_in_the_bar_where_people_look_for_it(self):
        bar = PAGE[PAGE.index("<header>"):PAGE.index("</header>")]
        for piece in ('id="signin"', 'id="signout"', 'id="acct-email"', 'id="avatar"'):
            with self.subTest(piece=piece):
                self.assertIn(piece, bar, "the account control left the bar")

    def test_the_bar_shows_a_letter_and_keeps_the_address_for_the_hover(self):
        # A bar has room for one letter. Putting the whole address there
        # was the complaint; putting it nowhere would be worse.
        self.assertIn("badge.textContent = (email || '?').charAt(0)", PAGE)
        self.assertIn("badge.title = email", PAGE)
        # And the menu, which is where somebody checking their account
        # would look, carries all of it.
        self.assertIn('class="mmail" id="acct-email"', PAGE)

    def test_every_status_the_database_can_hold_is_drawn_by_the_stylesheet(self):
        """
        A status with no rule leaves whichever buttons the previous
        state had on screen, which is how somebody who has cancelled
        ends up being offered Subscribe and Manage at once.
        """
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        # The four the database never holds but the screen passes
        # through: before the answer arrives, while a payment is being
        # confirmed, and an active subscription that is set to stop,
        # which the processor reports as active with a flag.
        for state in self.statuses() | {"signed-out", "loading", "confirming", "ending"}:
            with self.subTest(state=state):
                self.assertIn(f'data-state="{state}"', style,
                              "no rule decides what this state shows")

    def test_only_the_states_that_could_buy_are_offered_the_price(self):
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        rule = re.search(r"([^}]*)#price[^{]*\{ display: block; \}", style)
        self.assertIsNotNone(rule, "nothing decides when the price is shown")
        offered = set(re.findall(r'data-state="([a-z_-]+)"', rule.group(0)))
        self.assertEqual(
            {"none", "expired"}, offered,
            "the price is shown to somebody who cannot act on it, or hidden from somebody who can",
        )

    def test_a_saving_is_worked_out_rather_than_written_down(self):
        # "save 16%" typed beside a price stops being true the first
        # time either figure changes, and nothing errors when it does.
        script = PAGE[PAGE.index('id="account-config"'):]
        self.assertIn("function saving(", script)
        self.assertIn("minor_units * 12", script,
                      "the saving is not derived from the two prices")
        self.assertNotIn("save 16%", PAGE, "a discount is written into the page")

    def test_the_page_never_sends_an_account_id_to_checkout(self):
        """
        A caller who could name the owner could buy a subscription for
        somebody else, or attach their own payment to another account.
        The function works the owner out from the token instead.
        """
        script = PAGE[PAGE.index('id="account-config"'):]
        # Bounded by the listener that follows the function, not by the
        # first mention of the button: the function names it too, and
        # slicing there cut the body off before the part being checked.
        body = script[script.index("async function startCheckout"):]
        body = body[:body.index(".addEventListener('click', startCheckout)")]
        self.assertIn("plan: chosen", body)
        for leak in ("owner", "whoami", "user_id", "account_id"):
            with self.subTest(field=leak):
                self.assertNotIn(leak, body, "the page is naming the account itself")

    def test_a_payment_being_confirmed_is_a_state_of_its_own(self):
        # The redirect back from checkout and the webhook are two
        # separate journeys and the redirect usually wins. Without a
        # state for the gap, somebody who has just paid is told they
        # have no subscription.
        script = PAGE[PAGE.index('id="account-config"'):]
        self.assertIn("async function awaitPayment(", script)
        self.assertIn("'confirming'", script)
        self.assertIn("paid", script, "nothing notices the return from checkout")

    def test_the_page_does_not_shadow_the_browsers_own_confirm(self):
        """
        The polling function used to be called confirm(), which shadows
        window.confirm. The cancel dialog called it and got the poller
        instead of a question, which is a confirmation that silently
        never asks.
        """
        script = PAGE[PAGE.index('id="account-config"'):]
        self.assertNotIn("function confirm(", script,
                         "something here shadows window.confirm")
        self.assertIn("window.confirm(", script,
                      "the cancel dialog does not use the browser's own confirm")

    def test_cancelling_asks_first_and_says_what_is_kept(self):
        script = PAGE[PAGE.index('id="account-config"'):]
        body = script[script.index("async function stopSubscription"):]
        body = body[:body.index(".addEventListener('click', stopSubscription)")]
        self.assertIn("window.confirm(", body, "it cancels without asking")
        self.assertIn("already paid for", body,
                      "the question does not say what is kept")
        self.assertIn("cannot be restarted", body,
                      "the question does not say it is one way")
        # And the subscription is never named from the page.
        for leak in ("subscription_id", "provider_subscription", "sub_"):
            with self.subTest(field=leak):
                self.assertNotIn(leak, body, "the page is naming the subscription itself")

    def test_the_subscribe_button_admits_there_is_nothing_behind_it(self):
        # The worst outcome here is a button that looks like it takes money
        # and quietly does nothing.
        self.assertIn('id="subscribe"', PAGE)
        # And it is not offered where pressing it could not mean
        # anything: signed out, still loading, or already subscribed.
        self.assertIn('.account #manage, .account #subscribe { display: none; }', PAGE)
        self.assertIn('.account[data-state="none"] #subscribe', PAGE)
        # The refusal now comes from the server, which is the only
        # thing that knows whether a processor is configured. The page
        # shows whatever sentence it is given rather than guessing.
        self.assertIn("said.error", PAGE, "the page invents its own refusal")
        self.assertIn("Nothing has been charged", PAGE,
                      "a failed checkout does not say whether money moved")

    def test_the_address_it_comes_back_to_carries_no_fragment(self):
        """
        Supabase appends its tokens as a fragment. A redirect_to that
        already has one produces two in a single URL, and the first key
        parsed out is "account#access_token", so the token is never
        found and the page stays signed out with the token sitting in
        the address bar.

        This shipped broken: the comment on the line said "without the
        fragment" while the line added one. It was never caught because
        the phone's flow and the desktop's were the ones tested by hand,
        and neither of those uses a fragment at all.
        """
        script = PAGE[PAGE.index('id="account-config"'):]
        made = re.search(r"var back = ([^;]+);", script)
        self.assertIsNotNone(made, "the page builds its return address some other way now")
        self.assertNotIn("#", made.group(1),
                         "the address it comes back to carries a fragment again")

    def test_the_token_is_read_from_the_last_fragment(self):
        # Belt and braces for the above: if anything ever appends to an
        # existing fragment, the tokens are in the last one.
        script = PAGE[PAGE.index('id="account-config"'):]
        self.assertIn("lastIndexOf('#')", script,
                      "a second fragment would be parsed as part of the first key")

    def test_signing_in_asks_for_nothing_but_an_address(self):
        # The claim the page makes under the button. Google's basic scopes
        # are email and profile, and asking for more would make it false.
        self.assertIn("provider=google", PAGE)
        self.assertNotIn("scopes=", PAGE, "the page asks Google for more than the default")
        self.assertIn("never leave your own two devices", PAGE)


class TheGuideShowsRatherThanClaims(unittest.TestCase):
    """
    The last step claims the two devices are one session. A figure that
    draws two clocks would be claiming it a second time, and would be
    free to draw them disagreeing. So the clock in it is one group,
    placed twice, which makes the claim unfalsifiable by construction.
    """

    def figure(self) -> str:
        return PAGE[PAGE.index('class="pairfig"'):PAGE.index("</svg>", PAGE.index('class="pairfig"'))]

    def test_the_two_devices_share_one_clock_object(self):
        figure = self.figure()
        self.assertEqual(1, figure.count('<g id="oneclock">'),
                         "the figure draws its clock more than once")
        self.assertEqual(2, figure.count('href="#oneclock"'),
                         "the figure no longer places that one clock on both devices")

    def test_the_last_step_shows_something(self):
        # It used to be three paragraphs claiming the devices agreed,
        # with nothing to look at.
        step = PAGE[PAGE.index('<div class="n">05</div>'):]
        step = step[:step.index("</section>")]
        self.assertIn('class="pairfig"', step, "the last step has nothing to look at")

    def test_every_guide_step_is_introduced_by_an_icon(self):
        guide = PAGE[PAGE.index('<section id="guide">'):]
        guide = guide[:guide.index("</section>")]
        heads = guide.count('<div class="chead">')
        steps = guide.count('<div class="step">')
        self.assertEqual(steps, heads, "a guide step lost its icon")
        self.assertGreaterEqual(steps, 5)


class TheLightThemeIsDesignedRatherThanInverted(unittest.TestCase):
    """
    A light theme that only overrides some of the colours is worse than
    none: the page half turns, and whatever was missed stays a dark value
    on a white panel, usually text you cannot read. So every colour the
    dark theme names has to be named again.
    """

    def block(self, opener: str) -> dict:
        start = PAGE.index(opener) + len(opener)
        body = PAGE[start:PAGE.index("}", start)]
        return dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", body))

    def dark(self) -> dict:
        return self.block("  :root {")

    def light(self) -> dict:
        return self.block('  html[data-theme="light"] {')

    def test_the_light_theme_names_every_colour_the_dark_one_does(self):
        # The fonts are not colours and are shared on purpose.
        colours = {name for name in self.dark() if name not in ("--mono", "--sans")}
        missing = colours - set(self.light())
        self.assertEqual(set(), missing, "these stay at their dark value on a light page")

    def test_the_light_theme_is_not_the_dark_one_inverted(self):
        light = self.light()
        # Paper, not a screen pretending to be paper.
        self.assertNotIn(light["--bg"].strip().lower(), ("#fff", "#ffffff"),
                         "the page background is pure white")
        self.assertNotIn(light["--ink"].strip().lower(), ("#000", "#000000"),
                         "the text is pure black")
        # Amber and green glow against black and wash out against paper,
        # so they are darker here or they are not readable.
        for name in ("--amber", "--green"):
            with self.subTest(colour=name):
                self.assertNotEqual(
                    self.dark()[name].strip(), light[name].strip(),
                    "this colour was carried over from the dark theme unchanged",
                )

    def test_the_theme_is_chosen_before_anything_is_painted(self):
        # Applied after first paint, a theme is a white flash on a dark
        # page. This one script has to be blocking and has to be first.
        self.assertLess(
            PAGE.index("focus.theme"), PAGE.index("<style>"),
            "the theme is decided after the stylesheet, which flashes",
        )

    def test_there_are_three_states_and_one_button(self):
        self.assertIn("var order = ['auto', 'light', 'dark'];", PAGE)
        self.assertEqual(1, PAGE.count('id="theme"'), "more than one theme control")
        for state in ("auto", "light", "dark"):
            with self.subTest(state=state):
                self.assertIn(f'html[data-pick="{state}"]', PAGE,
                              "this state has no icon of its own")

    def test_the_device_mockups_keep_their_own_screens(self):
        # A laptop in a photograph does not turn white because the page
        # around it did. The reel's own colours are deliberate.
        self.assertNotIn("--tone", self.light(), "the mockups were themed by accident")


class TheMockupsDoNotFollowTheTheme(unittest.TestCase):
    """
    The browser and the extension popup are pictures of somebody else's
    software, so they keep one set of colours in both themes.

    They keep it by redeclaring the theme's variables on .mock, which
    fixes every rule inside at once. The failure this guards is the one
    that shipped: half the rules inside used the theme variables and the
    background did not, so on a light page the blocked screen stayed dark
    while its heading and its clock turned dark with the page and
    disappeared. A rule written next week would do it again.
    """

    THEMED = {
        "--ink", "--dim", "--faint", "--panel", "--panel-2",
        "--hair", "--hair-2", "--bg", "--sunk", "--amber", "--green",
    }

    def inside_a_mockup(self) -> set:
        """Every class that appears anywhere inside a .mock element."""

        class Reader(HTMLParser):
            def __init__(self) -> None:
                super().__init__(convert_charrefs=True)
                self.depth = 0
                self.found: set = set()
                self.stack: list = []

            def handle_starttag(self, tag, attrs):
                classes = dict(attrs).get("class", "").split()
                self.stack.append((tag, "mock" in classes))
                if self.depth or "mock" in classes:
                    self.found |= set(classes)
                if "mock" in classes:
                    self.depth += 1
                elif self.depth:
                    self.depth += 1

            def handle_endtag(self, tag):
                if self.stack:
                    self.stack.pop()
                if self.depth:
                    self.depth -= 1

        reader = Reader()
        reader.feed(PAGE)
        return reader.found - {"mock"}

    def declared(self) -> set:
        start = PAGE.index("  .mock {")
        body = PAGE[start:PAGE.index("}", start)]
        return set(re.findall(r"(--[a-z0-9-]+):", body))

    def test_a_mockup_redeclares_every_theme_colour_it_reaches_for(self):
        inside = self.inside_a_mockup()
        self.assertIn("blocked", inside, "the browser mockup is not marked as one")
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        style = re.sub(r"/\*.*?\*/", "", style, flags=re.DOTALL)
        declared = self.declared()
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", style):
            names = set(re.findall(r"\.([a-zA-Z][\w-]*)", selector))
            if not names or not names <= inside:
                continue
            for used in set(re.findall(r"var\((--[a-z0-9-]+)\)", body)) & self.THEMED:
                with self.subTest(rule=selector.strip()[:48], var=used):
                    self.assertIn(
                        used, declared,
                        "this rule takes a colour from the page's theme, "
                        "so it changes when the page does",
                    )

    def test_only_a_mockup_paints_a_colour_the_theme_does_not_know(self):
        """
        The page's own surfaces are variables; the mockups' are literals.

        Mixing the two is the failure, and it is never visible in the rule
        that causes it. The code block had a hard coded near black
        background while the comment inside it took its colour from the
        theme, so on a light page the comments went dark on dark. Nothing
        in either rule looked wrong. The clock went the same way, and so
        did the reel's captions.

        So: a literal background belongs to a mockup, where the whole
        surface is fixed, or it does not belong on the page.
        """
        inside = self.inside_a_mockup()
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        style = re.sub(r"/\*.*?\*/", "", style, flags=re.DOTALL)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", style):
            name = selector.strip()
            if name.startswith("@") or name.startswith("html[data-theme") or name == ":root":
                continue
            if re.fullmatch(r"[\d.%, ]+", name):   # keyframe stops
                continue
            classes = re.findall(r"\.([a-zA-Z][\w-]*)", name)
            if classes and classes[0] in inside:
                continue
            for painted in re.findall(r"background(?:-color)?:\s*([^;]+)", body):
                value = painted.strip()
                if "var(" in value or "gradient" in value:
                    continue
                if value in ("none", "transparent", "inherit"):
                    continue
                with self.subTest(rule=name[:44]):
                    self.fail(
                        f"paints {value[:30]} outside a mockup, so whatever "
                        "text lands on it follows the theme and this does not",
                    )

    def test_the_text_in_a_mockup_states_its_own_colour(self):
        # A heading with no colour of its own inherits the body's, which
        # is the page's ink and not any variable the rule mentions. That
        # is how the clock went invisible: nothing in its rule was wrong.
        for rule in (".blocked h4", ".blocked .clock"):
            with self.subTest(rule=rule):
                start = PAGE.index("  " + rule + " {")
                self.assertIn("color:", PAGE[start:PAGE.index("}", start)],
                              "this inherits its colour from the page")


class NothingInTheStylesheetIsDefinedByWhatItIsNot(unittest.TestCase):
    """
    The bar's section links were written .bar nav a:not(.gh), meaning
    "every link here except GitHub". Adding a Download button to the bar
    made it a section link by default: it took their padding, grew their
    underline, and the scrollspy marked it current, because its href is
    #install like theirs.

    A rule that excludes the kinds it knows about is a rule that is wrong
    the next time somebody adds a kind. They are named for what they are
    instead, which is why there are no class exclusions left.
    """

    def test_no_rule_excludes_a_class_instead_of_naming_one(self):
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        style = re.sub(r"/\*.*?\*/", "", style, flags=re.DOTALL)
        found = re.findall(r"[^{}]*:not\(\.[^)]+\)[^{}]*(?=\{)", style)
        self.assertEqual(
            [], [part.strip()[:60] for part in found],
            "these say which classes they are not, so a new one joins them by accident",
        )


class EveryFigureSaysWhatColourItsWordsAre(unittest.TestCase):
    """
    SVG's default fill is black, and nothing warns you about it.

    The ladder set a font for its labels and no fill, so "phone" and
    "your pc" rendered black on a near black panel: present in the
    markup, present in the accessibility tree, invisible on the screen.
    The demos next to it happened to set one, which is why only that
    figure went.

    So every figure that holds words states what colour words are.
    """

    def figures(self) -> dict:
        """Wrapper class -> whether its svg holds any <text>."""
        found = {}
        for wrapper, inner in re.findall(
            r'<div class="([a-z-]+)"[^>]*>\s*(<svg.*?</svg>)', PAGE, re.DOTALL,
        ):
            if "<text" in inner or "<tspan" in inner:
                found[wrapper] = True
        return found

    def test_there_are_figures_to_check(self):
        self.assertGreaterEqual(len(self.figures()), 3, "the figures moved or were renamed")

    def test_every_figure_sets_a_fill_for_its_text(self):
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        for wrapper in sorted(self.figures()):
            found = re.search(rf"\.{re.escape(wrapper)}\s+text\s*\{{([^}}]*)\}}", style)
            with self.subTest(figure=wrapper):
                self.assertIsNotNone(
                    found, f".{wrapper} holds words and sets no colour for them",
                )
                self.assertIn(
                    "fill:", found.group(1),
                    "without a fill these take SVG's default, which is black",
                )


class AButtonModifierCannotLoseToTheButton(unittest.TestCase):
    """
    .bargrab was written bare, tied with .btn on specificity, and lost on
    source order: a 34px bar button kept the hero's 50px height and was
    clipped at both edges of a 60px bar. The same trap took .relaygrid
    earlier in the same afternoon.

    So a modifier on .btn is written .btn.x or scoped to its parent,
    never bare, and then where it sits in the file stops mattering.
    """

    def modifiers(self) -> set:
        found = set()
        for value in re.findall(r'class="([^"]*\bbtn\b[^"]*)"', PAGE):
            found |= set(value.split()) - {"btn"}
        return found

    def test_every_button_modifier_outranks_the_button(self):
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        for name in sorted(self.modifiers()):
            bare = re.findall(rf"(?m)^\s*\.{re.escape(name)}(?![\w-])[^{{]*\{{", style)
            with self.subTest(modifier=name):
                self.assertEqual(
                    [], bare,
                    f".{name} is written bare, so whether it beats .btn "
                    "depends on which rule happens to come last",
                )


class EveryDownloadPointsAtSomethingReal(unittest.TestCase):
    """
    A download link with last release's version in it is a 404, and it is
    the one link on the page nobody tries until they want the thing.
    """

    def links(self) -> list:
        return re.findall(r'href="(https://github\.com/[^"]*/releases/download/[^"]+)"', PAGE)

    def test_the_page_offers_both_builds_where_they_are_needed(self):
        names = {link.rsplit("/", 1)[1] for link in self.links()}
        self.assertTrue(any(name.endswith(".apk") for name in names), "no apk anywhere")
        self.assertTrue(any(name.endswith(".tar.gz") for name in names), "no linux build anywhere")

    def test_every_download_is_the_version_the_page_claims(self):
        said = re.search(r'<b>v([0-9.]+)</b>', PAGE).group(1)
        for link in self.links():
            with self.subTest(link=link):
                self.assertIn(
                    f"/download/v{said}/", link,
                    f"this link is not the v{said} the page says it is offering",
                )

    def test_the_extension_says_where_it_comes_from(self):
        # It has no release asset of its own: it rides inside the linux
        # archive, and a page that says "load extension/" without saying
        # where that folder comes from is the reason this test exists.
        install = PAGE[PAGE.index('<section id="install">'):]
        install = install[:install.index("</section>")]
        self.assertIn("already in what you unpacked", install)
        self.assertIn("focus-0.1.0/extension", install)


class TheIconsAreDrawnOnceAndReferenced(unittest.TestCase):
    """
    There are a dozen icons and they are drawn thirty odd times between
    them. Pasted at each call site, that is a dozen chances for two copies
    of the same icon to stop matching, so they are symbols in one sprite
    and every use is a reference.

    What breaks silently is a reference to a symbol that is not there:
    nothing errors, nothing logs, the icon is simply absent and the row it
    was in looks slightly wrong in a way nobody can place.
    """

    def symbols(self) -> set:
        return set(re.findall(r'<symbol id="(i-[a-z]+)"', PAGE))

    def uses(self) -> set:
        return set(re.findall(r'<use[^>]*href="#(i-[a-z]+)"', PAGE))

    def test_every_icon_the_page_asks_for_is_in_the_sprite(self):
        missing = self.uses() - self.symbols()
        self.assertEqual(set(), missing, "these icons are referenced and not drawn")

    def test_no_icon_is_drawn_and_never_used(self):
        # Not a crime, but it is weight in every page load and a sign that
        # something was meant to be there and is not.
        spare = self.symbols() - self.uses()
        self.assertEqual(set(), spare, "these icons are drawn and never used")

    def test_the_icons_are_drawn_once_each(self):
        for name in self.symbols():
            with self.subTest(icon=name):
                self.assertEqual(
                    1, len(re.findall(rf'<symbol id="{name}"', PAGE)),
                    "this icon is defined more than once",
                )

    def test_the_sprite_is_not_shown(self):
        # Unhidden, it is a column of icons above the header.
        self.assertIn(".sprite { display: none; }", PAGE)


class TheMarkupIsWellFormed(unittest.TestCase):
    """
    One misplaced closing tag is how a whole section ends up nested
    inside the laptop frame, which is a thing the page would still render
    and nothing else here would notice. This reads it the way a browser
    does and fails on the mismatch itself.
    """

    def test_every_tag_closes_the_tag_it_opened(self):
        void = {
            "area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "source", "track", "wbr",
            # svg's own, which are written self closing in this page
            "use", "path", "circle", "rect", "image", "stop", "ellipse",
            "line", "polyline", "polygon",
        }

        class Reader(HTMLParser):
            def __init__(self) -> None:
                super().__init__(convert_charrefs=True)
                self.open: list = []
                self.wrong: list = []

            def handle_starttag(self, tag, attrs):
                if tag not in void:
                    self.open.append((tag, self.getpos()[0]))

            def handle_endtag(self, tag):
                if tag in void:
                    return
                if not self.open:
                    self.wrong.append(f"line {self.getpos()[0]}: stray </{tag}>")
                    return
                was, line = self.open[-1]
                if was != tag:
                    self.wrong.append(
                        f"line {self.getpos()[0]}: </{tag}> closes <{was}> from line {line}",
                    )
                    for i in range(len(self.open) - 1, -1, -1):
                        if self.open[i][0] == tag:
                            del self.open[i:]
                            return
                    return
                self.open.pop()

        reader = Reader()
        reader.feed(PAGE)
        self.assertEqual([], reader.wrong[:5], "the markup does not close cleanly")
        self.assertEqual([], reader.open, "these tags are never closed")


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

    def test_no_two_rules_quietly_claim_the_same_class(self):
        """
        The other half of the same failure, and the one that is harder to
        see: a new block names a class the page already uses somewhere
        else, and whichever rule comes last wins. .card did exactly this,
        and the timer window came out with the padding of a section card.
        Rules inside a media query are a class being restated on purpose,
        so only the plain ones are counted.
        """
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
        style = re.sub(r"/\*.*?\*/", "", style, flags=re.DOTALL)
        # @media and @keyframes hold rules of their own; drop them whole.
        plain, depth, kept = [], 0, []
        for piece in re.split(r"(@[a-z-]+[^{}]*\{|\{|\})", style):
            if piece.startswith("@"):
                depth += 1
            elif piece == "{":
                if depth:
                    depth += 1
            elif piece == "}":
                depth = max(0, depth - 1)
            elif not depth:
                kept.append(piece)
        for piece in kept:
            plain.extend(part.strip() for part in piece.split(","))
        bare = [part[1:] for part in plain if re.fullmatch(r"\.[a-zA-Z][\w-]*", part)]
        for name in sorted(set(bare)):
            with self.subTest(css_class=name):
                self.assertEqual(
                    bare.count(name), 1,
                    f".{name} is styled by {bare.count(name)} rules of its own",
                )


if __name__ == "__main__":
    unittest.main()
