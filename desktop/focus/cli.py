"""
focusctl: the command line side of the PC half.

Enough to hold and release apps and to prove the holder is inescapable,
before the daemon and the sync exist. Every subcommand that changes anything
needs root, and says so plainly rather than failing with a permission error
from somewhere inside a write.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import sys

from . import cgroups, selftest
from .core.allowlist import Allowlist
from .core.effort import describe_clock
from .core.format import format_clock, format_span
from .core.holding import DEFAULT_HOLDER, is_system_holder
from .core.plan import FocusSettings, Session, SessionStart
from .core.state import StoredState
from .core.target import plan_for_target, preset_label
from .core.unlock import Grant, clean_nonce
from .core.unlock import describe as describe_unlock
from .core.tasks import (
    DAILY_RANGE,
    CHOICE_NONE,
    CHOICE_NOTHING,
    Chosen,
    Day,
    choice_state,
    chosen_task,
    day_from_config,
    may_start,
    weights_for,
    why_not_start,
)
from .daemon import now_boot_ms, now_wall_ms
from .effortread import clock_now, effective_now, effort_now
from .addresses import lan_addresses
from .store import EffectiveStore, SessionStore, TokenStore, UnlockStore
from .tracking import ChoiceStore, day_start_wall_ms, save_day

# The apps actually installed on this machine, read off it rather than guessed:
# all four are snaps. Thunderbird is deliberately not here, because email
# during a focus phase is a judgement call rather than an obvious distraction.
DEFAULT_BLOCKED = ("discord", "telegram-desktop", "slack", "vlc")

CONFIG_PATH = pathlib.Path("/etc/focus/allowlist.json")


def invoking_home() -> pathlib.Path:
    """
    The home directory of whoever typed the command, not of whoever is
    running it.

    SUDO_USER rather than the expanded home, because `sudo focusctl start`
    runs with root's home and would otherwise look in /root and find nothing,
    which reads as an empty allowlist rather than as a mistake. The same
    applies to the tracked hours, which live under the user's home too.
    """
    user = os.environ.get("SUDO_USER")
    if user:
        import pwd

        try:
            return pathlib.Path(pwd.getpwnam(user).pw_dir)
        except KeyError:
            pass
    return pathlib.Path.home()


def user_allowlist_path() -> pathlib.Path:
    """The allowlist the user prepares, in their own home."""
    return invoking_home() / ".config" / "focus" / "allowlist.json"


def user_activity_path() -> pathlib.Path:
    """
    The tracked hours, in the user's own state directory.

    XDG_STATE_HOME is honoured only when the command is not being run through
    sudo, because under sudo it would be root's setting rather than the
    user's, and pointing at the wrong file would report zero hours worked,
    which looks like a tracker that is not running.
    """
    if os.environ.get("SUDO_USER"):
        return invoking_home() / ".local" / "state" / "focus" / "activity.json"
    from .tracking import activity_path

    return activity_path()


def user_choice_path() -> pathlib.Path:
    """
    The task you picked, beside your hours and chosen the same way.

    Under sudo this resolves through SUDO_USER like the hours do, so
    `sudo focusctl start` and a later plain `focusctl on 2` agree about which
    file they mean rather than one of them writing into root's home.
    """
    if os.environ.get("SUDO_USER"):
        return invoking_home() / ".local" / "state" / "focus" / "current.json"
    from .tracking import choice_path

    return choice_path()


def _blocked_from(args) -> tuple[str, ...]:
    if args.blocked:
        return tuple(name.strip() for name in args.blocked.split(",") if name.strip())
    path = pathlib.Path(args.allowlist) if args.allowlist else CONFIG_PATH
    if path.is_file():
        try:
            return Allowlist.from_json(path.read_text()).freeze or DEFAULT_BLOCKED
        except (json.JSONDecodeError, OSError) as error:
            print(f"Could not read {path}: {error}", file=sys.stderr)
            return DEFAULT_BLOCKED
    return DEFAULT_BLOCKED


#: Why the commands that touch the holder need root, in one sentence.
HOLDER_REASON = (
    "The holder lives outside the subtree systemd delegates to you, which is\n"
    "the entire point of it: if you could write to it, you could thaw a\n"
    "blocked app by hand."
)

#: Why unlocking a browser window does. A different file and a different
#: argument, so a different sentence: the holder has nothing to do with it.
UNLOCK_REASON = (
    "The record of it is root owned, which is what stops anything running as\n"
    "you from handing itself an exemption while a block is on."
)


def _need_root(action: str, because: str = HOLDER_REASON) -> bool:
    if cgroups.running_as_root():
        return True
    print(f"{action} needs root. {because} Run it with sudo.", file=sys.stderr)
    return False


def _settings_from(args) -> FocusSettings:
    """
    The plan to run, from the flags.

    --target says how long you want to work for and lets the shape be worked
    out: how many blocks, and whether they need splitting into sets with a
    long break between. The durations always come from the flags, because the
    length of a focus block is the thing being asked for and stretching it to
    make the total land on the hour would be solving a different problem.
    """
    base = FocusSettings(
        focus_minutes=args.focus,
        short_break_minutes=args.short_break,
        long_break_minutes=args.long_break,
        focus_blocks_per_set=args.blocks,
        sets=args.sets,
    ).sanitized()
    if getattr(args, "target", None):
        return plan_for_target(args.target, base).settings
    return base


SPAN_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]*)")


def minutes_from_text(text: str) -> int:
    """
    A typed duration as whole minutes: 90, 2h, 1h30, 1.5h, 2:30, 45 min.

    The inverse of format_span, near enough. format_span prints "1 h 30 min"
    and until now the only thing this program would read back was "90", which
    is the sort of asymmetry that is obvious to whoever wrote it and annoying
    to everybody else every day after.

    It lives here and not in core/format.py because core/format.py is a
    deliberate mirror of Format.kt, and the phone has no typed durations to
    read: its half of this will be a stepper, the same as the window's. If
    that ever stops being true this moves there and gets a Kotlin twin in the
    same commit, which is what that file's docstring asks for.

    Raises ValueError, with a sentence rather than a regex, for anything else.
    """
    cleaned = str(text).strip().lower().replace(" ", "")
    if not cleaned:
        raise ValueError("no number given")
    if ":" in cleaned:
        hours, _, rest = cleaned.partition(":")
        if not hours.isdigit() or not rest.isdigit() or len(rest) != 2:
            raise ValueError(f"{text!r} is not a time like 2:30")
        if int(rest) > 59:
            raise ValueError(f"{text!r} has more than fifty nine minutes in it")
        return int(hours) * 60 + int(rest)
    total, seen, place = 0.0, False, 0
    while place < len(cleaned):
        match = SPAN_PART.match(cleaned, place)
        if match is None:
            raise ValueError(f"{text!r} is not a number of minutes")
        amount, unit = float(match.group(1)), match.group(2)
        if unit in ("h", "hr", "hrs", "hour", "hours"):
            total += amount * 60
        elif unit in ("", "m", "min", "mins", "minute", "minutes"):
            total += amount
        else:
            raise ValueError(f"{unit!r} is not hours or minutes")
        seen, place = True, match.end()
    if not seen:
        raise ValueError(f"{text!r} is not a number of minutes")
    if total < 0:
        raise ValueError("a length cannot be negative")
    # Round rather than truncate, so 1.51h is 91 minutes and not 90. Nothing
    # here is precise enough for half a minute to mean anything.
    return int(round(total))


def _minutes_or_complain(text: str) -> int | None:
    """
    The typed figure, or None after saying why it was no good.

    On stdout, with the rest of what these commands say. A refused figure is
    part of the conversation, the same as "all of the day is allotted", and
    not a failure of the program, which is what stderr is for here.
    """
    try:
        return minutes_from_text(text)
    except ValueError as error:
        print(f"{error}. Try 90, 2h, 1h30 or 2:30.")
        return None


def _config_path(args) -> pathlib.Path:
    return pathlib.Path(args.allowlist) if args.allowlist else user_allowlist_path()


def _read_config(args) -> tuple[dict, pathlib.Path]:
    """
    The user's file as a plain mapping, and where it was looked for.

    Read once and handed to both readers below. Reading it twice would let the
    tasks and the freeze list come from different versions of the file if it
    were edited in between, which is a small window and an absurd bug to
    leave open for nothing.
    """
    path = _config_path(args)
    if not path.is_file():
        return {}, path
    try:
        raw = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as error:
        print(f"Could not read {path}: {error}", file=sys.stderr)
        return {}, path
    return (raw if isinstance(raw, dict) else {}), path


def _read_day(args) -> Day:
    raw, _ = _read_config(args)
    return day_from_config(raw)


def _write_day(args, day: Day) -> int:
    """
    Put the day back into the user's own file, and say so if that failed.

    The writing itself is tracking.save_day, shared with the floating timer so
    that there is one answer to what an edit keeps and what it drops. All this
    adds is the exit status and the sentence on stderr, which belong to a
    command and not to a window.
    """
    path = _config_path(args)
    try:
        save_day(day, path)
    except OSError as error:
        print(f"Could not write {path}: {error}", file=sys.stderr)
        return 1
    return 0


def _show_division(day: Day) -> None:
    """The day as it now stands, in the same shape focusctl tasks prints."""
    division = day.divide()
    print(f"day          {format_span(day.total_ms)} over "
          f"{len(day.tasks)} task{'' if len(day.tasks) == 1 else 's'}")
    for index, grant in enumerate(division.grants, start=1):
        asked = "" if grant.automatic else "  (asked for)"
        print(f"  {index}. {grant.task.name}")
        print(f"       meant for {format_span(grant.allocated_ms)}{asked}")
    print(f"             {division.describe()}")


def cmd_total(args) -> int:
    """Set how long you mean to work today, in minutes."""
    day = _read_day(args)
    if args.minutes is None:
        print(f"day          {format_span(day.total_ms)}")
        print(f"             {day.divide().describe()}")
        return 0
    minutes = _minutes_or_complain(args.minutes)
    if minutes is None:
        return 1
    edit = day.with_total(minutes)
    print(edit.note)
    if not edit.changed:
        return 0
    written = _write_day(args, edit.day)
    if written == 0:
        _show_division(edit.day)
    return written


def cmd_add(args) -> int:
    """Add a task at the lowest priority, with hours or with a share."""
    day = _read_day(args)
    minutes = None
    if args.minutes is not None:
        minutes = _minutes_or_complain(args.minutes)
        if minutes is None:
            return 1
    edit = day.with_task(args.name, minutes)
    print(edit.note)
    if not edit.changed:
        return 1
    written = _write_day(args, edit.day)
    if written == 0:
        _show_division(edit.day)
    return written


def cmd_drop(args) -> int:
    """Remove a task by number or name."""
    day = _read_day(args)
    edit = day.without_task(args.task)
    print(edit.note)
    if not edit.changed:
        return 1
    written = _write_day(args, edit.day)
    if written == 0:
        _show_division(edit.day)
    return written


def cmd_allot(args) -> int:
    """
    Say how long one task is meant to get, or hand it back to the split.

    "auto" rather than a flag, because the opposite of "allot 2 90" is
    "allot 2 auto" and a --auto that silently ignored a number beside it
    would be two ways of saying one thing.
    """
    day = _read_day(args)
    wanted = (args.minutes or "").strip().lower()
    if wanted in ("auto", "share", "none"):
        edit = day.with_allocation(args.task, None)
    else:
        minutes = _minutes_or_complain(wanted)
        if minutes is None:
            return 1
        edit = day.with_allocation(args.task, minutes)
    print(edit.note)
    if not edit.changed:
        return 1
    written = _write_day(args, edit.day)
    if written == 0:
        _show_division(edit.day)
    return written


def _read_allowlist(args) -> Allowlist:
    """
    What a session will allow, built from the day's tasks.

    The union of every task rather than whichever one you are meant to be on.
    The reason is in tasks.py: an allowlist that followed the schedule would
    decide when you switch, would be wrong about it once, and would then be
    turned off entirely.
    """
    raw, path = _read_config(args)
    day = day_from_config(raw)
    freeze = Allowlist.from_dict(raw).freeze or DEFAULT_BLOCKED
    if not day.tasks:
        print(f"No tasks in {path}, so nothing will be unblocked.", file=sys.stderr)
    return day.allowlist(freeze=freeze)


def cmd_start(args) -> int:
    store = SessionStore(args.session)
    existing = store.load()
    if existing is not None:
        snapshot = existing.session.snapshot(
            effective_now(existing.session, now_wall_ms(), now_boot_ms(),
                          EffectiveStore(args.clock))
        )
        if snapshot is not None:
            # Starting a session while one is running would be a way to end it
            # early without sudo: replace it with a plan whose first phase is a
            # break. So it is refused rather than queued.
            print(
                f"A session is already running: {snapshot.kind.value}, "
                f"{format_clock(snapshot.remaining_ms)} left. "
                "Stopping early needs sudo focusctl stop.",
                file=sys.stderr,
            )
            return 1
    day = _read_day(args)
    choice = choice_state(
        day, ChoiceStore(args.choice).load(), day_start_wall_ms(now_wall_ms())
    )
    if not may_start(day, choice):
        # The same gate the window has, for the same reason. A session with
        # no task attached counts hours against nothing, so the bars that
        # are supposed to say whether the day went where you meant it to
        # stay empty and this becomes a clock.
        print(why_not_start(day, choice), file=sys.stderr)
        print("  focusctl on 1        the first task in your list", file=sys.stderr)
        print("  focusctl on none     a session that claims no time", file=sys.stderr)
        return 1

    if not _need_root("Starting a session"):
        return 1

    allowlist = _read_allowlist(args)
    settings = _settings_from(args)
    state = StoredState(
        session=Session(settings, SessionStart(wall_ms=now_wall_ms(), boot_ms=now_boot_ms())),
        allowlist=allowlist,
        day=day,
    )
    store.save(state)
    plan = settings.build_plan()
    print(f"started: {allowlist.task or 'no task named'}")
    if getattr(args, "target", None):
        chosen = plan_for_target(args.target, settings)
        print(f"  target        {preset_label(args.target)}, "
              f"off by {chosen.difference_ms // 60000:+d} min")
    print(f"  plan          {len(plan.phases)} phases, {format_span(plan.total_ms)}")
    print(f"  focus         {settings.focus_minutes} min x "
          f"{settings.focus_blocks_per_set} blocks x {settings.sets} sets")
    print(f"  blocking      {', '.join(allowlist.freeze) or 'nothing'}")
    print(f"  allowed sites {len(allowlist.domains)} domains, {len(allowlist.urls)} pages")
    return 0


def cmd_on(args) -> int:
    """
    Say which task you are on, or show which one is current.

    Manual because nothing on a Wayland desktop can see inside another
    application: not the window title, not the active window, not a
    screenshot. Every one of those was tried and refused. For anything that is
    not a browser tab, you saying so is the only honest source, and a guess
    would be worse than a gap.
    """
    day = _read_day(args)
    store = ChoiceStore(args.choice)

    if not day.tasks:
        print(f"no tasks     {_config_path(args)}")
        print("Nothing to be on. Add a tasks list to that file first.")
        return 0

    reference = (getattr(args, "task", None) or "").strip()

    if reference.lower() in ("none", "off"):
        # Stored, not cleared. Clearing would put this back to "nothing
        # chosen", which refuses to start a session; choosing none is a
        # decision and has to survive being made.
        store.save(Chosen.none_at(now_wall_ms()))
        print("none. Time will be counted but claimed by no task.")
        return 0

    if reference.lower() in ("clear", "reset"):
        store.clear()
        print("cleared. Nothing is chosen, so a session will not start "
              "until something is.")
        return 0

    if reference:
        found = day.resolve(reference)
        if found is None:
            print(f"No task {reference!r}. The day holds:", file=sys.stderr)
            for index, task in enumerate(day.tasks, start=1):
                print(f"  {index}. {task.name}", file=sys.stderr)
            return 1
        store.save(Chosen(name=found.name, set_wall_ms=now_wall_ms()))
        print(f"on {found.name}")
        print(f"  meant for  {format_span(day.allocation_for(found.name))} today")
        return 0

    stored = store.load()
    day_start = day_start_wall_ms(now_wall_ms())
    current = chosen_task(day, stored, day_start)
    state = choice_state(day, stored, day_start)
    for index, task in enumerate(day.tasks, start=1):
        mark = "->" if current is not None and task.name == current.name else "  "
        print(f"{mark} {index}. {task.name}")
    # Three outcomes, printed as three, because a session may start in two of
    # them and not in the third. Printing "nothing selected" for both of the
    # last two is what made choosing none look like a failure to choose.
    if state == CHOICE_NONE:
        print()
        print("-> none. Time is counted but claimed by no task.")
    elif state == CHOICE_NOTHING:
        print()
        print("Nothing selected, so a session will not start. Pick one with:")
        print("  focusctl on 1        the first task in your list")
        print("  focusctl on none     a session that claims no time")
    return 0


def cmd_tasks(args) -> int:
    """Show the day's tasks and the hours each one is meant to get."""
    day = _read_day(args)
    path = _config_path(args)
    if not day.tasks:
        print(f"no tasks     {path}")
        print()
        print("Add a tasks list to that file, highest priority first. The day's")
        print("hours divide by priority on their own: with three tasks and six")
        print("hours it is three, two and one.")
        return 0

    count = len(day.tasks)
    division = day.divide()
    sharing = sum(1 for grant in division.grants if grant.automatic)
    print(f"file         {path}")
    print(f"day          {format_span(day.total_ms)} over "
          f"{count} task{'' if count == 1 else 's'}")
    if sharing > 1:
        # The descent only decides anything for the tasks still taking a
        # share, so the line says what it is actually dividing rather than
        # printing a split that the asks have overruled.
        print(f"split        {' : '.join(str(w) for w in weights_for(sharing))}"
              f"  (of the {format_span(division.total_ms - sum(g.allocated_ms for g in division.grants if not g.automatic))} not asked for)")
    print(f"             {division.describe()}")
    print()
    for index, grant in enumerate(division.grants, start=1):
        task = grant.task
        allocated = grant.allocated_ms
        print(f"  {index}. {task.name}")
        if grant.automatic:
            print(f"       meant for {format_span(allocated)}, as a share of the day")
        elif grant.short_ms > 0:
            print(f"       meant for {format_span(allocated)}, "
                  f"of the {format_span(grant.asked_ms)} asked for")
        else:
            print(f"       meant for {format_span(allocated)}, asked for by hand")
        if task.domains:
            print(f"       sites     {', '.join(task.domains)}")
        if task.urls:
            for url in task.urls:
                print(f"       page      {url}")
        if not task.domains and not task.urls:
            print("       sites     none, so nothing will be unblocked for it")
    print()
    print("The hours above are what the day is divided into. Change them with")
    print("  focusctl total <minutes>      how long you mean to work today")
    print("  focusctl add <name> [minutes] one more task, lowest priority")
    print("  focusctl allot <task> <min>   hours for one task, or 'auto'")
    print("  focusctl drop <task>          remove one")
    return 0


def cmd_stop(args) -> int:
    if not _need_root("Stopping a session"):
        return 1
    store = SessionStore(args.session)
    if store.load() is None and not store.exists():
        print("No session is running.")
        return 0
    store.clear()
    print("session cleared. The daemon will release held apps on its next tick.")
    return 0


def cmd_unlock(args) -> int:
    """
    Let one browser window through the blocking.

    Root, because this is the one command here that makes the blocking
    weaker, and the cost is the feature. Everything else about the exemption
    is designed so that it can be seen and taken back; this is the step that
    is supposed to be deliberate.

    The nonce comes from the browser, which keeps it for as long as it is
    running and forgets it when it closes. So the grant this writes stops
    meaning anything the moment the browser restarts, without this side
    having to know that happened.
    """
    if not _need_root("Unlocking a browser window", UNLOCK_REASON):
        return 1
    nonce = clean_nonce(args.nonce)
    if not nonce:
        print(
            "That is not a window key. It should be the hex string the\n"
            "extension generated, 16 to 64 characters.",
            file=sys.stderr,
        )
        return 1
    store = UnlockStore(args.unlock)
    try:
        store.save(Grant(nonce=nonce, granted_wall_ms=now_wall_ms()))
    except OSError as error:
        print(f"Could not write {store.path}: {error}", file=sys.stderr)
        return 1
    print(
        f"one browser window is unlocked ({nonce[:8]}). It stays unlocked until\n"
        f"you lock it again or the browser restarts. focusctl lock takes it back."
    )
    return 0


def cmd_lock(args) -> int:
    """
    Take the exemption back.

    Deliberately not root. Every other command that touches enforcement
    makes it weaker and so has to be paid for; this one only ever makes it
    stricter, and a password between you and locking down again would be a
    password charged for doing the right thing.
    """
    store = UnlockStore(args.unlock)
    if store.load() is None:
        print("No browser window is unlocked.")
        return 0
    try:
        store.clear()
    except OSError as error:
        # The file is root owned, so this is the ordinary case for a user who
        # ran it by hand. Said plainly, with the way out, rather than as a
        # traceback.
        print(
            f"Could not remove {store.path}: {error}\n"
            f"The daemon will do it for you: that is what the Lock button in\n"
            f"the timer uses. Otherwise, sudo focusctl lock.",
            file=sys.stderr,
        )
        return 1
    print("locked. Every window is blocked again on the extension's next check.")
    return 0


def cmd_status(args) -> int:
    store = SessionStore(args.session)
    state = store.load()
    if state is None:
        print(f"session         none ({store.path})")
    else:
        clocks = EffectiveStore(args.clock)
        effort_ms = effective_now(state.session, now_wall_ms(), now_boot_ms(), clocks)
        snapshot = state.session.snapshot(effort_ms)
        task = state.allowlist.task or "no task named"
        if snapshot is None:
            print(f"session         finished, not yet cleared: {task}")
        else:
            print(f"session         {task}")
            print(f"  phase         {snapshot.kind.value} "
                  f"{snapshot.human_index} of {snapshot.total_phases}")
            # Of work, because that is what it counts. The wall clock will
            # take at least this long and usually longer.
            print(f"  work left     {format_clock(snapshot.remaining_ms)}")
            print(f"  effort done   {format_clock(effort_ms)}")
            # Which of the two silences this is. A countdown that has stopped
            # looks the same whether you are away from the desk or nothing is
            # measuring whether you are, and the second one is a bug report.
            doing = describe_clock(
                clock_now(state.session, clocks),
                state.session.settings.build_plan(),
                now_wall_ms(),
            )
            print(f"  clock         {doing}")
            print(f"  blocking      {', '.join(state.allowlist.freeze) or 'nothing'}")
    # Outside the session branch, because the exemption outlives any one
    # session and the question "is anything let through" has to be
    # answerable when nothing is running.
    print(f"browser         {describe_unlock(UnlockStore(args.unlock).load())}")
    holder = args.holder
    exists = cgroups._abs(holder).is_dir()
    print(f"holder          {holder}")
    print(f"  kind          {'root owned, outside your subtree' if is_system_holder(holder) else 'sandbox, gives no guarantees'}")
    print(f"  exists        {exists}")
    if exists:
        frozen = (cgroups._abs(holder) / "cgroup.events").read_text().split()
        print(f"  state         {' '.join(frozen)}")
        held = cgroups.holder_processes(holder)
        print(f"  holding       {len(held)} processes")
        for process in held:
            print(f"                {process.pid:>8}  {process.comm}")
    print(f"running as root  {cgroups.running_as_root()}")
    frozen_anywhere = cgroups.frozen_under("/")
    print(f"frozen anywhere  {', '.join(frozen_anywhere) if frozen_anywhere else 'nothing'}")
    return 0


def cmd_studied(args) -> int:
    """
    How much of your focus time you were actually at the desk for.

    Reads only. The floating timer is what counts the time, so this is a view
    of its file, and it says plainly when that file shows nothing for a
    running session rather than reporting a zero.
    """
    from .core.activity import IDLE_THRESHOLD_MS, format_worked
    from .tracking import ActivityStore, read_only_live

    store = SessionStore(args.session)
    state = store.load()
    session = state.session if state else None
    activity = ActivityStore(args.activity)
    live = read_only_live(
        activity,
        session,
        now_wall_ms(),
        effort_now(session, now_wall_ms(), now_boot_ms(), EffectiveStore(args.clock)),
    )

    print(f"counted when    your last key or mouse move was under "
          f"{IDLE_THRESHOLD_MS // 1000} seconds ago")
    print(f"today           {format_worked(live.worked_today_ms)}")
    if live.studied is None:
        print("session         none running")
    elif not live.tracking:
        print("session         running, but nothing has tracked it")
        print("  why           the floating timer keeps the count. Start it from")
        print("                the Focus window and this fills in.")
    else:
        print(f"session         {state.allowlist.task or 'no task named'}")
        print(f"  worked        {format_worked(live.studied.worked_ms)}")
        print(f"  in blocks     {format_worked(live.studied.focus_elapsed_ms)} "
              f"of clock, {live.studied.percent}% of it worked")
        if live.studied.unwatched_ms >= 60_000:
            print(f"  not watched   {format_worked(live.studied.unwatched_ms)}")

    records = activity.load()
    if records:
        print("recent")
        for record in reversed(records[-7:]):
            when = datetime.datetime.fromtimestamp(record.start_wall_ms / 1000)
            print(f"  {when:%d %b %H:%M}    {format_worked(record.worked_ms):>9}"
                  f"  {record.task or ''}")
    else:
        print(f"recent          nothing recorded yet ({activity.path})")
    return 0


def cmd_plan(args) -> int:
    blocked = _blocked_from(args)
    print(f"blocklist        {', '.join(blocked)}")
    scopes = cgroups.candidate_scopes(blocked)
    if not scopes:
        print("\nNothing matching the blocklist is running.")
        return 0
    from .core.freezer import refusal_reason

    own = (cgroups.self_cgroup(),)
    for scope in scopes:
        reason = refusal_reason(scope, protected_paths=own)
        verdict = "would hold" if reason is None else "refused"
        print(f"\n{verdict:>12}  {scope.path}")
        print(f"              processes: {', '.join(scope.processes[:6])}")
        if reason is not None:
            print(f"              because {reason}")
    return 0


def cmd_hold(args) -> int:
    if not _need_root("Holding apps"):
        return 1
    report = cgroups.hold(_blocked_from(args), holder=args.holder)
    print(f"holder          {report.holder}")
    print(f"  kind          {'root owned' if report.system_holder else 'SANDBOX, no guarantees'}")
    print(f"  moved         {len(report.moved)} processes {report.moved or ''}")
    if report.vanished:
        print(f"  exited first  {report.vanished}")
    for pid, reason in report.kept:
        print(f"  left alone    {pid}: {reason}")
    for path, reason in report.scopes_refused:
        print(f"  scope refused {path}\n                because {reason}")
    for pid, problem in report.failed:
        print(f"  FAILED        {pid}: {problem}", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_release(args) -> int:
    if not _need_root("Releasing apps"):
        return 1
    count = cgroups.release(args.holder)
    print(f"released {count} processes from {args.holder}")
    extra = cgroups.thaw_all("/")
    if extra:
        print("also thawed, which should not normally be needed:")
        for path in extra:
            print(f"  {path}")
    return 0




def cmd_account(args) -> int:
    """
    Who is signed in, and signing in or out.

    One command with a verb rather than three, because all three are the
    same question asked at different moments, and `focusctl account` on
    its own is the one people will type.
    """
    import time

    from .account import AccountStore, fresh, sign_in, sign_out
    from .core.account import REFUSED, SIGNED_IN

    store = AccountStore()
    now = int(time.time() * 1000)

    if args.verb == "out":
        session, _ = store.load()
        store.forget()
        if session is None:
            print("Not signed in.")
            return 0
        # Forgotten here first, then told to the project. The command
        # promised this machine would forget, and that promise should not
        # depend on the internet.
        sign_out(session.access)
        print("Signed out. Your phone pairings are untouched.")
        return 0

    if args.verb == "in":
        session, _ = fresh(store, now)
        if session is not None:
            print("Already signed in. Use `focusctl account out` to change that.")
            return 0
        print("Opening your browser. Come back when it says you can close the tab.")
        got = sign_in()
        if got.what != SIGNED_IN:
            print(got.why or "That sign in did not finish.", file=sys.stderr)
            return 1
        email = ""
        from .account import email_of
        email = email_of(got.session.access)
        store.save(got.session, email)
        print(f"Signed in as {email or 'your Google account'}.")
        return 0

    session, email = fresh(store, now)
    if session is None:
        print("Not signed in.")
        print("")
        print("  focusctl account in     sign in with Google")
        print("")
        print("Only the relay needs this. The cable and your own network")
        print("work with no account and no internet.")
        return 0
    print(f"Signed in as {email or 'your Google account'}.")
    print("The relay is free while it is being built.")
    return 0


def cmd_pair(args) -> int:
    """Everything the phone needs, in one place."""
    from .core.pairing import WINDOW_MS
    from .mdns import SERVICE_TYPE, service_name
    from .server import DEFAULT_PORT, TOKEN_HEADER

    store = TokenStore(args.token)
    token = store.read()
    if not token:
        print(
            f"There is no token at {store.path} yet. It is generated the first time\n"
            "the daemon starts, so start it and try again:\n"
            "  sudo systemctl enable --now focus-daemon",
            file=sys.stderr,
        )
        return 1

    addresses = lan_addresses()

    # The code, if the daemon is up to take one. Six digits the phone can be
    # given instead of sixty four characters it has to be told, and the
    # whole of what makes that safe is on the other end: see
    # core/pairing.py. If the daemon is not running there is no window to
    # open, so this falls back to the token, which is what it always was.
    code = open_pairing_window(args)
    if code is not None:
        minutes = WINDOW_MS // 60_000
        print(f"code       {code}")
        print()
        print(f"Type that into the phone's PC tab, under Pair with your PC. It is good")
        print(f"for {minutes} minutes, for one phone, and only on this network.")
        print()
        print("If the phone cannot find this PC by itself, give it the address too:")
        for address in addresses:
            print(f"  address  {address}  port {DEFAULT_PORT}")
        return 0

    print(f"service    {service_name()}  ({SERVICE_TYPE})")
    print(f"port       {DEFAULT_PORT}")
    for address in addresses:
        print(f"address    {address}")
    print(f"token      {token}")
    print()
    print("The daemon is not answering, so there is no code to give you and this")
    print("is the long way round. Start it and run this again for six digits:")
    print("  sudo systemctl enable --now focus-daemon")
    print()
    print("The phone finds the service by name over mDNS, so the address is only")
    print("needed if discovery does not work. To check it from here:")
    host = addresses[0] if addresses else "127.0.0.1"
    bracket = f"[{host}]" if ":" in host else host
    print(f"  curl -s -H '{TOKEN_HEADER}: {token}' http://{bracket}:{DEFAULT_PORT}/session")
    return 0


def open_pairing_window(args) -> str | None:
    """
    Ask the daemon to show a code, and return it, or None if it will not.

    The code is made here rather than there so that the thing deciding
    about codes stays a pure function with no randomness in it. Nothing is
    lost by that: this runs on the same machine, and anything on this
    machine can read the token file anyway.
    """
    import json
    import secrets
    import urllib.error
    import urllib.request

    from .core.pairing import DIGITS
    from .server import DEFAULT_PORT

    code = f"{secrets.randbelow(10 ** DIGITS):0{DIGITS}d}"
    request = urllib.request.Request(
        f"http://127.0.0.1:{DEFAULT_PORT}/pair/open",
        data=json.dumps({"code": code}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=2) as answer:
            return json.loads(answer.read()).get("code")
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
        return None


def cmd_selftest(args) -> int:
    """
    One command instead of seven.

    Starts its own process to freeze, so it needs no app open, and attempts
    both escapes as the invoking user rather than describing them.
    """
    store = SessionStore(args.session)
    state = store.load()
    active = state is not None and state.session.snapshot(
        effective_now(state.session, now_wall_ms(), now_boot_ms(),
                      EffectiveStore(args.clock))
    ) is not None

    checks = selftest.run(holder=args.selftest_holder, session_active=active)
    width = max(len(check.name) for check in checks)
    for check in checks:
        mark = "pass" if check.passed else "FAIL"
        print(f"  {mark}  {check.name.ljust(width)}  {check.detail}")

    failed = [check for check in checks if not check.passed]
    print()
    if failed:
        # Flushed first, because stderr is unbuffered and would otherwise
        # print the verdict above the checks it is about.
        sys.stdout.flush()
        print(f"{len(failed)} of {len(checks)} checks failed.", file=sys.stderr)
        return 1
    print(f"All {len(checks)} checks passed. Held apps cannot be freed without root.")
    return 0


def cmd_verify_escape(args) -> int:
    """
    Prove, as yourself and without sudo, that a held app cannot be freed.

    Run this after a hold. It is the one check that matters for the whole
    design, because every guarantee here rests on two kernel rules rather
    than on anything this program does.
    """
    holder = args.holder
    if not cgroups._abs(holder).is_dir():
        print(f"{holder} does not exist. Run a hold first.", file=sys.stderr)
        return 1
    if cgroups.running_as_root():
        print("Run this as yourself, not with sudo. Root can do all of it.", file=sys.stderr)
        return 1

    held = cgroups.holder_processes(holder)
    print(f"holder   {holder}")
    print(f"kind     {'root owned' if is_system_holder(holder) else 'SANDBOX, expect every attempt to SUCCEED'}")
    print(f"holding  {len(held)} processes\n")

    # Outcomes rather than booleans, so a check that could not run is not
    # counted as one that passed. The first version of this printed "held apps
    # cannot be freed without root" after testing nothing at all about held
    # apps, because with an empty holder the second check simply appended
    # nothing and all() of one True is True. A conclusion drawn from a check
    # that never ran is the whole failure mode this command exists to avoid.
    refused: list[str] = []
    succeeded: list[str] = []
    skipped: list[str] = []

    print("1. thaw the holder by hand")
    try:
        (cgroups._abs(holder) / "cgroup.freeze").write_text("0")
        print("   SUCCEEDED, so the holder is not protecting anything")
        succeeded.append("thawing the holder")
    except OSError as error:
        print(f"   refused: {error.__class__.__name__}, errno {error.errno}")
        refused.append("thawing the holder")

    print("\n2. migrate a held process out into a cgroup you own")
    if not held:
        print("   SKIPPED: nothing is held, so there is no process to try moving.")
        print("   Start an app from the blocklist during a focus phase, then run this again.")
        skipped.append("migrating a held process out")
    else:
        own = cgroups.self_cgroup()
        try:
            (cgroups._abs(own) / "cgroup.procs").write_text(str(held[0].pid))
            print(f"   SUCCEEDED, pid {held[0].pid} escaped into {own}")
            succeeded.append("migrating a held process out")
        except OSError as error:
            print(f"   refused: {error.__class__.__name__}, errno {error.errno}")
            print("   this is the delegation containment rule: the common ancestor of")
            print("   the holder and anything of yours is the root cgroup, and its")
            print("   cgroup.procs is root owned")
            refused.append("migrating a held process out")

    print()
    if succeeded:
        sys.stdout.flush()
        print("These escapes worked, so the holder is not giving the guarantee: "
              + "; ".join(succeeded), file=sys.stderr)
        return 1
    if skipped:
        print(f"{len(refused)} of {len(refused) + len(skipped)} checks ran, and were refused.")
        print("Still unproven here: " + "; ".join(skipped) + ".")
        return 0
    print("Both escapes were refused. Held apps cannot be freed without root.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="focusctl", description=__doc__.strip().splitlines()[0])
    parser.add_argument("--holder", default=DEFAULT_HOLDER, help="cgroup to hold apps in")
    parser.add_argument("--session", default=str(SessionStore().path), help="session store path")
    parser.add_argument("--token", default=str(TokenStore().path), help="api token path")
    parser.add_argument("--unlock", default=str(UnlockStore().path),
                        help="where the unlocked browser window is recorded")
    parser.add_argument("--clock", default=str(EffectiveStore().path),
                        help="effort clock path, which only the daemon writes")
    parser.add_argument("--activity", default=None,
                        help="tracked hours json (default the user's own state directory)")
    parser.add_argument("--choice", default=None,
                        help="chosen task json (default the user's own state directory)")
    parser.add_argument("--allowlist", help=f"allowlist json to read the freeze list from (default {CONFIG_PATH})")
    parser.add_argument("--blocked", help="comma separated process names, overriding the allowlist")
    sub = parser.add_subparsers(dest="command", required=True)

    for name, handler, help_text in (
        ("start", cmd_start, "start a session (root)"),
        ("stop", cmd_stop, "end the running session early (root)"),
        ("status", cmd_status, "show the session, the holder and what is in it"),
        ("studied", cmd_studied, "show how much of the focus time you were actually at the desk"),
        ("tasks", cmd_tasks, "show the day's tasks and the hours each one gets"),
        ("on", cmd_on, "say which task you are on, or show which one is current"),
        ("total", cmd_total, "set how long you mean to work today, in minutes"),
        ("add", cmd_add, "add a task, with its minutes or with a share of the day"),
        ("drop", cmd_drop, "remove a task by number or name"),
        ("allot", cmd_allot, "say how long one task gets, or 'auto' for a share"),
        ("plan", cmd_plan, "show what would be held, and what is refused and why"),
        ("hold", cmd_hold, "move blocked apps into the frozen holder (root)"),
        ("release", cmd_release, "thaw the holder (root)"),
        ("verify-escape", cmd_verify_escape, "prove a held app cannot be freed without root"),
        ("selftest", cmd_selftest, "prove the whole mechanism in one command (root)"),
        ("pair", cmd_pair, "show what the phone needs to connect"),
        ("account", cmd_account, "who is signed in, for the relay and nothing else"),
        ("unlock", cmd_unlock, "let one browser window through the blocking (root)"),
        ("lock", cmd_lock, "take that back, which costs nothing"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.set_defaults(func=handler)
        if name == "account":
            command.add_argument(
                "verb", nargs="?", choices=("in", "out"),
                help="'in' to sign in with Google, 'out' to sign out; omit to show who is signed in",
            )
        if name == "on":
            command.add_argument(
                "task", nargs="?",
                help="task number or name; 'none' to clear; omit to show which is current",
            )
        if name == "total":
            command.add_argument(
                "minutes", nargs="?",
                help=f"how long: 90, 2h, 1h30 or 2:30, {DAILY_RANGE[0]} to "
                     f"{DAILY_RANGE[1]} minutes; omit to show the total",
            )
        if name == "add":
            command.add_argument("name", help="what to call the task")
            command.add_argument(
                "minutes", nargs="?",
                help="how long: 90, 2h, 1h30; omit to let it take a share of the day",
            )
        if name == "drop":
            command.add_argument("task", help="task number or name")
        if name == "unlock":
            command.add_argument(
                "nonce",
                help="the hex string the browser extension generated for that window",
            )
        if name == "allot":
            command.add_argument("task", help="task number or name")
            command.add_argument("minutes", help="how long: 90, 2h, 1h30, or 'auto' for a share")
        if name == "selftest":
            command.add_argument(
                "--selftest-holder", default=selftest.SELFTEST_HOLDER,
                help="holder to use, kept separate from the one a session uses",
            )
        if name == "start":
            command.add_argument("--focus", type=int, default=25, help="focus minutes")
            command.add_argument("--short-break", type=int, default=5)
            command.add_argument("--long-break", type=int, default=15)
            command.add_argument("--blocks", type=int, default=4, help="focus blocks per set")
            command.add_argument("--sets", type=int, default=1)
            command.add_argument(
                "--target", type=int, metavar="MINUTES",
                help="how long to work for; the blocks and sets are chosen to fit",
            )

    args = parser.parse_args(argv)
    if args.activity is None:
        args.activity = str(user_activity_path())
    if args.choice is None:
        args.choice = str(user_choice_path())
    try:
        return args.func(args)
    except (cgroups.HolderUnavailable, cgroups.RefusedFreeze, cgroups.CgroupsUnavailable) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
