#!/usr/bin/env python3
"""
Draw the annotated figures on the website, from where the window really is.

tools/shoot_overlay.py renders the timer and writes a JSON of where every
part of it landed in the picture, down to the text of each label. This reads
that file and emits an SVG per figure: the screenshot, a leader line to each
part, and the words beside it.

The point is that no arrow is placed by eye. A callout names a part, and the
part's own rectangle decides where the line starts, so moving a row in the
window moves its arrow on the next run and a callout that names a part the
window no longer has fails here rather than pointing at empty space.

The SVG goes straight into docs/index.html, between markers, because the page
has no build step and an <img> cannot load a figure's screenshot or inherit
the page's type. Inline, both work.

    python3 tools/shoot_overlay.py docs/img/laptop-timer.png --scale 2
    python3 tools/shoot_overlay.py docs/img/laptop-plan.png --scale 2 --expanded
    python3 tools/draw_guide.py
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
import textwrap
from dataclasses import dataclass, field

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "index.html"

#: Room beside the picture for the words, in picture pixels.
GUTTER = 430

#: Where a leader turns the corner, as a gap from the picture's edge.
ELBOW = 22

#: And where the words start, a little further out than the corner.
TEXT_GAP = 46

TITLE_SIZE = 23
NOTE_SIZE = 19
LINE = 25

#: How many characters fit in the gutter, per size. Measured rather than
#: guessed: a title that runs past the gutter is not clipped by the viewBox,
#: it is drawn outside it and simply vanishes, which is a figure that looks
#: finished and is missing a word.
TITLE_WRAP = 28
WRAP = 32


@dataclass
class Callout:
    """One label, and the part of the window it points at."""

    part: str
    title: str
    note: str = ""
    side: str = "right"


@dataclass
class Figure:
    slug: str
    probe: str
    callouts: list[Callout]
    #: Part to crop to, with the padding to leave around it. None shows all.
    crop: tuple[str, int] | None = None
    label: str = ""
    sides: dict = field(default_factory=dict)


FIGURES = [
    Figure(
        slug="window",
        probe="docs/img/laptop-timer.json",
        label="The floating timer during a focus block, with its parts named",
        callouts=[
            Callout("effort", "Work counted", "Filled while your last input was under 15 seconds ago. Hollow and the clock stops.", side="left"),
            Callout("clock", "Work left in this block", "Not time left. It falls only while the dot is filled."),
            Callout("phase", "Which block, and the earliest it ends"),
            Callout("blocks", "The blocks and breaks ahead", side="left"),
            Callout("today", "The day, against the hours you set"),
            Callout("desk", "Worked against sat there", side="left"),
            Callout("tasks", "Each task and the hours it gets"),
            Callout("holding", "Frozen until the block ends", side="left"),
        ],
    ),
    Figure(
        slug="start",
        probe="docs/img/laptop-timer.json",
        crop=("controls", 128),
        label="The three buttons under the clock",
        callouts=[
            Callout("play", "Start the blocks", "Greyed until the day has a task on it.", side="left"),
            Callout("stop", "End it early", "Costs your password, on purpose."),
            Callout("history", "The day, as a chart"),
        ],
    ),
    Figure(
        slug="plan",
        probe="docs/img/laptop-plan.json",
        crop=("settings", 16),
        label="The panel behind Settings, where a session and a day are set",
        callouts=[
            Callout("text:Work for", "How long this sitting is", "Blocks and breaks are worked out from it.", side="left"),
            Callout("text:Blocks of", "How long one block runs", side="left"),
            Callout("text:4 x 25 min, 1 h 55 min with breaks", "What that comes to"),
            Callout("daily_minutes", "The whole day's hours", side="left"),
            Callout("picker", "The tasks, in priority order", "The one at the top is the one being counted."),
            Callout("text:3 h", "Hours for one task", "Or leave it to take a share of what is left."),
            Callout("add_task", "One more task", side="left"),
        ],
    ),
]


def read(figure: Figure) -> dict:
    path = ROOT / figure.probe
    if not path.is_file():
        raise SystemExit(
            f"{figure.probe} is missing. Run tools/shoot_overlay.py first; see this file's docstring."
        )
    return json.loads(path.read_text())


def box_of(probe: dict, part: str) -> list[int]:
    parts = probe["parts"]
    if part not in parts:
        known = "\n  ".join(sorted(parts))
        raise SystemExit(
            f"the window has no part called {part!r} in {probe['image']}.\n"
            f"what it does have:\n  {known}"
        )
    return parts[part]


def wrap(note: str, width: int = WRAP) -> list[str]:
    return textwrap.wrap(note, width) if note else []


def lay_out(figure: Figure, probe: dict) -> dict:
    """
    Every line and every word placed, before a character of SVG is written.

    Labels are packed downwards from the part they name: each one starts at
    its part's middle and is pushed down if the one above it got there
    first. Sorted by that middle rather than by the order they are written
    in, so the leaders never cross.
    """
    width, height = probe["width"], probe["height"]
    top, bottom = 0, height
    if figure.crop:
        part, pad = figure.crop
        x, y, _, tall = box_of(probe, part)
        top, bottom = max(0, y - pad), min(height, y + tall + pad)

    placed = {"left": [], "right": []}
    for side in ("left", "right"):
        wanted = [call for call in figure.callouts if call.side == side]
        wanted.sort(key=lambda call: box_of(probe, call.part)[1])
        cursor = top + 30
        for call in wanted:
            x, y, wide, tall = box_of(probe, call.part)
            anchor_y = y + tall / 2
            titles = wrap(call.title, TITLE_WRAP)
            lines = wrap(call.note)
            at = max(anchor_y, cursor)
            placed[side].append({
                "call": call,
                "anchor": (x if side == "left" else x + wide, anchor_y),
                "y": at,
                "titles": titles,
                "lines": lines,
            })
            cursor = at + len(titles) * LINE + len(lines) * LINE + 22
    return {
        "top": top,
        "height": bottom - top,
        "width": width,
        "image_height": height,
        "placed": placed,
    }


def svg_for(figure: Figure, probe: dict) -> str:
    out = lay_out(figure, probe)
    left = GUTTER
    total = GUTTER + out["width"] + GUTTER
    shot_right = left + out["width"]
    pieces = [
        f'<svg class="figure" viewBox="0 {out["top"]} {total} {out["height"]}" '
        f'xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="{figure.label}">',
        f'  <image href="img/{probe["image"]}" x="{left}" y="0" '
        f'width="{out["width"]}" height="{out["image_height"]}"/>',
    ]
    for side in ("left", "right"):
        for item in out["placed"][side]:
            ax, ay = item["anchor"]
            ax = ax + left
            if side == "right":
                elbow = shot_right + ELBOW
                text_x = shot_right + TEXT_GAP
                anchor = "start"
            else:
                elbow = left - ELBOW
                text_x = left - TEXT_GAP
                anchor = "end"
            ty = item["y"]
            pieces.append(
                f'  <path class="lead" d="M {ax:.0f} {ay:.0f} H {elbow:.0f} '
                f'V {ty:.0f} H {text_x + (0 if side == "right" else 0):.0f}"/>'
            )
            pieces.append(f'  <circle class="dot" cx="{ax:.0f}" cy="{ay:.0f}" r="5"/>')
            for number, line in enumerate(item["titles"]):
                pieces.append(
                    f'  <text class="ftitle" x="{text_x:.0f}" '
                    f'y="{ty + 8 + LINE * number:.0f}" '
                    f'text-anchor="{anchor}" font-size="{TITLE_SIZE}">'
                    f'{escape(line)}</text>'
                )
            below = ty + 8 + LINE * len(item["titles"])
            for number, line in enumerate(item["lines"]):
                pieces.append(
                    f'  <text class="fnote" x="{text_x:.0f}" '
                    f'y="{below + LINE * number:.0f}" '
                    f'text-anchor="{anchor}" font-size="{NOTE_SIZE}">'
                    f'{escape(line)}</text>'
                )
    pieces.append("</svg>")

    # And the same figure for a screen too narrow to carry the gutters.
    # Squeezing a 1500 wide drawing into 340 makes the words unreadable
    # rather than small, so below the breakpoint the picture stands alone
    # and the callouts become a list under it, in the order they are
    # pointed at. Percentages of the picture's own width, so the crop holds
    # at any size.
    top_pc = out["top"] / out["width"] * 100
    high_pc = out["height"] / out["width"] * 100
    pieces.append(
        f'<div class="figshot" style="padding-top:{high_pc:.2f}%">'
        f'<img src="img/{probe["image"]}" alt="{figure.label}" '
        f'style="top:-{top_pc:.2f}%"></div>'
    )
    legend = sorted(
        out["placed"]["left"] + out["placed"]["right"], key=lambda item: item["y"]
    )
    pieces.append('<ol class="legend">')
    for item in legend:
        call = item["call"]
        note = f' <span>{escape(call.note)}</span>' if call.note else ""
        pieces.append(f'  <li><b>{escape(call.title)}</b>{note}</li>')
    pieces.append("</ol>")
    return "\n".join(pieces)


def escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def main() -> int:
    page = PAGE.read_text()
    for figure in FIGURES:
        probe = read(figure)
        block = svg_for(figure, probe)
        start, end = f"<!-- guide:{figure.slug} -->", f"<!-- /guide:{figure.slug} -->"
        if start not in page or end not in page:
            raise SystemExit(f"docs/index.html has no {start} ... {end} to fill")
        pattern = re.compile(
            re.escape(start) + r".*?" + re.escape(end), re.DOTALL
        )
        page = pattern.sub(start + "\n" + block + "\n" + end, page)
        print(f"drew {figure.slug}: {len(figure.callouts)} callouts")
    PAGE.write_text(page)
    print(f"wrote {PAGE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
