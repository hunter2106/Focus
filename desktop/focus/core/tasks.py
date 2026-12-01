"""
The day's tasks, in priority order, and how the day's hours divide between
them.

Everything here is pure: values in, values out, no clock, no files, no
network. The reason is the same one allowlist.py gives. This decides how long
you are meant to spend on each thing, and a progress bar that argues with the
file it came from is worse than no progress bar, so the numbers are derived in
one place and read everywhere else.

The one rule worth stating outright, because the rest of the file is just
consequences of it:

    the hours are set once, for the day, and every per task figure is
    derived from that total and the order of the list.

Nothing stores "task two gets two hours". Storing it would mean the total and
the parts could disagree, and nothing in the code could notice, because both
would be internally consistent. Change the total or reorder the list and every
allocation follows, because there is only ever one number written down.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from .allowlist import Allowlist, Reason, explain
from .format import format_span
from .plan import MINUTE_MS

#: How many tasks a day may hold. Past this the split hands the last task
#: minutes rather than hours, which is not a plan, it is a rounding error with
#: a name on it.
MAX_TASKS = 6

#: What the day's total may be, in minutes. Half an hour is the smallest thing
#: worth dividing; sixteen hours is past the point where the app is the
#: problem.
DAILY_RANGE = (30, 960)

#: The default when nothing has been set yet.
DEFAULT_DAILY_MINUTES = 360


def clamp_daily_minutes(minutes: Any) -> int:
    """The day's total, forced into DAILY_RANGE. Junk becomes the default."""
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        return DEFAULT_DAILY_MINUTES
    low, high = DAILY_RANGE
    return max(low, min(high, value))


@dataclass(frozen=True)
class Task:
    """
    One thing to study, and the sites it is studied on.

    The sites are the same two kinds allowlist.py already understands, for the
    same reason: a domain is a whole site, a url is one page, and a Claude
    conversation is a url rather than a domain because claude.ai as a whole is
    not one task.
    """

    name: str
    domains: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()

    #: The one page this task is worked on, when there is one.
    #:
    #: Here rather than in a map of its own because it belongs to the task:
    #: "DSA" means a particular Claude conversation, and keeping the two
    #: together is what stops a renamed task pointing at the wrong chat.
    #:
    #: It is what the phone opens when you switch to the application that
    #: page lives in. The desktop app does not say which conversation is on
    #: screen, through any route that exists, so this is you saying it once
    #: instead of the machine guessing every time.
    mirror: str = ""

    @property
    def allowlist(self) -> Allowlist:
        """This task's sites, as the thing the blocker already understands."""
        return Allowlist(task=self.name, domains=self.domains, urls=self.urls)

    def matches(self, url: str) -> bool:
        """
        Whether a URL is this task being worked on.

        Stricter than is_allowed on purpose. A browser's own pages and
        about:blank are allowed to exist during a session, because blocking
        them breaks the browser, but they are not a task being studied and
        must never earn credit towards one.
        """
        return explain(self.allowlist, url) in (Reason.DOMAIN, Reason.URL)

    def to_dict(self) -> dict:
        encoded = {
            "name": self.name,
            "sites": {"domains": list(self.domains), "urls": list(self.urls)},
        }
        # Left out when empty, so a task written before this existed and one
        # written now with no page are the same bytes.
        if self.mirror:
            encoded["mirror"] = self.mirror
        return encoded

    @staticmethod
    def from_dict(raw: Mapping) -> "Task":
        sites = raw.get("sites") or {}
        mirror = str(raw.get("mirror") or "").strip()
        return Task(
            name=str(raw.get("name") or "").strip(),
            domains=_clean(sites.get("domains")),
            urls=_clean(sites.get("urls")),
            # Only a page. This one is opened on the phone without being
            # asked about, so it goes through the same gate as every other
            # url that crosses.
            mirror=mirror if mirror.lower().startswith(("http://", "https://")) else "",
        )


def _clean(values: Iterable | None) -> tuple[str, ...]:
    if not values:
        return ()
    out = []
    for value in values:
        text = str(value).strip()
        if text:
            out.append(text)
    return tuple(out)


def weights_for(count: int) -> tuple[int, ...]:
    """
    The share each priority gets, highest first.

    Three tasks are 3:2:1, which is where this came from: six hours over three
    tasks is three, two and one. The general form is the same descent, so the
    first task always gets the largest share and the last always gets the
    smallest, with the gap between neighbours constant.

    A straight descent rather than anything cleverer because it is the only
    one that can be explained in a sentence to the person it is rationing, and
    a split nobody can predict is a split nobody will trust.
    """
    if count <= 0:
        return ()
    return tuple(range(count, 0, -1))


def allocations_ms(count: int, daily_minutes: int) -> tuple[int, ...]:
    """
    Milliseconds for each priority, highest first, summing to exactly the day.

    Largest remainder, not rounding. The leftover goes to the largest
    remainders, ties broken towards the higher priority.

    That tie break is unreachable today, which was measured rather than
    assumed: across every legal total and task count, no remainder tie ever
    straddles the cut, so the order of equal remainders never decides
    anything. It stays because it costs a sort key and because the thing
    making it unreachable is the particular set of divisors MAX_TASKS
    produces, which a later change could alter without anyone thinking about
    this function. A test cannot pin it, and a test that claimed to would be
    claiming something false.

    Rounding each share instead would give the same answer today. That was
    checked rather than assumed: across every legal total and every task count
    this file allows, 5586 combinations, rounding and largest remainder agree
    exactly and both add up. So this is not a bug fix, and a test that claimed
    to catch rounding here would be claiming something false.

    It is still largest remainder, because it is exact by construction rather
    than by coincidence. The agreement depends on MINUTE_MS sharing factors
    with the divisors that MAX_TASKS produces; raise MAX_TASKS or change the
    units and rounding can start losing a millisecond, while this cannot. The
    invariant is pinned by a test over the whole domain, not by this comment.
    """
    if count <= 0:
        return ()
    total = clamp_daily_minutes(daily_minutes) * MINUTE_MS
    weights = weights_for(count)
    divisor = sum(weights)

    shares = [total * weight // divisor for weight in weights]
    remainders = [total * weight % divisor for weight in weights]

    leftover = total - sum(shares)
    # Highest remainder first, then highest priority. Both keys descend, so
    # the index is negated rather than reversed.
    order = sorted(range(count), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        shares[i] += 1

    return tuple(shares)


@dataclass(frozen=True)
class Day:
    """
    What you mean to do today: the tasks in order, and the hours in total.

    The allocations are a method rather than a field. That is the whole design
    in one line: there is no way to write down a day whose parts disagree with
    its total, because the parts are not written down at all.
    """

    tasks: tuple[Task, ...] = ()
    daily_minutes: int = DEFAULT_DAILY_MINUTES

    @property
    def total_ms(self) -> int:
        return clamp_daily_minutes(self.daily_minutes) * MINUTE_MS

    def allocations(self) -> tuple[int, ...]:
        return allocations_ms(len(self.tasks), self.daily_minutes)

    def allocation_for(self, name: str) -> int:
        """Milliseconds meant for one task by name, or zero if it is not in the day."""
        for task, allocated in zip(self.tasks, self.allocations()):
            if task.name == name:
                return allocated
        return 0

    def task_for(self, url: str) -> Task | None:
        """
        Which task a URL counts towards, or None.

        Priority order decides ties, and ties are not rare: a stackoverflow
        tab can plausibly belong to any of them. Giving it to the highest
        priority task that claims it is the only answer that does not need a
        rule nobody can remember.
        """
        for task in self.tasks:
            if task.matches(url):
                return task
        return None

    def task_named(self, name: str) -> Task | None:
        """The task with this name, or None. Names are the key everywhere."""
        wanted = (name or "").strip()
        if not wanted:
            return None
        for task in self.tasks:
            if task.name == wanted:
                return task
        return None

    def task_at(self, position: int) -> Task | None:
        """
        The task at a one based priority position, or None.

        One based because the bars are numbered that way on screen and in
        focusctl tasks, and a person typing "on 2" means the second bar. Zero
        is refused rather than treated as the first, since a zero can only be
        a mistake and silently accepting it would credit the wrong task.
        """
        try:
            index = int(position)
        except (TypeError, ValueError):
            return None
        if index < 1 or index > len(self.tasks):
            return None
        return self.tasks[index - 1]

    def resolve(self, reference: str) -> Task | None:
        """
        A task from either a position or a name, as typed.

        A reference that is all digits is a position; anything else is a name.
        A task actually named "2" would be unreachable by name, which is worth
        the ambiguity being resolved one way rather than left to a flag.
        """
        text = (reference or "").strip()
        if not text:
            return None
        if text.isdigit():
            return self.task_at(int(text))
        return self.task_named(text)

    def allowlist(self, freeze: tuple[str, ...] = (), label: str = "") -> Allowlist:
        """
        Everything the browser may open today, as one value.

        The union of every task, not just the one you are supposed to be on.
        Allowing only the current task would mean the app decides when you
        switch, and the first time it was wrong about that you would turn the
        whole thing off. The progress bars are what apply the pressure; the
        allowlist only keeps the distractions out.
        """
        domains: list[str] = []
        urls: list[str] = []
        for task in self.tasks:
            for domain in task.domains:
                if domain not in domains:
                    domains.append(domain)
            for url in task.urls:
                if url not in urls:
                    urls.append(url)
        return Allowlist(
            task=label or ", ".join(task.name for task in self.tasks),
            domains=tuple(domains),
            urls=tuple(urls),
            freeze=freeze,
        )

    def sanitized(self) -> "Day":
        """
        A day that can be stored: named tasks only, no duplicates, capped.

        Names are the key everything else uses to find a task's hours, so two
        tasks with one name would make "how long on this" ambiguous, and an
        unnamed task could never be reported at all.
        """
        seen: set[str] = set()
        kept: list[Task] = []
        for task in self.tasks:
            name = task.name.strip()
            if not name or name in seen:
                continue
            seen.add(name)
            # replace() rather than rebuilding field by field. The hand
            # written version silently drops whatever field is added to Task
            # next, and it already did: the page a task is worked on was
            # lost here on every read, so the phone opened claude.ai's front
            # page instead of the conversation. tracking.py carries the same
            # comment about Record, which is where this was learned the
            # first time.
            kept.append(replace(task, name=name))
            if len(kept) >= MAX_TASKS:
                break
        return Day(tasks=tuple(kept), daily_minutes=clamp_daily_minutes(self.daily_minutes))

    def to_dict(self) -> dict:
        return {
            "daily_minutes": clamp_daily_minutes(self.daily_minutes),
            "tasks": [task.to_dict() for task in self.tasks],
        }

    @staticmethod
    def from_dict(raw: Any) -> "Day":
        """Never raises. Anything unreadable becomes an empty day."""
        if not isinstance(raw, Mapping):
            return Day()
        raw_tasks = raw.get("tasks")
        tasks: list[Task] = []
        if isinstance(raw_tasks, (list, tuple)):
            for entry in raw_tasks:
                if isinstance(entry, Mapping):
                    tasks.append(Task.from_dict(entry))
        return Day(
            tasks=tuple(tasks),
            daily_minutes=clamp_daily_minutes(raw.get("daily_minutes")),
        ).sanitized()


def day_from_config(raw: Any) -> Day:
    """
    A day from the file the user keeps, in either shape it may be in.

    The shape that exists today is one task: a name, its sites, and the list
    of apps to freeze. That file was written by hand and is the user's own, so
    it keeps working and is read as a day of exactly one task, which the split
    then hands the whole total to.

    A file that has grown a `tasks` list is read as the list. Both shapes are
    accepted by the same function rather than by a migration step, because a
    migration would have to rewrite a file the user edits, and the first time
    it did that badly they would lose their allowlist.
    """
    if not isinstance(raw, Mapping):
        return Day()

    minutes = clamp_daily_minutes(raw.get("daily_minutes"))
    if raw.get("tasks"):
        return Day.from_dict({"tasks": raw.get("tasks"), "daily_minutes": minutes})

    legacy = Allowlist.from_dict(raw)
    if not (legacy.task or legacy.domains or legacy.urls):
        return Day(daily_minutes=minutes)
    return Day(
        tasks=(
            Task(
                # A file with sites but no task name still has one task in it.
                # Calling it "Focus" is better than dropping it, which would
                # silently unblock nothing.
                name=legacy.task or "Focus",
                domains=legacy.domains,
                urls=legacy.urls,
            ),
        ),
        daily_minutes=minutes,
    ).sanitized()


@dataclass(frozen=True)
class Chosen:
    """
    The task you said you are on, and when you said it.

    A manual choice rather than a detected one, because nothing on this
    desktop can see inside a native Wayland application: not the window
    title, not the active window, not a screenshot. That was tested rather
    than assumed. So for anything that is not a browser tab, the only honest
    source is you saying so.

    The timestamp is kept so the choice can be expired at the day boundary. A
    choice is a standing one and should survive a session ending, a break and
    a walk to the kitchen, but yesterday's choice is not evidence about today
    and silently crediting today's first hour to it would be the kind of quiet
    wrong number that makes a tracker worth ignoring.
    """

    #: The task's name, or empty for a deliberate "not a task" session.
    #:
    #: Empty is a real answer here, and that is the whole reason this type
    #: is not just a string. There are three states, not two: nothing
    #: chosen, chosen to be nothing, and a task. A session may not start in
    #: the first, because starting with no task is how a day of focus turns
    #: into a day of sitting at a timer. The second is a choice and is
    #: allowed, which is why it has to be storable.
    name: str
    set_wall_ms: int

    @property
    def is_none(self) -> bool:
        """Whether this is a deliberate choice of no task."""
        return not self.name

    def to_dict(self) -> dict:
        return {"name": self.name, "set_wall_ms": int(self.set_wall_ms)}

    @staticmethod
    def from_dict(raw: Any) -> "Chosen | None":
        """
        Never raises. Anything unreadable is no choice at all.

        An empty name is readable and means no task, deliberately. The file
        existing at all is what separates that from having chosen nothing,
        so the timestamp has to parse: a mapping with no usable time is
        garbage rather than a decision.
        """
        if not isinstance(raw, Mapping):
            return None
        try:
            set_wall_ms = int(raw.get("set_wall_ms"))
        except (TypeError, ValueError):
            return None
        if set_wall_ms < 0:
            return None
        return Chosen(name=str(raw.get("name") or "").strip(), set_wall_ms=set_wall_ms)

    @staticmethod
    def none_at(now_wall_ms: int) -> "Chosen":
        """A deliberate choice of no task, made now."""
        return Chosen(name="", set_wall_ms=int(now_wall_ms))


#: What a stored choice amounts to right now, as named states.
#:
#: Three rather than two, because "I have not said" and "I have said none"
#: lead to opposite behaviour: the first refuses to start a session, the
#: second starts one that claims no time.
CHOICE_NOTHING = "nothing"
CHOICE_NONE = "none"
CHOICE_TASK = "task"


def choice_state(
    day: Day, chosen: Chosen | None, day_start_wall_ms: int
) -> str:
    """
    Which of the three states the stored choice is in.

    A choice naming a task that has since left the config reads as nothing
    chosen rather than as a task. That is deliberate: the safe failure is
    being asked to choose again, and the unsafe one is crediting hours to a
    task the day no longer contains.

    Yesterday's choice expires, "none" included. A standing choice should
    survive a break and a walk to the kitchen, but not a night's sleep: the
    point of requiring one is that you decide what today is for.
    """
    if chosen is None or chosen.set_wall_ms < day_start_wall_ms:
        return CHOICE_NOTHING
    if chosen.is_none:
        return CHOICE_NONE
    return CHOICE_TASK if day.task_named(chosen.name) is not None else CHOICE_NOTHING


def may_start(day: Day, choice: str) -> bool:
    """
    Whether a session may begin, given what has been chosen.

    A day with no tasks in it may always start. There is nothing to choose,
    so refusing would leave the app unusable for anyone who has not written
    a config yet, and the bars already say the list is empty.
    """
    if not day.tasks:
        return True
    return choice != CHOICE_NOTHING


def why_not_start(day: Day, choice: str) -> str:
    """The reason, in words, or empty when it may start."""
    if may_start(day, choice):
        return ""
    return "Pick a task first, or choose None for a session that claims no time."


def adopt_choice(
    day: Day,
    chosen: Chosen | None,
    task_name: str,
    session_start_wall_ms: int,
) -> Chosen | None:
    """
    The choice a session arriving from the other device should leave behind.

    The phone refuses to start without a task, the same as the laptop does,
    and sends the name with the session. This is what the laptop does with
    it: the name becomes the standing choice here too, so the hours are
    credited to the task you picked on the phone rather than to nothing.

    None means leave the choice alone, and there are three ways to get it. An
    unnamed session says nothing about what you are working on, so it is not
    evidence. A name the day does not contain is not a task here, and
    inventing one would credit hours to something not in your list. And a
    choice you made yourself after this session began outranks the session:
    starting on the phone then switching task on the laptop is a sequence
    with an obvious meaning, and overwriting the later act with the earlier
    one would be the app arguing with you.

    Deliberately not symmetrical with `choice_state`: this does not expire at
    the day boundary, because the session is now and a session is evidence
    about now.
    """
    name = str(task_name or "").strip()
    if not name or day.task_named(name) is None:
        return None
    if chosen is not None and chosen.set_wall_ms >= int(session_start_wall_ms):
        return None
    if chosen is not None and chosen.name == name:
        return None
    return Chosen(name=day.task_named(name).name, set_wall_ms=int(session_start_wall_ms))


def chosen_task(
    day: Day, chosen: Chosen | None, day_start_wall_ms: int
) -> Task | None:
    """
    The task a manual choice points at, if it still counts.

    Three ways it does not: no choice, a choice naming a task that is no
    longer in the day, and a choice made before today began. All three mean
    the same thing to a caller, which is that nothing has been chosen.
    """
    if chosen is None or chosen.set_wall_ms < day_start_wall_ms:
        return None
    return day.task_named(chosen.name)


@dataclass(frozen=True)
class Progress:
    """One bar: what was meant, what happened."""

    name: str
    allocated_ms: int
    worked_ms: int

    @property
    def fraction(self) -> float:
        """Clamped to one, so a bar cannot draw past its own end."""
        if self.allocated_ms <= 0:
            return 1.0 if self.worked_ms > 0 else 0.0
        return min(1.0, self.worked_ms / self.allocated_ms)

    @property
    def percent(self) -> int:
        return int(round(self.fraction * 100))

    @property
    def remaining_ms(self) -> int:
        return max(0, self.allocated_ms - self.worked_ms)

    @property
    def done(self) -> bool:
        return self.allocated_ms > 0 and self.worked_ms >= self.allocated_ms

    @property
    def overrun_ms(self) -> int:
        """
        Time past the allocation, kept rather than clipped.

        The bar stops at full, but the figure does not, because four hours on
        the first task when three were planned is the thing worth telling you
        about and silently discarding it would hide it.
        """
        return max(0, self.worked_ms - self.allocated_ms)

    def describe(self) -> str:
        if self.allocated_ms <= 0:
            return f"{self.name}: {format_span(self.worked_ms)}"
        if self.done:
            extra = f", {format_span(self.overrun_ms)} over" if self.overrun_ms else ""
            return f"{self.name}: done, {format_span(self.worked_ms)}{extra}"
        return (
            f"{self.name}: {format_span(self.worked_ms)}"
            f" of {format_span(self.allocated_ms)}, {format_span(self.remaining_ms)} left"
        )


def progress_for(day: Day, worked_by_name: Mapping[str, int]) -> tuple[Progress, ...]:
    """One bar per task, in priority order."""
    return tuple(
        Progress(
            name=task.name,
            allocated_ms=allocated,
            worked_ms=max(0, int(worked_by_name.get(task.name, 0))),
        )
        for task, allocated in zip(day.tasks, day.allocations())
    )


def day_progress(day: Day, worked_by_name: Mapping[str, int]) -> Progress:
    """
    The one bar across the whole day.

    Counts only time on the day's tasks. Time on something else was either
    blocked or was not a task, and either way it is not progress towards this.
    """
    worked = sum(max(0, int(worked_by_name.get(task.name, 0))) for task in day.tasks)
    return Progress(name="Today", allocated_ms=day.total_ms, worked_ms=worked)


def behind(progresses: Iterable[Progress]) -> Progress | None:
    """
    Which task is furthest behind, and so the one to be on now.

    By fraction of its own allocation rather than by minutes left, because the
    allocations differ: twenty minutes short of a one hour task is further
    behind than twenty minutes short of a three hour one, and the point is to
    finish the day evenly rather than to finish the biggest thing first.

    Ties go to the higher priority, which is what the input order already is.
    """
    best: Progress | None = None
    for progress in progresses:
        if progress.done:
            continue
        if best is None or progress.fraction < best.fraction:
            best = progress
    return best
