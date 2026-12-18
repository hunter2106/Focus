# Focus

A pomodoro timer that blocks the apps you choose while a focus phase is
running, lets them through during the breaks, and resists being stopped in a
moment of weakness. One session, enforced on a phone and a PC. A focus block
advances by the work you did rather than by the time that passed, so the break
is something the work buys.

Built for one phone, a Motorola Edge 60 Pro, installed by sideloading, and one
machine, Ubuntu 22.04 on Wayland. Not aimed at the Play Store, which rejects
accessibility-based blockers.

## Layout

- `android/` is the phone app. Gradle commands run from there, not from the
  repository root.
- `desktop/` is the PC half: a root owned daemon, a `focusctl` command, one
  window and an activity tracker. Python 3.10, no dependencies at all.
- `extension/` is the browser half, a Chrome extension that enforces the site
  allowlist. Manifest V3, no dependencies, no build step. It ships inside the
  Linux archive rather than as a release asset of its own.
- `cloud/` is the relay and the subscriptions behind it: one Supabase edge
  function and the migrations for two tables. The only part that runs on
  somebody else's computer.
- `docs/` is the website, one HTML file with no build step, plus the
  generated figures.

The two share no code and do not need to. A session is a plan, a start time and
the effort banked against it, and the phase is derived from those rather than
stored, so both sides compute the same answer from the same three values with
nothing flowing between them continuously. `desktop/focus/core/plan.py` is a
deliberate mirror of `android/.../core/FocusPlan.kt`, and a test pins the
numbers so the two cannot drift apart unnoticed.

## The PC side

Blocking on a PC is the other way round from the phone, in two respects.

**Sites are allowlisted, apps are blocklisted.** The web is unbounded, so the
only workable approach is to list what the current task needs and refuse the
rest. Desktop processes are the opposite: the set that must stay alive on a
Wayland desktop is large, not fully knowable in advance, and includes the
compositor, so an allowlist there would end the login session rather than a
distraction. `desktop/focus/core/allowlist.py` holds the first,
`desktop/focus/core/freezer.py` the second.

**A blocked app is frozen, not killed.** A frozen app keeps its memory, its
sockets and its window, so a chat sits mid conversation and resumes exactly
where it was when the break starts. Electron apps are the easy case, since a
whole process tree lives in one cgroup.

### Why apps are moved rather than frozen in place

systemd delegates everything from `user@<uid>.service` downwards to the logged
in user, so you own `cgroup.freeze` on your own app scopes and could thaw a
blocked app by hand, without sudo, in a single write. Read off this machine
rather than assumed: `cgroup.procs` is root owned at `/`, `/user.slice` and
`/user-1000.slice`, and user owned from `user@1000.service` down.

So a held app is moved into `/focus.slice/held`, which is root owned and never
delegated. Two separate kernel rules then stand in the way of freeing it:

- `cgroup.freeze` there is root owned, so it cannot be thawed by hand.
- Migrating a process out needs write access to the destination's
  `cgroup.procs` **and** to the `cgroup.procs` of the common ancestor of
  source and destination. For the holder and anything of yours that ancestor
  is the root cgroup, which is root owned. Writing a pid into a root owned
  `cgroup.procs` was measured here and fails with `EACCES`.

`focusctl verify-escape` runs both attempts as you, without sudo, and reports
whether either worked. It is the one check the whole design rests on.

Three consequences worth knowing. The holder is frozen while still empty and
only then are processes moved in, so each arrives already frozen with no
window in which it runs free. systemd garbage collects an app's scope the
moment its last process leaves, so there is nothing to put an app back into,
and a release thaws it where it is rather than moving it twice. And the
holder lives outside the daemon's own service cgroup on purpose, so stopping
the daemon never kills what it was holding.

A frozen app is still killable: `SIGKILL` terminates it at once, though it
stays a zombie until its parent reaps it and the parent is usually frozen
beside it. So a freeze cannot become a permanent hang, and thawing rather
than killing is the first thing to try if anything looks stuck.

### The daemon

Read the clock, ask what should be true, make it so, sleep. It caches nothing
between iterations, so there is no stale phase and no "am I holding" flag that
can disagree with the kernel, and a daemon that crashes mid session and comes
back computes the same answer as one that never stopped.

It now keeps one thing, and only one: the **effort clock**, in
`/var/lib/focus/effective.json`. Root owned and world readable for the same
reasons the session file is, written atomically, and the daemon is its only
writer. A focus phase advances by the work you did rather than by the time that
passed, and that figure is the integral of a signal nobody kept, so unlike
everything else here it cannot be derived and has to be written down. A clock
whose session does not match the running one is treated as no clock at all,
which is what stops a leftover file handing a fresh session a head start.

Everything on both devices now reads it, and what it credits is work. A span
advances it by the part of that span somebody witnessed you working, so a focus
phase nobody worked does not advance at all, and a block ends when the work is
done rather than when the clock says so. Breaks are left alone and run on the
ordinary clock. The arithmetic lives in `core/effort.py`, which is pure and
measures nothing: the daemon is handed spans and claims and believes neither
beyond what it can bound itself. A clock it cannot write is logged once and
carried past, because a daemon that exits over a file it only uses for
convenience is a daemon that has stopped holding your apps.

`Session.snapshot()` takes one argument now, the effort, where it used to take
two clocks. That is deliberate rather than tidiness: a caller that had not
been told about the effort clock would otherwise have gone on passing
timestamps and quietly advancing a session on its own, and instead it is a
TypeError. Switching it turned 195 tests red in one go, which is the right
number for a change to the fact everything rests on.

Three things the switch changed in passing, each small and each visible:

- **The daemon cannot sleep to a focus boundary any more**, because when that
  boundary arrives depends on work not yet done. It keeps the one second poll
  it already had for catching newly launched apps. A break still sleeps to its
  boundary, since a break runs on the ordinary clock.
- **The timer says "19:42 earliest" rather than "ends 19:42"**, and `focusctl
  status` says "work left" rather than "remaining". A figure that only falls
  while you type cannot promise a time.
- **An offered session with an ancient start time is accepted rather than
  refused.** It used to be a 410: a start that old meant the plan had run out.
  It cannot mean that now, because progress is the effort banked and an
  offered session has banked none. The start time is identity, not progress.

`core/supervisor.py` is that decision as a pure function, so a whole session is
walked in the tests in microseconds with the clock, the sleep and the cgroups
all injected. The loop sleeps until the next phase boundary rather than past
it, and polls once a second within a focus phase so an app launched mid phase
is caught rather than running until the next boundary.

Releasing is wired into three places, which is not belt and braces: a held app
cannot be rescued conveniently, so if the daemon goes away with apps held and
nothing thaws them, they stay held until a reboot destroys the cgroups. So
there is a `finally` in the loop, an `ExecStopPost` in the unit that runs even
after a `SIGKILL`, and a sweep at startup for anything an earlier run left
frozen.

The session lives in `/etc/focus/session.json`, root owned and world readable:
readable so `focusctl status` works without sudo, and root owned because the
user chose a session that needs sudo to stop, so the file saying one is running
must not be one they can delete. Writes are atomic, so a daemon killed mid
write cannot leave a session that decodes to something between two plans.

Starting a session while one is already running is refused, rather than
queued. Otherwise it would be a way to end a session early without sudo:
replace it with a plan whose first phase is a break.

#### What it says, and what it keeps quiet about

The daemon used to log every request it answered. The floating timer posted
today's figures every fifteen seconds then and a phone with the PC tab open
asked every ten, so that was four to ten lines a minute, for ever, every one
of them reporting that something routine had gone exactly as expected. The
timer reports every five seconds now, and the phone claims its effort on top
of that, so the same policy is worth more than it was.

The cost was not disk. It was that the journal stopped being readable. In one
boot, 9,495 of 14,165 lines were this. When the machine locked up hard, the
last fourteen lines before it died were fourteen successful POSTs: the one
place to look for the cause of a crash was full of our own noise, and five
separate hangs were indistinguishable from each other for that reason alone.

So `core/access.py` holds one rule. A line is worth writing when it tells you
something you did not already know:

- a request that failed, always, with the status and the path
- a device heard from for the first time, once per address per run
- an hour of routine traffic, as one summary line, so that silence is not
  mistaken for a daemon that has died
- anything else, nothing

`AccessLog` is immutable and returns the next log alongside the line, so a
caller cannot take one without the other and end up with counters that
disagree with what was printed. The server keeps the latest under the lock and
`log_message` is silent, because what is worth saying is decided from the
method, path and status as values rather than by formatting a line and parsing
it back. `log_error` is not silenced: it fires for requests that never reach
the handler at all, a malformed request line or an unsupported version, and
those are rare and always worth seeing.

An hour of the timer posting is now one line instead of 240, and
`test_server.py` holds that number over a real socket rather than trusting it.

### The window

One. There were two, and the second one is gone: a separate main window
showing the same countdown could disagree with the timer about it, and it was
always the one you had not opened. `focus` and `focus-overlay` are now two
names for the same program, because the autostart entry and a year of muscle
memory both use the second one and an alias costs four lines of shell.

It carries the countdown, play, stop, the history button, close, the session
bar, the block strip, and a strip for the day and for each task. A strip is
two rows:

```
DSA: segment trees and ra…           1 min / 6 h
 0.34% [=============================]  5 h 58 min left
```

The name shrinks and nothing else does; the whole name is on the tooltip. It
was one line once, `DSA: segment trees and range queries of 6 h, not re...`,
where the ellipsis ate the only part that changes.

It was three rows until recently, with the percentage remaining on the right
of the bar and the time remaining alone underneath. That is two facts in four
figures: `1 min / 6 h` and `0.34%` are one of them in two units, `99.66%` and
`5 h 58 min left` are the other. Five strips of three rows, stacked edge to
edge, read as one wall of numbers. The figure that went is the percentage
remaining, because the bar already draws it: the empty part of the trough is
99.66% of it. The minutes stayed, because minutes are what you act on and no
bar can show them. `BarRow.left_percent` is still there and the phone still
draws it, since the phone has the width for it.

The figures either side of the bar are fixed width columns, so every bar in
the window starts and ends in the same place whatever its figures say. Bars of
different lengths cannot be compared at a glance, which is the only thing a
column of bars is for.

Three groups, ruled off from each other with a hairline: this session, then
today, then the tasks today divides into. They answer different questions and
used to run together.

The percentages are derived from the fraction rather than stored beside it,
so they cannot disagree with the bar. Two decimals because one percent of a
six hour day is three and a half minutes, and a whole number would sit still
for minutes at a time and look stuck. An unreported figure shows `?` rather
than `0.00%`, since zero and unknown are different claims.

The day is drawn with the same strip as a task. It used to be a bare 2px bar
with no figures at all, which made the one bar that matters most the only one
you could not read: the task bars reset with the session and the day's does
not.

A third strip, **At the desk**, says how much of this session's focus time you
were really here for, against how much clock those focus blocks have taken.
That denominator comes from the effort clock, and it is the one figure here
nothing can derive: a focus phase now advances by exactly the work credited to
it, so comparing the effort against the plan's own idea of focus time spent
would be comparing it against itself and would read one hundred per cent for
every session for ever. "25 minutes of work, 48 minutes of clock" is the
reading the strip exists for. There is no such strip before any focus time has
gone by, because "0 of 0, 0%" is a fact about the session having just started
rather than a fact about you. Time the tracker could not see at all is named
separately, and only once it reaches a minute, below which it is the sampling
interval rather than you having left the room.

Under the clock, the session line says which phase, how much work the whole
plan has left, and the earliest wall clock time that can land on: `1 of 7 ·
1 h 54 min of work left · 08:22 earliest`. A duration answers how long and a
time answers when, and the second is the one you compare against the rest of
your day without doing arithmetic in your head. Both are amounts of work now,
so the time is a lower bound and is labelled as one: "ends 08:22", of a figure
that only falls while you type, would be the window making a promise the clock
cannot keep.

Below the bars, a line names what is actually being held. That was in the
tooltip only, which hid the answer to the question the whole project exists
to answer behind a hover. During a break it reads `Holding nothing`, because
during a break nothing is held.

Under the plan controls is one row per task for saying which one you are
on, each with its name and the hours the split gives it. They were numbered
buttons in a strip once, which fitted and could not be read: "On 1 2 3 None"
says nothing about what you are choosing between, and the names lived only in
the tooltips. A session will not start until one is picked, so the one
control that has to be understood could not stay a puzzle. Selecting is
there; adding is not. A task is a name and a list of sites, the sites are the
blocking rule, and editing them in a window 250 pixels wide would be worse
than editing the file, so the panel says where the file is instead of
pretending otherwise. The same rows are on the phone now, in the same order
and with the same words.

The card has a fixed width and padding inside its border. Both were bugs
first: margins push the card away from the window edge and do nothing for the
space between the border and the text, so every label sat hard against it,
and a wrapping label with no cap reports its whole string as its natural
width, which pushed the card wider than the window and spilled the note out
of the bottom. The settings are open by default and fold away with the
caret under the bars: how long you want to work for, the block length, a
preview of the plan, and the task picker. They used to be behind a cog, which
made choosing a task feel optional, and it is not. The fold is remembered
between runs. Nothing fades in on hover any more: the play button is the only
way to start a session, and a control you find by waving the pointer at it is
not a control.

It forces itself onto XWayland. Wayland deliberately gives applications no control over stacking, and the
protocol that would allow it, `wlr-layer-shell`, is a wlroots extension that
Mutter does not implement. An X11 client under XWayland can still set
`_NET_WM_STATE_ABOVE`, and Mutter honours it. That was checked on this machine
before any of it was written: the atom comes back in `_NET_WM_STATE`, and that
property is set by the window manager rather than the client, so its presence
means the request was accepted rather than merely made. It is a dock type
window, so it sits above normal windows, stays on every workspace, never
appears in the taskbar and reserves no screen space. Drag to move it, close it
with the x, and it remembers where you left it.

That choice also pins the toolkit to GTK3: GTK4 removed window stacking
entirely, so `set_keep_above` does not exist there.

It needs no privileges to show the timer. It reads
`/etc/focus/session.json`, which is world readable, and works out the phase
with the same pure code the daemon uses, so the two cannot disagree about how
long is left. Starting and stopping go through `pkexec`, which keeps the
password barrier the design depends on while moving it off the terminal.

### Saying how long you have

In the settings panel, the window asks how long you want to work for, as one
click:
1 hr, 2 hrs, 4 hrs, or a custom number of minutes. The shape of the session is worked out
from that, because nobody thinks in blocks and sets. They think "I have two
hours".

`core/target.py` searches every shape the settings allow and takes the nearest
total, leaving the durations alone: the length of a focus block is the thing
being asked for, and stretching it to twenty seven minutes so the arithmetic
lands on the hour would be solving a different problem. Ties break towards the
configured blocks per set, which earns its place at four hours, where eight
blocks straight through and two sets of four are both five minutes off and only
one of them gives you a long break in the middle.

The window says what it will actually run, and how far off the target it lands,
before you start it. `focusctl start --target 120` does the same from the
command line.

### Counting the time you actually worked

A session says you worked for 55 minutes. That is a promise the plan makes,
not a fact about you: the timer runs just as happily while you are in the
kitchen. So the floating timer also tracks whether you were there, and reports it on
the same window.

The rule is one sentence. You are working at an instant when your last key
press or mouse movement was less than fifteen seconds ago. Everything else
follows from that, and the threshold appears in exactly one place.

Fifteen rather than ten because it is also `QUIET_MS`, the silence after which
the timer says it is waiting on you. With ten, one pause had two numbers: the
dot went hollow at ten seconds and the line beneath it counted the silence
from fifteen, so nothing on screen agreed about when a pause had become an
absence.

Wayland is why this needs explaining. An ordinary application has no way to
watch input it did not receive, which is the right decision and is what makes
a global key logger impossible for a program like this one. There is no X11
escape either: XScreenSaver's idle counter only sees XWayland clients, so it
would sit at zero while you typed in anything native. The compositor does
know, though, and GNOME publishes it: `org.gnome.Mutter.IdleMonitor` on the
session bus returns milliseconds since the last input, over the whole desktop,
and needs no privileges and no device access. It is the same counter the lock
screen uses. The cost is that this part is GNOME specific, and on anything else
the tracker reports that there is no reading rather than recording zeroes.

`core/activity.py` holds the arithmetic, and the part worth reading is four
lines. Between two readings the idle time only ever grows or resets, so the
instants that counted can be worked out exactly rather than estimated: they
are the ones before `last input + threshold`, and the credit is a single clamp
of where that moment falls relative to the span. One keypress followed by
silence is therefore worth exactly one threshold, whether the readings come
every tenth of a second or every three seconds, and there is a test asserting
that at four different rates.

The same measurement now decides when a focus block ends. It used to score the
day and nothing else: a 25 minute block was over 25 minutes after it started
whether you worked for 25 of them or 5, so the hours were counted honestly and
the break was not earned. A focus phase now advances only while something is
witnessing work, which means a block has no guaranteed end time at all. Walk
away for an hour and it stays blocked for that hour, and the only thing that
ends an abandoned session is `focusctl stop`, which costs a password. Breaks
are deliberately left on the ordinary clock, so a break you walk away from is
a break you lose. What a reporter can and cannot buy is in "How the worked
minutes reach the phone".

The honest limit, which should not have to be discovered: whatever reports
your effort runs as you, so it can lie. What the design gives is a floor
rather than a guarantee. Every credit is clamped to a span the daemon timed on
its own monotonic clock, the clock only ever rises, and it starts at zero, so
the best a forged claim can do is the wall clock behaviour this app had before
any of this existed. Nothing can make a block end sooner than it used to. This
half is a commitment device, not a security boundary. The freezing is not in
that category and is untouched by any of it: that one is the kernel's.

Three numbers are kept rather than one, because they answer different
questions:

- **worked** is time your last input was recent enough to count.
- **watched** is time anything was looking at all.
- **focus elapsed** is how much wall clock the plan's focus blocks have
  taken, breaks excluded, so a long break cannot read as an hour of failure.
  The effort clock keeps it rather than the plan implying it, because a focus
  block no longer takes the time the plan says.

Watched exists so that "you were not at your desk" and "nothing was counting"
stay separate. A suspend, a closed timer or a starved process leaves a gap, and
a gap is not evidence either way, so it is reported as unwatched rather than
guessed at. Any span longer than thirty seconds is treated as one of those.

Exactly one process may add the time up, or the same second would be counted
twice, and nothing in the arithmetic could notice: both counters would be right
about the spans they saw. That process is the floating timer, which is
autostarted at login, already reads the session once a second, and is already
single instanced by a lock it claims before it draws anything. `focusctl
studied` only reads the file it keeps. A test asserts that structurally, by
reading the source of each program, so giving anything else a tracker of its
own fails the build. The separate main window that used to need watching for
this is gone, which is the strongest form of the rule.

The timer shows a filled dot while you are being counted and a hollow one once
you are not, which makes the one thing that is easy to get wrong about this,
whether a pause is counting, visible without hovering over anything. With no
session running it shows what the day has come to instead.

**And the countdown beside the dot is drawn, not banked.** The dot is this
machine's own measurement and has no lag at all. The countdown came from the
daemon's clock, and that clock is funded by a claim: the timer sends its
cumulative worked total every five seconds, and the daemon pays the backlog
down by at most the span it timed itself, once a second. Five seconds of work
arriving every five seconds is paid off at one second per second, so the debt
never shrinks while you are working. It is not a startup transient. Measured
on a live session: 33.3 seconds worked, 27.5 credited, and a screenshot of
the window reading 0:08 beside a countdown four seconds down.

That clamp in `creditable` is the forgery floor and is not negotiable, so the
fix is on the drawing side. `effort_to_draw` adds the debt back: the banked
figure, plus `worked - credited_total`, which is the part of this machine's
own measurement nobody has paid for yet. It is the same number the dot draws,
so the two halves of the window agree by construction.

It cannot be corrected downwards, which is the rule a drawn figure lives by.
As the daemon pays, the banked term rises and the unpaid term falls by the
same amount, so the sum stands still; and it stops the instant the ledger
stops crediting, because it is the ledger's own figure rather than a reading
of your hands. The baseline is `credited_total_ms` and not `effective_ms`,
because the two come apart across a break, where the clock moves on the
ordinary clock and nothing is credited.

The phone does the same job with different arithmetic, in `effortToDraw`. Its
ledger funds its own clock with no claim in between, so what it has to run
forward is the span since its last sample, read against its idle figure. Same
rule, same clamp, different debt.

The rule that makes it safe is the same on both devices: **the drawing is for
drawing**. Everything that decides reads the banked figure, because a drawn
one is ahead of what the daemon has agreed to and a block released on a
prediction is the one failure this project cannot have. The tracker is handed
the banked figure, the daemon never sees the drawn one at all, and a test
walks the sources to keep it that way. The clamp stops one millisecond short
of each phase boundary, so the window can never flip to a break while the
figure holding your apps still says focus.

The numbers live in `~/.local/state/focus/activity.json`, mode 0600, keyed by
the session's start on the wall clock. Not beside the session in `/etc/focus`,
which is root owned so that a session cannot be ended without a password:
none of that reasoning applies to a record of your own hours, and writing it
must never cost a password.

What it cannot do: reading a page of a book without touching anything is
scored as not working. That is a real limit of measuring attention through a
keyboard rather than something to be tuned away, and fifteen seconds is the
forgiving end of the range it is meant to sit in.

### The day's tasks, and how its hours divide

A day is a list of tasks in priority order, one number for how long you mean
to work in total, and whatever you have asked for by hand. Anything you have
not asked for is worked out from the first two.

Six hours over three tasks is three, two and one. The general rule is a
straight descent, so with `n` tasks the first gets `n` shares, the second
`n - 1`, down to one share for the last, out of `n(n + 1) / 2`:

| tasks | six hours split as |
| --- | --- |
| 1 | 6 |
| 2 | 4, 2 |
| 3 | 3, 2, 1 |
| 4 | 2.4, 1.8, 1.2, 0.6 |

A straight descent rather than anything cleverer because it is the only split
that can be explained in a sentence to the person it is rationing, and a split
nobody can predict is a split nobody will trust.

**A task may now ask for hours, and this file used to refuse exactly that.**
The old rule was that nothing stores "task two gets two hours", because the
total and the parts could then disagree with nothing able to notice. That was
right about the danger and wrong about the need: a day where every figure is
derived cannot be adjusted at all, and "two hours on the thing that matters"
is the first thing anyone wants to say.

What replaces the refusal is that nothing hands out more than there is. An ask
is not an allocation. The asks are granted in priority order out of one pool,
an ask that does not fit is cut to what is left rather than written down
whole, and the tasks that asked for nothing share the remainder by the descent
above. A day nobody has adjusted divides exactly as it always did, which the
original tests still assert unchanged. The parts can therefore still never
exceed the total, and that is checked by a sweep over totals and asks rather
than by an example.

Four commands change it, each printing what it did and then the day as it now
stands, because the point is seeing the consequence. Allotting five of six
hours to the first task is only a mistake once you can see that the third now
gets nothing.

```
focusctl total 5h             how long you mean to work today
focusctl add Reading 45m      one more task, lowest priority
focusctl allot 2 1h30         hours for one task, or 'auto' for a share
focusctl drop 3               remove one
```

A length is read the way it is printed: `90`, `90m`, `2h`, `1h30`, `1.5h` and
`2:30` all mean what they look like. The program printed `1 h 30 min` and for
a while would read back only `90`, which is obvious to whoever wrote it and
annoying to everybody else every day after.

Each corner case is a value rather than a surprise, because each one needs a
sentence:

| what happened | what it says |
| --- | --- |
| the asks fill the day and a task is still sharing | all of the day is allotted, so Job gets nothing: take time off another task to make room |
| the asks exceed the day | asked for 1 h more than the day holds, so the lower priorities were cut |
| every task asked, and they add up to less | 3 h of the day is unassigned |
| nothing asked for anything | every minute of the day is accounted for |

A task crowded out of the day gets no bar at all, on either device. It used to
draw `0s / 0s`, 0.00% done, 100.00% left and `0s left`, which reads as a task
you have not started yet; the truth is the opposite, that there was never
anything to start. The row says `no time in the day`, or `40 min, not in the
day` if you worked on it anyway, and the percentages are absent rather than
`?`, because `?` means a figure exists and nothing reported it. That beats
even the current task: if the thing you are working on has no time in the day,
that is the fact worth seeing, not the highlight.

Asking for nothing and not asking are different. A task with no figure takes a
share; a task set to zero is one you are keeping in the list with no time on
it today, and it is not reported as starved. Junk in the file reads as no ask
rather than as zero, so a typo costs a share of the day instead of silently
taking a task's time away. Refused outright, with a reason and a non-zero
exit: an empty name, a name already in the day in any case, a seventh task, an
unknown task, and an allocation that is not a number.

Two things on the laptop edit the day: `focusctl` and the floating timer's
own panel. The panel has the day's total, a quarter hour either way on each
task, a name field for one more, and a right click on a task to hand it back
to a share or remove it. Under the list is whatever the division came to,
live and in red when a task has been left with nothing, which is the point of
editing it there rather than in a terminal: in `focusctl` you read the warning
after typing the command, and in the window you watch the third task fall to
nothing as you press the button that does it.

Not the sites. A task is a name and a list of domains, the domains are the
blocking rule, and editing a list of urls in a window 344 pixels wide would be
worse than editing the file, so a task added in the window starts with none
and the window says so.

Both go through one writer, `tracking.save_day`, which reads the file, replaces
two keys and writes it atomically, so what an edit keeps has one answer rather
than two. The reader is keyed on the file's modification time, so an edit in
either one shows up in the other on the next tick with nothing told to anybody.

Where the figures are adjusted is the laptop, because that is where the file
is and the laptop is its only writer. The phone reads the asks off the wire
and divides the day by the same rule, so the bars agree on both devices;
adjusting them from the phone is not built yet, and it needs a route of its
own rather than a second writer of one file.

The parts add up exactly, by largest remainder rather than rounding. Rounding
would give the same answer today: that was checked over all 5586 legal
combinations rather than assumed, and the two agree everywhere. Largest
remainder is kept because it is exact by construction, so it survives a change
to the units or to the task limit, which the coincidence would not.

Every task's sites are allowed for the whole day, not just the one you are
meant to be on. Letting the app decide when you switch would make it wrong at
some point, and the first time it was wrong you would turn the whole thing
off. The allocations apply the pressure; the allowlist only keeps the
distractions out.

Time is attributed to the first task in priority order whose sites match the
page in front of you, which is also how overlaps are settled: a task holding
one Claude conversation keeps its own credit even when a lower priority task
claims all of `claude.ai`. A page that is nobody's task earns nothing, and the
browser's own pages, `about:blank` included, earn nothing either. They have to
stay open or the browser breaks, and they are not three hours of study.

The file that holds this is the one you already keep, `~/.config/focus/
allowlist.json`. It reads in either shape: the single task it has today, which
is taken as a day of one task, or a `tasks` list, highest priority first.
Both are accepted by the same reader rather than by a migration, because a
migration would have to rewrite a file you edit by hand, and the first time it
did that badly you would lose your allowlist.

The commands above do write it, which is the one thing that reader was built
to avoid, so they do it the careful way: read the file, replace two keys,
write it back atomically at 0600. Every other key survives, the freeze list
and the mirror map included, and so does a key this program has never heard
of. Editing the single task shape writes the list form, which is the migration
that file was always going to need, and its sites come with it. A refusal
leaves the bytes untouched. All of that is tested, because the failure it
guards against is somebody losing an allowlist they wrote by hand.

```json
{
  "daily_minutes": 360,
  "tasks": [
    {"name": "Fullstack interview prep",
     "sites": {"urls": ["https://claude.ai/chat/<id>"], "domains": ["leetcode.com"]}},
    {"name": "Javascript fullstack beginners guide",
     "sites": {"urls": ["https://claude.ai/chat/<id>"], "domains": ["developer.mozilla.org"]}},
    {"name": "Reference", "sites": {"domains": ["stackoverflow.com", "github.com"]}}
  ],
  "freeze": ["discord", "telegram-desktop", "slack", "vlc"]
}
```

`focusctl tasks` prints the split, and starting a session builds its allowlist
from the union of every task.

#### Where the per task time comes from

Nothing on this desktop can tell you which tab is in front of you except the
browser. That was checked rather than assumed, and both cheaper paths are
closed on purpose:

| asked | answer |
| --- | --- |
| `org.gnome.Mutter.IdleMonitor` | works, but only says *whether* you are there |
| `org.gnome.Shell.Introspect.GetWindows` | `AccessDenied`, not allowed to ordinary apps |
| XScreenSaver idle | sees XWayland clients only, so reads zero in native apps |

So the browser publishes it. The extension reports the active tab to the
daemon, the daemon writes it to `/run/focus/active.json`, and the floating
timer reads that file alongside your task list. On tmpfs, because what is on
screen now has no meaning after a reboot and should not survive one.

A published tab is believed for fifteen seconds. Past that it reads as
unknown rather than as still being on that page, so a browser that was closed
stops attribution instead of quietly crediting the last thing it saw for the
rest of the afternoon.

There are four ways to end up not knowing which task a second belongs to: no
tasks configured, nothing published, a reading too old to believe, and a page
on nobody's list. All four give the same answer, and it is not a guess. The
time still counts as worked, because you were at the desk, and it is recorded
as **worked, task unknown**. Guessing a task there is the one failure that
would make every bar untrustworthy.

Per task figures can never add up to more than the time worked, and that is
structural rather than checked: the only way to add task time is the same call
that adds to the total, so no sequence of operations can write down a record
where the parts exceed the whole. A stored row that claims otherwise is
dropped to unattributed rather than scaled, because there is no honest way to
tell which of the two numbers is the wrong one.

#### One window

The floating timer is the whole app. It carries play, stop, close, the
countdown, the block strip and the bars, with the settings folded into the
same window rather than opening another.

Two windows showing the same countdown could disagree about it, and one of
them was always the one you had not opened. There is only one now, so there is
nothing to keep in step. It also means the controls are visible without
hovering: they used to fade in on hover, which suited a readout and not an
app, since the play button is the only way to start anything.

#### The bars

The window draws the day's bar and one per task, in priority order, always
visible. They are not folded away on purpose: the thing worth seeing at a
glance is which task is starving, and a figure you must open something to
read is a figure you will not look at. The thin bar at the top is how far
through the whole plan you are, breaks included; the day's total is the only
figure here that does not reset when a session ends.

#### One blocklist, named twice

A desktop blocks processes and a phone blocks packages, and the two have
nothing in common as strings: Linux sees `discord`, Android sees
`com.discord`. Without a translation between them the two devices enforce
two different lists, which is the thing this project is against. You block
Slack on the laptop, pick up the phone, and Slack opens.

So the freeze list travels with the session, in the PC's names, and
`core/AppMatching.kt` translates it on the phone. The phone blocks the union
of what you picked there and what the PC is holding: a union rather than a
replacement, because a phone has distractions a laptop does not, and
adopting a session should add to your list rather than throw it away. Rows
the PC is holding show as held and cannot be switched off there, since the
session says they are blocked and the next read would turn them back on.

The map is small and deliberately not clever. Guessing from the name would
be worse than useless: a wrong guess either fails to block something you
asked for, or blocks something you did not, and `telegram-desktop` and
`org.telegram.messenger` share no substring. What is handled is the four
spellings that actually turn up in a freeze list, which are `discord`,
`Discord`, `discord-desktop`, and the reverse domain name a flatpak or snap
uses. A program with no phone app is dropped rather than guessed at, and
the screen says which ones those were.

The list is dropped when the session ends. Keeping it would have a session
started on the phone tomorrow, with the laptop shut, enforcing whatever the
laptop held last week.

A phone offering a session now sends the PC's own names back rather than its
package names. That was quietly useless before: the desktop freezer matches
process names, nothing on Linux is called `com.discord`, so a session
started from the phone held nothing at all on the laptop.

#### The plan as blocks

One bar creeping across a window says almost nothing about a two hour
session. Four blocks with three breaks between them is what the plan actually
is, so that is what is drawn: a row of boxes, each as wide as its own
minutes, finished ones filled in the phase colour, the one you are in ringed
and filling, the rest barely there. Under it, the only line in this app whose
job is to feel good: `Block 3 of 4 · 2 done`.

Breaks are not counted in that figure. Nobody is proud of having had a break,
and a number that went up for resting would cheapen the one that goes up for
working.

The boxes are drawn with cairo rather than assembled from widgets. Seven
progress bars in a box each bring their own padding and minimum size, and
getting a five minute break to render as a sliver beside a twenty five minute
block is a thing you can only ask for in pixels. What to draw is still
`core/display.py`, which is pure and tested; the window only paints it.

The widths are part of that. They were four lines inside the draw handler,
where the only way to check them was to look at the window, and the phone was
about to get a second copy of the same judgement written by hand. They are
`segment_widths` now, and the judgement itself is worth stating: the boxes are
proportional, then floored at five pixels so a five minute break is still a
box, then the overshoot that floor created is taken off whatever is widest.
Scaling everything back down instead would undo the floor that was just
applied, which is the obvious implementation and is wrong.

A row too narrow to pay for its own minimums overflows rather than
disappearing. A clipped row still reads as a count, and an empty one does
not.

#### A session will not start without a task

There are three states, not two: nothing chosen, chosen to be nothing, and a
task. They used to be the same thing on disk, the file's absence, and they
are opposite answers to whether a session may start.

A session with no task attached counts hours against nothing, so the bars
meant to say whether the day went where you intended stay empty and the app
quietly becomes a clock. So play is refused until something is picked, with
the reason beside the button rather than only in its tooltip, and `focusctl
start` refuses the same way before it even asks for root.

Choosing None is allowed and is a different act from not choosing: you said
it. Yesterday's choice expires at midnight, None included, because the point
of requiring one is that you decide what today is for. A choice naming a task
that has since left the config reads as nothing chosen, because the safe
failure is being asked again and the unsafe one is crediting hours to a task
the day no longer holds.

A day with no tasks configured at all may always start. There is nothing to
choose, and refusing would leave the app unusable for anyone who has not
written a config yet.

The day bar and the task bars deliberately measure different things, and that
is why they can disagree. The day bar counts every minute you worked, because
the question it answers is whether you have done your six hours and time at
the desk on something unrecognised was still time at the desk. The task bars
count only minutes a task claimed. Six on the day bar against four across the
tasks means two hours went somewhere nothing recognised, and the window says
so in a line under them rather than leaving you to subtract.

One task is marked as the one to be on: the one furthest behind **its own**
share rather than the one with the most minutes left. Twenty minutes short of
a one hour task is further behind than twenty minutes short of a three hour
one, and the point is to finish the day evenly.

An unreported figure is drawn washed out and reads `not reported`, never as a
plain zero. Those are different claims: zero says you did none of it, and
unreported says nothing told the tracker which tab you were on. A bar that
could not tell them apart would make the honest state look like the broken
one, which is the single most useful thing these bars can do while the
publisher does not exist.

#### Saying which task you are on

```bash
focusctl on          # which tasks there are, and which one is current
focusctl on 2        # by position, as numbered on screen
focusctl on guide    # or by name
focusctl on none     # a session that counts time and claims it for nothing
focusctl on clear    # back to nothing chosen, which will not start
```

This is the primary mechanism, not a fallback, and the reason is the table
above plus one more row: the Claude desktop app runs with
`--ozone-platform=wayland`, so it is a native Wayland client. X11 reports
`_NET_ACTIVE_WINDOW` as `0x0` under Wayland and the only X11 client on the
machine is this project's own timer. **Nothing can see inside another
application**, so for anything that is not a browser tab, you saying so is the
only honest source.

A published browser tab wins while it is fresh, because it is direct evidence
of the page in front of you and the browser only publishes while it has focus.
Your choice is the base under that, covering every other application. A fresh
tab that matches no task credits nothing, not even to your choice: you are
demonstrably looking at the browser, and if that page is on no list then what
you selected earlier is not what you are doing now.

A choice survives a session ending, a break and a walk to the kitchen, but not
the day boundary. Yesterday's choice is not evidence about today, and silently
crediting this morning to it is the kind of quiet wrong number that makes a
tracker worth ignoring. A choice naming a task you have since removed is
ignored for the same reason.

The current task's bar is drawn blue and says `now`, which beats both `done`
and the suggestion. What is actually happening is more use than what was
planned, and it is how you catch having left the selector on the wrong task.
The choice is kept in `~/.local/state/focus/current.json`, mode 0600, beside
your hours.

**What is not built yet.** The browser half of attribution: the daemon has no
endpoint for the extension to report to, and the extension has neither the
`tabs` permission nor the code to report. Everything works without it through
the selector above; what it adds is not having to touch the selector while you
are in Chrome. After that, the phone.

### The last few weeks

The timer says what is happening now. The history says what the last few weeks
looked like, which is a different question and does not belong in a window
that has to stay out of the way. So it is behind a button: `▥` on the
timer's control row, and **More details** on the phone's Timer tab. The laptop
opens a window, the phone opens a screen; a second click on the laptop
presents the window that is already open rather than building a second one
drawing the same chart.

One bar a day, coloured by how the day went against the daily goal:

| colour | what it means | where the line is |
| --- | --- | --- |
| green | the goal was met | `daily_minutes`, 6 h by default |
| orange | at least half of it | half the goal, so 3 h against a 6 h day |
| red | less than half, zero included | below half |

Three hours is not a thing anywhere in the code. It is half the goal, so a
goal moved to four hours moves the orange line to two, and a three hour day
that was green yesterday is orange today for the reason you changed. A day you
did not work is a red bar of zero height, not a gap: a chart that silently
skips empty days draws a fortnight as a tidy run of greens.

The dotted line across the chart is the goal. It is drawn last, over the bars,
because it is the thing being compared against and a bar on top of it hides
exactly the comparison.

**Behind each bar, in grey, is how long you sat there.** The solid bar is
`worked_ms`, the part of the block your hands were moving. The backdrop is
`watched_ms`, the part something was actually looking, and the grey showing
above the colour is the difference: time inside a focus block, at the desk,
not working. A bar drawn from worked alone says you did three hours and will
not say whether that took three hours or nine, which is the question "am I
being effective" actually asks. Both numbers were already measured, stored and
sent to the phone every minute; for a while only the first was drawn.

Grey rather than a paler green, because it is not a weaker version of having
met the goal, it is a different fact. A day watched with nothing done is a
full grey column with no colour at the bottom, and a day nobody watched is no
bar at all: those are different claims and they look different.

The gap is clamped at zero per day rather than in total. Worked cannot exceed
watched by arithmetic, but the two survive a file and a wire, and one day
arriving wrong would otherwise pay for another day's idling.

**The bars are not capped at the goal.** How tall a bar is comes from
`History.scale_ms`, which is the largest of the goal, the best worked day and
the busiest watched day, plus a tenth of headroom. Share is worked over goal
and caps at one, and drawing from that made an eight hour day and a six hour
one the same height, which turned the target into decoration. The busiest
watched day is in there because the backdrop shares the scale, and a backdrop
taller than the ceiling is clipped flat, which reads as a short day rather
than a long one. Both were found by rendering it, which is what rendering is
for.

A day with any work at all is at least two pixels tall. Twenty minutes against
a six hour goal is under one pixel, and drawing it as nothing says you did not
work, which is not the same thing.

Beside the chart, six figures: the best day, the average a day and a week,
how often the goal was met, the streak, this week against last, and how much
of the sitting was work. The week line says "up 2 h 10 min" rather than
"-2h 10m", because a bare signed number beside a figure reads as the figure
being negative about a third of the time. The effort line says
"58% effective · 2 h 50 min idle in focus blocks", and the qualifier is load
bearing: watched time is only ever credited inside a focus phase, so that is
not a claim about the hours of your day, it is a claim about the hours you
told the timer you were working. A window nothing watched says "Nothing
watched yet" rather than 0%, because a tracker that was never running is not
evidence that you sat still.
A streak counts days that met the goal, back from the newest, and skips today
when today has not met it yet: a chart opened at nine in the morning that said
your eleven day streak was over would be wrong about the one thing it is for.

Seven days or thirty, switched on the window itself. The laptop labels every
bar, a weekday for a week and a date for a month. The phone labels every bar
for a week and three for a month, because thirty labels across a phone is
about eleven dp each, which is not a label.

**Both devices draw the same chart from the same arithmetic.**
`core/history.py` and `core/History.kt` are the same functions twice, pinned
against each other by `android/app/src/test/resources/history.json`, which
`tools/write_history.py` generates from the Python: twenty-seven cases, every
bar's state, height, share and backdrop, every figure, and every sentence.
Day boundaries are passed in rather than computed, so the fixture is true in
IST and in CI in UTC. Moving `PARTIAL_SHARE` on one side turns the other side
red.

Six of those cases state watching separately from working, and they had to be
added for the backdrop. The original scenarios all watch a minute more than
they work, which proves the two numbers are carried separately and nothing
else: every one of them is 99% effective, so not one would notice a chart
that drew the backdrop from the wrong figure.

Nothing about the drawing is tested, and deliberately. Asserting the colour of
a pixel is a test of cairo rather than of this project, and the two decisions
that could make a bar wrong, its height and its colour, are both answered in
core and tested there against the other device. What is left is geometry,
which genuinely needs eyes.

#### How the chart reaches the phone

`POST /history` on loopback, every minute, from the same floating timer that
already posts the figures. A path of its own rather than a field on
`/progress`, because the phone polls `/session` every five seconds to follow
the laptop's tabs and thirty days of totals have no business on that poll.
Once a minute rather than four times a second: it changes once a day, and the
daemon holds one for ten minutes, so that is ten sends of headroom for
something that would still be right if it arrived an hour late.

Day totals cross the wire, not the records they came from. The records are
sessions, there can be two hundred of them, and the chart draws at most thirty
bars. The goal travels with them, so the phone cannot draw bars against a goal
read at a different moment than the bars themselves.

Freshness works the way `/progress` does and for the same reasons. The sender
puts no timestamp in the payload; the daemon stamps arrival, so a timer with a
wrong clock cannot make its chart look permanently fresh. `GET /history`
answers 404 rather than handing over a stale one, and the phone stamps its own
arrival time rather than trusting the laptop's clock.

When the laptop does not answer, the phone draws its own records instead, and
says which it drew. The two are different numbers: the laptop measures the
hours at the desk, the phone measures the phone. A chart that goes blank the
moment the laptop sleeps is a chart you stop opening, and one that quietly
swapped the two numbers without saying so would be worse than blank.

The ask is raced over every address like everything else, because the chart is
the one thing you might open with the laptop asleep and the cable in.
`raceToAnswer` is the same race `raceToReach` uses, generalised over what
counts as an answer: a report or null here, an `ApiResult` there. Two copies of
the cancellation would have been two chances to get it wrong.

### In the app drawer

One entry, `Focus`, and it opens the timer, because the timer is the app. The
icon is a drawn timer ring, `focus.svg` in the hicolor theme, which renders
from 16 pixels up.

A rough edge worth naming: the timer is also autostarted at login, so clicking
the drawer entry while it is already running does nothing visible. The second
launch sees the lock and exits quietly, which is right, but the honest fix is
for it to raise the window that is already there, and that needs the lock to
carry a message rather than just exist. Not built.

It is coloured by what is happening: amber while focus runs, green during a break, neutral when idle. The whole card takes the hue, a tinted gradient, a coloured border and a soft glow of the same colour, with the digits brightest, so it reads from across the room rather than needing to be looked at. Tinting only the progress bar, which is what it did before, left a 3px line as the only difference between holding your apps and not.

Play, stop and close sit under the clock, always visible and always usable.
They used to fade in on hover, with their sensitivity tied to the pointer,
which suited a window that was only a readout; it does not suit the only way
to start a session, and tying sensitivity to the pointer meant they went dead
the moment the mouse left the window. The row is still always allocated, so
nothing resizes under your hand as you reach for it.

Start and stop both go through `pkexec`, so both cost a password. That is the
point rather than an inconvenience.

**There is no pause, deliberately.** A pause reachable from a hover button
without a password is a way to end a focus phase without one, which is the
single thing this project exists to prevent. A test asserts its absence, so if
it ever arrives it arrives on purpose.

Because the play button lives on the timer, the timer no longer hides itself
when nothing is running: it stays on screen showing Ready. A button on a
hidden window cannot be pressed.

The way out is a close button in the top right corner, where every other
window on the desktop keeps one. It used to stand beside play and stop, which
made it read as a third thing you do to the session rather than as the way
out, and before that there was no button at all: a right click, which is a
gesture nothing on screen mentions, and a window whose only way out is a
gesture is a window people close by killing the process. The icon is the
desktop's own `window-close-symbolic` rather than a cross typed as text,
because a character sits on the text baseline and takes the font's weight,
and that is the detail that stops it looking like a close button. A spacer
the width of the button balances the title, which is what a titlebar does.

Only one timer can run at a time, enforced by the timer itself rather than
by whatever launched it: the button, the drawer entry's right click action,
the autostart file and the command line all end up in the same `main()`, which
claims an abstract Unix socket before building a window. An abstract socket
rather than a lock file because the name lives in the kernel's socket
namespace and is released the moment the process dies, however it dies, with
nothing to clean up and no stale pid to second guess.

That is not hypothetical tidiness. Clicking the button three times produced
three always on top windows, each polling four times a second, which made the
desktop unusable.

The timer is also autostarted at login, hidden. It shows nothing at all while
no session is running, so that costs an idle process rather than something on
screen, and it means the timer appears by itself when a session starts instead
of being launched by hand every time. It reads the session once a second while
hidden and four times a second while there is a countdown to keep smooth,
which measured 0.9% of one core while visible.

One thing worth knowing if you ever edit the icon: gdk-pixbuf works out the
file format from the first bytes, so a long comment above the `<svg>` tag makes
the file unrecognisable as an image while remaining perfectly valid XML. The
comment lives inside the root element for that reason, and a test asserts the
opening tag stays near the start.

### One session on two devices

The daemon serves a small HTTP API on the local network, port 46337, and
advertises itself over mDNS as `_focus._tcp` so the phone can find it without
being told an address. `focusctl pair` prints everything the phone needs: the
service name, the port, this machine's addresses, the token, and a `curl`
command to check it.

Sync sends a session once rather than a stream of state, because the phase is
derived rather than stored. That used to be two facts, the plan and when it
started. It is three now, with the effort banked, because the third cannot be
worked out from the other two, and a phone adopting a session has to adopt the
effort with it or it restarts the plan from zero. Only the wall clock crosses
the wire: boot time is local and unrelated between devices, so the receiver
rebuilds its own with `adopt()` and stays tamper resistant on its own terms.

**The wire has a version, and it went to 2 with the effort clock.** No route
changed and no field was added for the phone to ignore politely. `remaining_ms`
kept its name and changed what it counts, from time remaining to effort
remaining, so a build of the app that read it as time would unblock apps early
against a current daemon, which is the one failure this project cannot
tolerate. Making the field optional would have been the graceful choice and
would have shipped exactly that bug. So the number is checked, a mismatch is
refused outright, and the two halves have to be installed together: the APK
and `desktop/packaging/install.sh` in the same sitting. Until they are, each
device enforces its own copy, which is the safe direction and looks like a
phone that will not pair.

Three things about the API are deliberate.

**Reading needs the token**, even though the same session file is world
readable on the PC. On the machine, the reader is already whoever owns the
session. Over a network it is whoever is on the wifi, and the session names
what you are working on.

**DELETE ends a session, and for a long time it deliberately did not
exist.** Ending early was meant to stay expensive, which on the PC means
sudo, and a phone on the same wifi was not going to be the way around it.

What that cost was a phone whose End session button could not work: it ended
the phone's own copy, the PC never heard about it, and ten seconds later the
phone found the session still running there and adopted it straight back. A
button that undoes itself is worse than either answer, and the two devices
are meant to be one session, so the verb exists now. `PUT` and `PATCH` still
answer 405.

It buys parity rather than an open door. Ending still needs the token, from
loopback as much as from the wifi, and the token is root owned here, so
nothing running as you on this machine can end a session without sudo any
more than before. The cost is worth saying plainly: a paired phone is a
second stop button, and there is no password on it.

**Authentication happens before routing.** With routing first, an
unauthenticated caller maps which paths exist by watching 404 against 401, so
everything except `/health` answers 401 instead.

Starting a session while one runs is refused with 409, the same as the command
line, since replacing it with a plan whose first phase is a break would end it
early without the password.

It is plain HTTP, and that is a real limitation rather than an oversight. The
token travels in a header, so anyone watching your wifi could capture it, and
with it they can both start a session and end one. Ending used to be
impossible over the network, which made the weak transport cheap; now that a
paired phone can stop a session, a captured token is worth more than it was.
Signing each request would be better and is not done.

#### The phone's half

A PC tab pairs with the machine and agrees on one session. The phone is the
side that asks, because only the PC can be reached over the network: it reads
the PC's session and either adopts it or offers its own.

Nothing polls, and adopting or offering is always a button. A session
appearing on your phone unannounced is the kind of surprise that gets an app
uninstalled.

`core/Sync.kt` holds every decision as a pure function, so the awkward cases
are tested rather than discovered on a train: a PC mid break, a session that
has finished but not been cleared, both devices running different sessions,
and a PC that cannot be reached. The last of those is not a conflict and not a
reason to change anything, since a phone with no wifi still enforces its own
session.

What the PC is doing is a `RemoteState`, not a nullable session, and that is
worth knowing because the same mistake has been made three times here. A null
had to mean both "the PC has no session" and "the PC could not be reached",
which lead to opposite behaviour: the first is a reason to offer this phone's
session, the second a reason to change nothing. It cost the block screen two
failed attempts, `ApiResult` was added to prevent it at the HTTP layer, and it
then reappeared one layer up and reported a request that returned 200 as a
failure. A type is the only version of this that stays fixed.

Two things about Android 17 were established on the device rather than
assumed. `ACCESS_LOCAL_NETWORK` exists in API 37 and `dumpsys` reports
`prot=dangerous`, so it needs a runtime grant; without it the phone enforces
its own sessions exactly as before and simply cannot see the PC's. And both
`NsdManager` resolve paths exist, so discovery uses
`registerServiceInfoCallback` where available and the deprecated
`resolveService` below API 34.

A pushed session carries the time it began. The PC used to stamp an arriving
session with its own clock, and the few seconds it takes to reach the PC were
enough to see it: the plan started again from zero, the phone adopted the PC's
newer start time to get out of the conflict that created, and a session you
had already begun restarted in front of you. `offered_start` in
`desktop/focus/core/plan.py` says what is trusted, and only two things are
not. A start in the future becomes now, because a focus phase that ends early
is the one failure this project cannot tolerate. Anything that is not a usable
number becomes now, which is also what an older build sending no start time
gets, so a phone that has not been updated still works.

A push still ends by adopting what the PC returns, for that second case alone.
That is also why sessions are compared for equality with no tolerance: the
start time travels as a number and is stored verbatim, so two devices sharing
a session hold identical values however far apart their clocks are.

Honouring the caller's time makes one new state possible: an offer whose plan
has already run out, which can only happen after a long gap between the two
devices. It answers 410 rather than saving it, since a finished session on
disk has the daemon hold nothing, log a session and clear it again on its next
tick. Whether it has finished is the same snapshot test used everywhere else
for whether a session is running, so there is one rule about that and not two.

## The browser half

The `freeze` list holds apps; `sites` holds what the browser may open, and
this is the half that enforces it. Until now `sites` was stored and ignored.

It uses `declarativeNetRequest` rather than watching navigations and
redirecting them, so the rules are enforced in the network stack: there is no
window in which a blocked page has already started loading, and nothing to
race. One catch-all rule redirects every top level navigation to an
explanation page, and higher priority allow rules let the session's own sites
through. Only `main_frame` is touched, so an allowed page can still load its
own scripts and images from a CDN.

**The redirect is what costs a permission.** `declarativeNetRequest` covers
allow and block rules implicitly, and nothing else: a redirect rule applies
only on hosts the extension has access to, so blocking every site by sending
it to an explanation means asking for `<all_urls>`. Without that entry Chrome
accepts the catch-all, lists it, and never matches it, which is exactly how
this extension spent its first weeks blocking nothing at all while looking
installed and correct. The alternative is a `block` action, which needs no
access and shows Chrome's own error page: no task name, no reason, and no way
back. Two tests hold the pair together, one pinning the catch-all as a
redirect and one asking the manifest for whatever access the rules it emits
turn out to need.

**It fails open.** A break, no session, an unreachable daemon, or a reply this
build cannot parse all produce no rules at all. A blocker stuck on is worse
than one stuck off, because the person it traps cannot work and cannot easily
discover why.

**It never computes a phase.** It asks the daemon, is told which phase is
running and how long is left, and schedules its next ask just past the
boundary. The phase arithmetic already exists twice, on the PC and the phone,
kept in step by a test that pins the same numbers on both. A third copy with
nothing checking it would eventually disagree with the other two.

**It always allows loopback**, whatever the allowlist says. An extension's
requests are subject to its own rules, so without that exemption the catch-all
would block the polling that reports the session has ended, and the block
would outlive the focus phase with nothing left running to notice.

**And `claude.ai`**, for a different reason: it is where the work happens, so
blocking it blocks the day. A task still names the one conversation it is
worked in. That is not a contradiction, it is the point at which two
questions came apart: naming the conversation is how the hours are attributed
to a task, and the always-allowed list is about what is reachable. One answer
for both meant unlocking the workbench several times an hour.

### One window Claude may use

Claude in Chrome drives the same browser you do, so its navigations hit the
catch-all like anything else. Since Chrome 134 that is deliberate on Chrome's
part: declarativeNetRequest rules apply to main frame requests started by
extensions, including rules belonging to a different extension. There is no
"this came from Claude" signal to key on, and asking for one would mean going
back to watching navigations, which is the race this half was built to avoid.

So the exemption is granted rather than detected, and it is a whole window,
because Claude opens, switches and closes tabs and a one tab grant would
break on its second page.

- The popup mints a key, remembers it beside the window id in
  `chrome.storage.session`, and posts the key to `POST /unlock`.
- The daemon holds that in memory for a minute and grants nothing. The
  floating timer shows it; approving runs `pkexec focusctl unlock <key>`,
  which writes `/etc/focus/unlock.json` as root.
- The extension sees its own key come back on the next poll and adds one
  **session** rule allowing the tabs in that window, rebuilt whenever tabs
  open, close or move between windows.
- `POST /lock` clears the file for anyone who asks on loopback, with no
  token and no password. Making the blocking stricter is always allowed.

**A key, not a window id.** Chrome reuses window ids, so a stored id would
eventually unlock a window nobody asked about. The key lives in session
storage, which is cleared when the browser shuts down, so a restart leaves a
grant matching nothing and everything is blocked again with nothing having to
notice.

**The block is a dynamic rule and the exemption is a session rule.** A
`tabIds` condition is only valid in a session rule, and session rules are
cleared on browser shutdown and on an extension update. Putting them this way
round means that if the two sets ever come apart it is the exemption that is
lost. The other way round, a browser restart would be a hole.

It is friction rather than enforcement, and the README says so: you can type
in the unlocked window yourself, and you can ask Claude to open something you
would rather it did not. What it buys is that distraction costs a deliberate
act. What keeps it honest is that it is one window, badged in the browser,
named in the timer until it is locked, and that everything opened in it is
already published over `/tabs`.

Reading the session needs no token, because the daemon exempts loopback reads:
`/etc/focus/session.json` is world readable, so anything on the machine can
already see the session, and a token there would protect nothing while putting
the extension through a pairing step. Writing still needs the token
everywhere, since nothing local can write that file.

```
cd extension
npm test          # or: node --test tests/*.test.js
```

### Installing it

The package is copied to `/opt/focus` rather than run from this checkout, and
that is a security decision. A root service that executes code from a
directory its own user can write to is a root service that user can rewrite,
and rewriting the daemon is a way to stop the daemon.

```
DESTDIR=/tmp/staged desktop/packaging/install.sh   # try it with no root at all
sudo desktop/packaging/install.sh                  # installs, enables nothing
sudo systemctl enable --now focus-daemon
sudo focusctl selftest                             # prove the whole mechanism
sudo focusctl start --focus 25
focusctl status
sudo focusctl stop                                 # ending early on this machine
sudo desktop/packaging/install.sh --uninstall
```

`focusctl selftest` is the one worth running after any change to the freezing
or holding code. It starts its own process to freeze, so it needs no app open,
creates a holder, moves the process in, and then attempts both escapes **as
the invoking user** rather than describing them: thawing the holder by hand,
and migrating the held process out into a cgroup the user owns. Both must
fail. It refuses to run while a session is live, because thawing a holder to
prove thawing works would release the apps that session is holding, and it
uses its own holder so that cannot happen even if the refusal is ever wrong.

Privilege is dropped by forking and calling setuid rather than shelling out
through sudo, so the result cannot depend on how sudo happens to be configured
on the machine being tested.

`DESTDIR` stages the whole thing somewhere else, as you, with nothing touched
outside that directory. That is not a courtesy to packagers: it is how
`tests/test_install.py` checks the installer, so the version anyone runs as
root over their real `/opt` and `/etc` has already been run in the suite. It
checks the things that would actually hurt, including a source file missing
from the package, a `__pycache__` being copied in, a wrapper baking in the
staging path rather than the runtime one, and anything landing writable by the
user it is meant to be protected from.

The entry points run `python3 -I`, so the interpreter ignores `PYTHONPATH` and
the user's site-packages and cannot be pointed at other code. That flag also
means `PYTHONPATH` cannot be used to tell it where the package is, which was
checked rather than assumed, so the one root owned directory is inserted
explicitly instead.

The allowlist you prepare lives in `~/.config/focus/allowlist.json` and is read
once, when a session starts, then stored inside the session. Editing it mid
session does nothing, by design.

### The tabs on the laptop, on the phone

The ask was: open Claude and an interview tab on the laptop, and have them
open on the phone too. The second half of that sentence turned out not to be
ours to give, and it is worth being plain about why rather than quietly
shipping something smaller.

Android has restricted background activity starts since Android 10. The
documented exemptions are a visible window, being the current IME, an activity
started from a PendingIntent the system sent, `SYSTEM_ALERT_WINDOW`,
`START_ACTIVITIES_FROM_BACKGROUND`, being bound by a service with that
permission, the launcher, and core parts of the OS. **A foreground service is
not among them.** So a phone in your pocket cannot be made to open a page
because a laptop opened one, and the route that is allowed is a tap.

So the phone holds the list and opens one when you ask. That is a tap instead
of nothing, and it is also the version that does not hijack your phone every
time a tab opens on the laptop, which for an app about focus would be an odd
thing to build.

The path is extension to daemon to phone. The extension collects on every tab
event, publishes to `POST /tabs` on loopback, the daemon holds the latest set
in memory, and it travels on `GET /session` beside everything else. Four
decisions are worth naming:

- **Nothing is written to disk.** The daemon keeps the set in memory beside
  the progress report, for the same reason: a root owned file listing
  everything open in your browser is not a thing this project will create.
- **Only http and https cross.** `chrome://`, `file://` and extension pages
  are either useless on a phone or a local path worth not sending. That is
  refused three times, in the extension, in the daemon and on the phone, and
  the three are not redundant: the first stops a url leaving the browser, the
  second does not trust a sender, the third does not trust what came off a
  socket. A phone that opens whatever it is handed can be made to open
  anything.
- **The tabs travel with no session running.** `parseSessionPayload` gives up
  when nothing is running, which is exactly when these matter most, so they
  are read separately from the same body rather than folded into the session.
- **A shut browser has no open tabs.** The set goes stale two minutes after
  the extension last spoke, and a stale set is offered as nothing rather than
  as the last thing known.

The phone asks the laptop every ten seconds while the app is in front of you,
on whichever tab, and has done since the bars moved to the Timer tab. What it
did not do was ask on the *first* of those ten seconds. The pairing arrives on
a flow collected in the view model's init, so for the first moments after
launch the copy in the UI state is the default `Pairing()`, which reads as
unpaired; the first ask lost that race every time and was thrown away, leaving
the screen ten seconds behind on every launch. The decisions now read the
store, which suspends until it knows, and `PcUiState.pairing` is nullable so
that "not read yet" is a third state a reader has to think about rather than
one that quietly means unpaired. For drawing the screen the two genuinely are
the same, for a moment, and that is the only place the null is flattened.

#### Following the active tab

The first version of this offered a list and opened nothing, and I told you
that was all Android allowed. That was wrong, and it was wrong because I
stopped reading the exemption list at "a foreground service is not on it".
`SYSTEM_ALERT_WINDOW`, the "Display over other apps" permission, **is** on it,
with no conditions attached: granted once on a settings screen, it lets the
app start an activity from the background.

So the phone can follow the laptop, and does when you switch it on:

- The extension publishes which tab is **active**, separately from the list,
  because the list answers "where was I" and this answers "where am I". It
  also travels separately because the list is capped at forty and the active
  tab must never be the one that got cut.
- `chrome.tabs.onActivated` and `windows.onFocusChanged` are listened to,
  which the first version did not need. Switching tabs opens and closes
  nothing, so none of the other listeners fire for it, and without these the
  phone would follow pages appearing and disappearing but never the one you
  are actually looking at.
- The poller lives in the accessibility service, because it is the only part
  of the app that is awake when the app is not. The timer's foreground
  service runs for the length of a session, and this is wanted outside one.

`urlToOpen` in `core/Tabs.kt` is the whole decision, as a function over
values, because a behaviour that takes over your screen belongs somewhere a
test can reach. Five reasons not to open something, each with a test and a
negative control: mirroring off, screen off, nothing active, the laptop gone
quiet for two minutes, and the same url as last time. That last one is not a
nicety: without it every poll relaunches the browser on top of whatever you
were doing, twelve times a minute.

#### Following an application, not just a tab

Switching to the Claude desktop app should put claude.ai on the phone, and
the app is not a browser tab, so none of the above sees it. Four routes were
tried before one worked, and the dead ends are worth recording because they
are all the obvious ones:

| route | result on this desktop |
|---|---|
| `org.gnome.Shell.Introspect.GetWindows` | "GetWindows is not allowed", reserved for the shell's own tooling |
| `xdotool`, `xwininfo` | blind: the applications worth mirroring are native Wayland clients |
| `ext-foreign-toplevel-list-v1` | not in Mutter 42, which is what Ubuntu 22.04 ships |
| polling accessibility state | every app marks its own front window ACTIVE, so two are ACTIVE at once |

What works is the accessibility bus's `window:activate` event, which is how a
screen reader follows you around, and which named `claude-desktop` correctly
in testing. `focus/watching.py` listens for it.

The map is yours, in `~/.config/focus/allowlist.json`, because only you know
which of your applications has a web version worth opening:

```json
"mirror": { "claude-desktop": "https://claude.ai" }
```

The floating timer resolves the name to a url and posts it, because the
daemon runs as root and cannot read your config. The daemon then decides the
one url the phone should be on, in `url_to_mirror`: a mapped application
wins, because it is the more specific fact; the browser's active tab is the
fallback; and an unmapped application in front mirrors **nothing** rather
than the tab behind it, or the phone would land on a page you walked away
from twenty minutes ago. The phone needs no changes at all for any of this,
because it goes on opening whatever `active` says.

A task may name the page it is worked on, and when you switch to the
application that page lives in, that is where the phone lands:

```json
{"name": "DSA", "mirror": "https://claude.ai/chat/<id>"}
```

Switch to the Claude desktop app with DSA chosen and the phone opens that
conversation rather than claude.ai's front page. This exists because the
desktop app does not say which conversation is on screen through any route
that exists: its accessibility tree is empty below the frame, its window
title is just "Claude", and forcing the tree open costs both it and Chrome a
permanent performance hit. So it is you saying it once instead of the
machine guessing every time.

The task's page wins only when it is on the **same site** as the
application's, compared by host rather than by prefix, because a prefix
match treats `claude.ai.evil.test` as part of `claude.ai`. That also stops a
Claude chat on today's task sending you to Claude every time you switch to
your editor: a task's page replaces the app's page, it does not become the
answer for every app.

**Only during a focus block.** Not merely while a session runs: during a
break the phone should be yours, and outside a session nobody asked the
laptop to drag it anywhere. The phone checks the phase before it makes the
network call rather than after, so the switch costs nothing at all outside a
block, which is what stops an opt-in feature quietly polling all day.

**No map, no listener.** Registering an accessibility listener makes Chromium
and Electron applications build their full accessibility tree, which they
otherwise skip, and that cost should be paid by people using the feature
rather than by everyone.

A browser, not whatever claims the link. Android hands `https://claude.ai`
to the Claude app, because it is a verified app link and that is app links
working exactly as designed: right for a link you tapped, wrong for "put the
laptop's page on my phone", where the page is a page. `browserPackage`
prefers Chrome and its channels, and returns null when none is installed,
because refusing to open anything would be choosing nothing over something.
The manifest needs a `<queries>` entry for https, or Android 11's package
visibility rules make the check always answer "not there".

One tab, not a hundred. The intent carries `Browser.EXTRA_APPLICATION_ID`, so
the browser keeps a single tab for this app and navigates it in place;
without it, following the laptop for an afternoon leaves the phone with a
tab per switch, which is its own kind of mess to come back to.

Off until you turn it on, and the switch is disabled until the permission is
granted, because a switch that silently does nothing is worse than no switch.
Android's own documentation says of that permission: "Very few apps should use
this permission; these windows are intended for system-level interaction with
the user." Focus never draws anything over anything; it holds it for the
background start alone.

The cost is a permission. Mirroring tabs cannot be done without reading them,
so the extension asks for `tabs` and Chrome says so on the prompt as "Read
your browsing history". Blocking by redirect costs the other one, `<all_urls>`,
read out as "Read and change all your data on all websites". Both tests that
forbade those were changed deliberately rather than quietly, and what they
still forbid is what would make those warnings true: `scripting`, `webRequest`,
`cookies` and `history` stay refused and there is no content script, so nothing
of this extension ever runs inside a page. It sees that a tab exists, its title
and its url, and nothing inside it.

## The relay, and the one account

Three of the four ways the phone reaches the PC cost nothing and need no
account: the cable, the address the phone remembers, and a look round the
network. They are tried in that order and the first to answer wins.

The fourth is the relay, which holds a request until the PC collects it and
holds the reply until the phone collects that. It carries calls, not
sessions, so the phone speaks the PC's own API over it and `core/api.py`
still answers. The relay cannot read the pairing token: it stores the
SHA-256 of it as the name of the pairing, and every route hashes what it
was handed and compares.

Two tokens arrive and they answer different questions. The pairing token
says **which PC**. A Google backed token says **who is paying**. They are
separate on purpose, because folding them together would mean a laptop you
could not reach because you had not signed in to anything.

The gate is written and open. `/relay/pc/*` resolves the second token to an
account, asks `entitled(owner)`, and reports the answer on every reply as
`x-focus-relay`. `REFUSE_UNPAID` is `false` and the 402 it guards is
already there, because a gate added on the day there is something to sell
is a new feature with its own bugs, and a gate that has been running open
for months is a flag.

### Signing in, three ways, one project

The page, the phone and the PC each sign in differently, because each has
a different way of getting an answer back from a browser, and all three
land in the same Supabase project.

The page reads the fragment itself; it is already in a browser. The phone
registers `focus://auth`, so the browser hands the answer straight to the
app. The PC can do neither: a Python process has no scheme of its own,
so it listens on loopback at a fixed port and sends the browser somewhere
that comes back to it.

The fixed port is deliberate and it has a cost. The project will only
redirect to addresses on its allow list, and a list cannot name a port
chosen at random, so `http://localhost:8732/done` is written down in two
places. The cost is that sign in fails while something else holds that
port, which is said plainly rather than worked around; retrying on
another port would just be refused by the project, which is worse,
because the error would then come from somewhere further away.

The part that is not obvious: **the tokens come back in the fragment, and
a browser never sends a fragment to a server.** A loopback listener on
its own would wait forever. So the page served at the end of the redirect
reads `location.hash` and posts it back over a second request. It is in
`core/account.py` beside the parsing rather than buried in the server,
because it is load bearing, and it asks the internet for nothing: it is
shown at the moment the internet may be the broken thing.

The PC's account lives in the user's state directory at 0600, not in
`/etc/focus`. Everything there is root's and describes this machine; this
describes a person and is read by the window running as them. Root has no
use for it either, because the relay gate reads whoever is calling and the
caller is the phone.

Renewing a token has three outcomes, not two, and the difference between
the last two is load bearing. **Renewed** is obvious. **Spent** means the
project answered and refused the token, so sign out. **Unreachable**
means nothing answered, so keep the session and try later.

Collapsing those two was a real bug and it was found the hard way: both
devices had signed themselves out, because a renewal that failed for any
reason at all deleted the stored account. On its own that is an
annoyance, since only the relay needs the account. With a sign in screen
in front of the app it is worse than that: a tunnel, a flaky router or
five minutes of Supabase being down would shut somebody out of their own
timer, task list and hours, none of which need an account to work.

So a 5xx is treated as unreachable rather than as a verdict, and only an
answer that refuses the token itself signs anybody out.

The second half of the same bug was the timing. Renewal only happened
once a token had already expired, which makes the first attempt the last
one: Supabase refresh tokens can be spent once, so a renewal that fails
on a bad network has to leave room for another. Both halves now renew
ten minutes before expiry, which is a different question from whether a
token is still usable and is asked separately.

### Billing, on three screens

The same account is described by a page, a phone and a window, in three
languages, with no shared code. Two rules keep them from disagreeing.

**Entitlement is asked, never worked out.** Each screen calls
`my_billing()` and uses the `entitled` it gets back. None of them looks
at a status and a date and decides for itself. The page used to, and a
test now forbids it: two copies of a rule about money is one copy too
many, and the day they disagree somebody is locked out of something
they paid for with nothing in any log to say why.

**The words are held to each other.** The seven statuses the database
can hold are listed in one file, `cloud/functions/billing/states.json`,
and tests check that each screen has words for every one of them and
that the headline for a given status is the same on all three. A status
nobody wrote a line for renders as a blank, which reaches a user before
it reaches a log.

The buttons follow the state rather than being hidden one at a time: a
button nobody can act on is a promise the screen cannot keep. Only
`none` and `expired` are offered a price; everything else is offered
Manage. Signed out, loading and confirming are states of their own and
show no buttons at all.

Three failure modes get their own treatment, because the obvious
handling of each is wrong:

- **Unreachable is not unsubscribed.** A timed-out request leaves the
  last known state on screen and says it could not check. Showing "no
  subscription" tells somebody they have lost something they still
  have.
- **The redirect beats the webhook.** Coming back from checkout is its
  own state that polls for up to a minute, because telling somebody who
  has just paid that they have no subscription is the oldest bug in
  checkout.
- **No price rather than a wrong one.** If the plan lookup fails, the
  price is hidden. A screen that invents a figure is worse than one
  that shows nothing.

What is still unexplained is why the sessions themselves disappeared
server side roughly an hour after sign in, with the user row intact. It
is not the time-box or the inactivity timeout, which Supabase documents
as Pro plan features. The docs say sessions are removed from the
database when a user signs out, and that they are otherwise not
proactively destroyed. Nothing in this project deletes them: no pg_cron,
and the only functions here touch public.pairs and public.calls.

Tests hold all three halves to one project, one publishable key and one
token headroom, by reading the other language's source. Drift there would
mean the PC and the phone signing in to different places, and a
subscription visible to one being invisible to the other.

What it still does not do is encrypt the call bodies. The relay cannot
identify you and cannot read your token, but it can read what passes
through it. That is the honest remaining weakness.

## How it works

Android gives no app the power to block another one outright. There are two
ways to get close, and this app takes the one that does not require wiping the
phone:

- **Accessibility service.** The service is told when a window comes to the
  front, checks the package name, and if that app is blocked during the current
  phase it puts its own screen on top. This is how every app blocker on the
  Play Store works. It subscribes to three event types and never to window
  content, so it cannot see what is on your screen: window changes, which are
  what the blocking runs on, and taps and scrolls, which the tracking uses
  only as "the phone was touched just now". Nothing is read off a tap, not
  even the package name. `typeViewTextChanged`, which would carry what you
  typed, is deliberately not among them.
- **Device owner** (not used). `setPackagesSuspended` genuinely suspends an
  app, but becoming device owner needs a factory reset with no accounts added
  during setup. That is too much for a daily driver. The blocking decision is
  a single pure function, so adding this later is a small change.

Uninstall protection is a **device admin** receiver. While it is active,
Android refuses to uninstall the app, from Settings and from adb alike. It
requests no policies, because being an active admin is by itself what blocks
the uninstall.

## The one design decision worth knowing

The timer is **one stored number, and everything else derived from it**.
Which phase is running, how much work is left, how far through the plan you
are, which segment the ring draws and whether apps are blocked are all pure
functions of the effort banked so far, computed on demand in
`core/FocusPlan.kt`.

It was "derived, never stored" until a focus phase began advancing by work
rather than by time, and that half has genuinely gone: effort is the integral
of a signal nobody keeps, so it has to be accumulated and written down. What
survives is the half worth having. There is exactly one stored value and
exactly one writer for it, and the usual bug in a timer app is still
unrepresentable: a stored "seconds remaining" ticked down beside a separate
"is focus active" flag, drifting apart until the timer says break while the
blocker says focus. Those two facts are still never written down separately,
so they still cannot disagree.

It has four further consequences:

- **It ticks, and only where something was awake anyway.** No phase is counted
  down; what advances is the one number, on the laptop by the daemon's
  existing one second poll and on the phone by the sampling loop that has to
  look for the absence of input regardless. The exact alarm that used to end a
  focus phase is a backstop now, because when a focus phase ends depends on
  work not yet done. A break still gets a real alarm at a real boundary.
- **A reboot does not reset anything.** The start time and the effort are both
  stored, so the phase resumes where it was. The focus phase earns nothing
  across the reboot, which is the right answer, because nobody was working.
- **Winding the clock forward does not end a focus phase early.** It never
  could, and now it cannot even help, since the clock is not what the phase is
  made of. Every credit is clamped to a span measured on the monotonic clock.
- **There is no longer a time at which a session is guaranteed to be over.**
  That is the price of the whole design, paid knowingly. `focusctl stop`, with
  a password, is the way out.

## Not locking yourself out

`shouldBlock()` checks a never-block set *before* the blocked set. The launcher,
Settings, the dialer and this app itself can never be blocked, however the
settings are stored or whatever a future feature does. The app picker does not
even offer them. This is the one failure the app has to make structurally
impossible rather than merely unlikely.

Ways out, in order of escalation:

1. A session always ends by itself once the plan's work is done, which takes
   at least as long as the plan says and, with time away from both devices,
   longer.
2. End it early from the Timer tab, behind a confirmation.
3. During a break, end it from the notification. Deliberately not offered
   during focus, because that is the impulse the app exists to resist.
4. To remove the app, turn off uninstall protection first: Settings, Security,
   Device admin apps.
5. If the app ever misbehaves, from a computer:

   ```
   adb shell dpm remove-active-admin dev.rakshit.focuslock/.service.FocusDeviceAdminReceiver
   adb uninstall dev.rakshit.focuslock
   ```

## Toolchain

Nothing is installed system wide. Everything lives under `~/Android`:

- `~/Android/jdk-21` (Eclipse Temurin 21)
- `~/Android/Sdk` (command-line tools, platform-tools, platform 37.2,
  build-tools 37.0.0)
- `~/Android/gradle-9.9.2` (only used once, to generate the wrapper)

`./gw` is the build entry point. It supplies that toolchain itself, so a fresh
clone builds without touching any shell profile:

```
cd android
./gw :app:testDebugUnitTest     # 580 unit tests
./gw :app:assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
./gw :app:lintDebug
```

`local.properties` points at the SDK and is not committed.

## Versions

Checked against Google Maven and Maven Central on 2026-12-10 rather than
recalled: AGP 9.5.2, Gradle 9.9.2, Kotlin 2.5.0, Compose BOM 2026.12.00, which
is Compose UI 1.13.1 and Material 3 1.5.0, compileSdk 37.2, minSdk 31.

Four things worth remembering about this combination:

- **AGP 9 supplies Kotlin, and the catalog then overrules it.** The
  `org.jetbrains.kotlin.android` plugin must not be applied, and
  `kotlinOptions` is replaced by a top level `kotlin { compilerOptions { } }`
  block. AGP 9.5.2 asks for the Kotlin Gradle plugin at 2.2.10 and the Compose
  compiler plugin asks for its own version, so Gradle takes the higher and the
  `kotlin` entry in `libs.versions.toml` is what decides which compiler runs.
  Read out of the Gradle cache rather than assumed: 2.5.0.
- **API 37 ships as minor versions** on the stable channel: 37.0, 37.1, 37.2.
  Current AndroidX needs 37 or newer and Compose 1.13 needs 37.1 or newer, so
  the build sets `compileSdk = 37` with `compileSdkMinor = 2`, and CI installs
  `platforms;android-37.2` by name.
- **Kotlin 2.5.0 warns about an expression whose value is unused**, which found
  eight tests opening with a bare triple quoted string as a docstring, Python
  style. They are `//` comments now, like every other test here.
- **Two newer releases were deliberately not taken**: AGP 9.5.3 and Gradle
  9.9.3, both published since the last check. A toolchain bump is worth its own
  commit and its own build rather than riding along with a library one.

## The page, and why its arrows are generated

`docs/index.html` is a static page with no build step, and the parts of it
that describe the window are drawn rather than written:

- `tools/shoot_overlay.py` renders the real widget tree into a cairo surface
  at 2x and, beside the PNG, writes a JSON of where every part of the window
  landed in that picture, down to the text of each label. Nothing is
  photographed, so there is no tooltip, no cursor and no crop.
- `tools/draw_guide.py` reads that JSON and emits the figures straight into
  the page between markers: the screenshot, a leader to each part, and the
  words beside it.

The point of the second tool is that no arrow is placed by hand. A callout
names a part and the part's own rectangle decides where its line starts, so
moving a row in the window moves its arrow on the next run, and a callout
naming a part the window no longer has fails loudly instead of pointing at
empty space. Drawing the same figures in a drawing program would have meant
a binary nobody can diff and coordinates that go stale in silence.

Two things follow from having no build step. The figures are inline SVG
rather than `<img>`, because an `<img>` cannot load the screenshot it
contains or inherit the page's type; and below 860px the gutters are hidden
by CSS, the picture stands alone, and the callouts become a numbered list,
because a 1500px drawing squeezed into a phone makes the words unreadable
rather than small.

The extension's two pages, the blocked screen and the popup, are rebuilt in
the page's own markup instead of photographed. They are HTML to begin with,
so a copy stays sharp at any size. The cost is that a copy can go stale,
which `desktop/tests/test_page.py` is there to stop: the headline, the
reason string and every popup button are checked against the extension's
own files, along with the threshold the page quotes in words and every
`focusctl` command it shows.

### Two themes, and the one rule that keeps them apart

The page has a light theme that is designed rather than inverted: warm
paper instead of `#ffffff`, warm ink instead of `#000`, and amber and green
darkened until they hold against paper, because the values that glow on
black wash out on white. A blocking script in the head picks the theme
before the stylesheet loads, or the first paint is one theme flashing the
other.

The pictures do not follow it. The reel, the browser and the popup are
pictures of devices and of Chrome, and a laptop in a photograph does not
turn white because the page around it did. They carry `.mock`, which
redeclares the theme's variables inside itself, so every rule in them
resolves against the mockup's palette, including rules written later.

That last part was learned the hard way, three times. A fixed surface
carrying text that follows the theme is invisible in one of the two themes,
and it is invisible in a way no rule looks wrong, because the colour never
appears in the rule that breaks. The blocked clock went that way, then the
reel's captions, then the comments inside the code blocks. SVG makes it
worse: its default fill is black, so a figure that sets a font and forgets
a fill renders black on near black and nothing warns you.

So three rules, each with a test behind it:

- Only a mockup may paint a literal colour. Everything else is a variable.
- Every figure states a fill for its words.
- Nothing is defined by what it is not. The bar's section links were
  written `a:not(.gh)`, so the Download button added later became one by
  default and took their padding, their underline and their scrollspy
  state.

The example day in the screenshots is Study, Project and Work. It used to be
the author's real task list, which is not a thing to put on a public page,
and a test keeps it that way.

The hero does the two things a screenshot cannot. The first is scale: a
screenshot of a 320 px window fills whatever space the page gives it, so it
reads as an application you switch to rather than a card that sits over your
work. The stage holds a 2560 x 1440 desktop drawn in percentages with the
window at 320 of them, tucked into the top right corner where it really
sits, and moves between two states with a single transform on the whole
layout: scaled up about the window's own centre, which crops the desktop
away and leaves the timer alone in the middle of the screen, and scaled back
to one, which reveals the desktop and drops the window into the corner at an
eighth of its width. That eighth is the point. It is measured off a
screenshot of the real desktop, not chosen to look good, and it is small
enough to be surprising.

One transform rather than an animated width, because scaling the layout keeps
everything inside it in proportion and gives the browser one compositor
property to animate. Below 900 px the frame is dropped for the two devices
alone: a whole screen across a phone would put the window at about a hundred
pixels and show nothing.

Five numbers say the whole of that, and everything else is a `calc` off them:
the screen, `--screen` by `--screen-h`; the window, `--card`; and the render
it is drawn at the shape of, `--shot-w` by `--shot-h`. The window's
footprint, the point the zoom turns about and the distance it travels are all
derived, so there is no percentage that can be right today and wrong the
first time one of those five moves. `--card` is checked against `CARD_WIDTH`
in `desktop/focus/overlay.py` and `--shot-*` against the PNG's own header, so
widening the real window or reshooting it fails rather than quietly making
the comparison a lie. The phone beside it is held to the shape of
`img/phone-timer.png` the same way, since six screens share one frame and
none of them may decide its height.

The second thing is the session. A still of either device is a picture of a
state, and what this is for is a thing that moves between states on two
devices at once, so the stage plays a reel of one: the window pulling back
out of the way as the block starts, three of the five windows on the desk
going red and refusing to come forward, the pointer moving between the two
that are still yours with the phone opening whichever is in front, a finger
reaching for a blocked app and being turned away, the break arriving on both
at the same second and that same app opening, and the plan finishing. It
runs about forty seconds and loops.

The reel is a storyboard rather than a pile of timeouts: one JSON block in
the page, read by the script below it. A beat says only what changes at it
and everything else carries forward, which keeps the storyboard readable as
a storyboard. Four things are not written in it at all, because they are the
things that would go wrong quietly:

- **The clock.** It runs at the speed a clock runs, counting down from the
  last figure declared, and only while a phase is actually running. That
  rules out the obvious way to fit twenty-five minutes into ten seconds, and
  it rules it out on purpose: a page whose argument is that the timer only
  moves while you work cannot open with a timer visibly running at ninety
  times life. So when the reel needs to be somewhere else it skips. Both
  devices dim, a figure says how far, and the clock is somewhere new when
  they come back.
- **How far a skip skipped.** Worked out from the session either side of it
  and written in `formatSpan`'s shape, so it cannot disagree with the clocks
  it is covering for. A test follows the storyboard the way the painter does
  and fails if a declared figure jumps without a skip, or a skip is declared
  that does not jump, or a skip runs backwards.
- **The plan.** 25 and 5 and four blocks come out of the storyboard's `plan`,
  which is checked against the defaults in `core/FocusPlan.kt`. "1 of 7" is
  then arithmetic, not a number somebody typed: four blocks and the breaks
  between them.
- **What the phone opens.** Follow the laptop opens whatever the laptop
  moves to, so the phone's browser reads the title and address off the thing
  the pointer clicked, and the finger that taps the blocked app is aimed
  from that app's own tile rather than from a figure beside it.

The hand is the one drawing on this page by somebody else. It was mine for a
while and it was bad: a blob with a stick on it, which is what happens when
something that has to be recognised in a sixth of a second is drawn by
whoever happens to be holding the file. It is now Twemoji's pointing hand
and its splayed hand, one swapped for the other the moment the block screen
answers. CC-BY asks for a mention, so there is one in the footer rather than
in a comment, and a test keeps it there.

Anything added to the reel is checked against every phase before it counts
as done, because the reel has four of them and only one is ever on screen
while the thing is being built. The sweep is a grid: ready, focus, break and
done down one side; down the other, every part that can differ, which is the
window's tint, its phase word, its clock, its detail line, its block pips
and count, its effort badge, its desk row, its holding line, the desk's own
windows, and on the phone the ring and its colour, the clock, the phase
line, the button and which screen is up. Each cell is either decided or it
is a bug waiting to be reported. Two have been.

Alignment is part of the same sweep and is measured rather than looked at,
because the eye accepts a few pixels and then stops seeing them. The phase
word sat off centre in the window's top row in every phase for as long as
the window has existed: `margin: 0 auto` centres a flex item only when it
is the only auto margin in the row, and the close button had one too, so
the free space was split three ways and the word landed a third of the
difference to the left. The rule looked right, the row looked nearly right,
and the way it was found was somebody noticing. Anything meant to be
centred is now centred by construction, between two tracks that are the
same track written twice, and the gap either side is measured in the
browser before it counts as done.

Both of the others were the same mistake: one fact stated in two places. The holding line
said "Holding nothing" through the break while three windows sat crossed
through in red beside it, and the window counted blocks of a session that
was not running. So the rule the grid exists to enforce is that a cell with
the same answer as another cell reads it from the same value rather than
working it out again.

Which window the reel has in front is one value, and it has to be. It was
decided once per thing that could put a window there, and the first window
has two tabs: they took turns, the later one landed last, and clicking the
first tab left its own window dark while the second tab lit it. Both tabs
name the same window now, so there is nothing left to disagree about, and
the test checks that rather than the symptom.

The desk is five windows, because three of them are the point. A desktop
with a timer on it says the timer exists; a desktop where Discord, slack and
telegram-desktop are still open, tinted red and crossed through, says what
the thing actually does. The two that are left are green and one of them has
tabs, so the reel can show both halves of Follow the laptop: moving between
tabs of a window, and moving between windows. The three names are checked
against the holding line in the timer's own last row, which is the same
claim written twice and therefore the kind that drifts.

Everything the reel says in words is the app's own words. The window's phase
labels are `PHASE_LABELS` in `core/display.py` and the phone's are
`strings.xml`, and they genuinely differ, which is the point of keeping both:
with nothing running the window says Idle and shows no digits at all, while
the phone says Ready and shows the length of a block, because that is what
each of them does. The detail line's shape is `display.py`'s, the holding
line's is `overlay.py`'s, the button under the ring is whichever of
`action_start_session` and `action_end_session` applies, and the block
screen is `BlockActivity`'s two strings with the app the finger reached for
in the gap.

A line of narration goes with each beat, in the page's display face over a
scrim, because a reel with no words is a thing to watch rather than a thing
to understand. It is one short line and one longer one, both in the
storyboard beside the state they describe. It is positioned against the
laptop rather than against the screen, which matters for the next
paragraph, and below 900 px it stops being an overlay and becomes the words
under the picture.

The reel also looks at one device at a time. Half of what it has to show
happens on a phone the width of a thumbnail beside a laptop that fills the
frame, so each beat says which of the two it is about and the other steps
back: dimmed and drained, never shrunk, because a device growing out of the
column would take a horizontal scrollbar with it. The laptop steps back by
its lid and its deck rather than as a whole, since the words are not part of
the device and are never dimmed with it. Beats that are genuinely about both
at once, which is most of the ones worth having, say so and neither moves.

The window on the stage is markup rather than the render it used to be. It
had to be: a card frozen at one instant beside a phone running a session is
exactly the thing this page says cannot happen, and a PNG cannot change
phase. It is drawn at the render's own proportions and in the overlay's own
palette, and the render itself is still on the page further down, where a
still can be read. The phone is markup for the reason the extension's two
pages are: a screenshot of that screen is somebody's real day, it cannot be
read at the size a phone takes beside a laptop, and nothing would notice it
going stale.

The reel stops when it is off screen and picks up where it left off, because
a loop running under a page somebody is reading is only a distraction, and
there is a button to stop it by hand. Under `prefers-reduced-motion` it does
not run at all: the page lands on the one beat marked as the still, the
window pulled back to its real size with three apps held and the phone
showing the window the laptop has in front, and the button is taken away.

The page opens on it: the stage is the first thing in the document, above
the version line, the headline and the download buttons alike. The picture is
the argument, and everything else is what you read once it has landed.

The stage is the screen of a laptop, because the claim it makes is about a
screen. The lid, the camera, the chin with its power light and the deck are
drawn in the page's own greys and carry no badge: the frame is furniture, and
a test keeps the stage inside it rather than beside it. The whole frame goes
below 900 px, the same way the comparison does.

Zoomed in, the window sits in the middle of the lid. It can, because the desk
is not drawn in that state: the magnified screen does not reach the right of
the frame, and there is nothing there to notice. That is also why the desk
arrives on a delay longer than the transform and leaves with none, since a
menu bar that stops short of the edge halfway through the move would give the
whole thing away.

One more failure this page has had twice is worth naming, because both times
it was silent. A rule can be taken out from under something still on the
page, and a new block can name a class the page already uses somewhere else:
the timer window came out with the padding of a section card, because both
were called `.card`. Two tests cover the pair. Every class the markup uses
has to be styled, and no class may be styled by two plain rules of its own.

## Tests

### The phone

`core/` is pure Kotlin with no Android imports, so it is tested on the JVM with
no device and no emulator. 560 tests cover the plan shape, phase boundaries,
clock tampering, settings clamping, the lockout case, time formatting, what the
block screen should do before anything has loaded, how the timer screen sizes
itself, the day's task split, the three states a task choice can be in, the
block strip, the widths it is drawn with, the address race, and the history
chart: which colour a day gets, how tall its bar is, the streak, the figures,
and the wire the laptop sends it over.

The count is checked rather than remembered. `ReadmeCountTest` counts the
`@Test` methods in the test sources and compares them with the number above,
the same way `desktop/tests/test_readme.py` does for the PC. A stamp nothing
checks is a stamp that drifts: this one said 251 while the suite grew past
300.

#### How the day reaches the phone

It travels with the session rather than being read from a file, for the same
reason the allowlist already does: a file re-read each tick is a file you can
edit mid session, and the phone cannot read it at all. `focusctl start` puts
the day into the session, the daemon serves it on `/session`, and the phone
parses it.

Only the tasks and the day's total cross the wire. The allocations are not
sent, because they are derived from those two by a rule both sides implement,
and sending them as well would be the same fact written down twice and free
to disagree. A test asserts they are absent from the payload.

The figures arrive the same way and are checked again on arrival, even
though the PC already refuses to send a stale one: a payload can sit in a
variable on the phone long after it got there. Unknown and zero stay
different claims the whole way across. An unreadable report is null rather
than a map of zeroes, because zero is a statement about the person reading it
and null is a statement about the report, and a report claiming more task
time than time worked is refused whole rather than trimmed, since nothing can
tell which of the two numbers is wrong.

A day that cannot be read costs the bars and nothing else. That is the
opposite of the rule for the session itself, which is refused outright unless
it parses in full, and the difference is deliberate: the session decides
whether your apps are frozen, and the bars decide what a progress bar looks
like. A phone that threw away a session it still has to enforce, because the
task names were malformed, would be enforcing nothing.

There is no version bump for any of this. The key is absent in every session
written before it existed, and an absent day reads as a day with no tasks, so
an older session still runs.

#### How the worked minutes reach the phone

The hours live in `~/.local/state/focus/activity.json`. The daemon runs as
root from boot and has no business reading there, and the phone cannot reach
the file at all. So the process that owns them says them out loud: the
floating timer posts today's figures to `POST /progress` every five seconds,
the daemon keeps them **in memory**, and serves them on `/session`.

In memory and nowhere else, deliberately. Writing a root owned copy would
make two answers to one question, and the root owned one would be the stale
one every time.

Two rules keep a figure from outliving its meaning. The daemon stamps the
arrival time rather than trusting the sender's, so a timer with a wrong clock
cannot make its numbers look fresh for ever; and anything older than two
minutes is simply not sent on, because a bar drawn from an hour ago with no
way to tell is worse than no bar. The day boundary travels too, so the phone
can tell today's figures from yesterday's.

The day's figures on `/progress` are loopback only, whatever token is
presented. They are the user's own hours, which anything on this machine can
already read out of the activity file, so a token buys nothing; but there is
no reason for a paired phone to tell this daemon how long its owner has
worked, so it is refused with 403 rather than merely unauthenticated.

The `effort` block on the same route is open to a paired device, with the
token. That is one route carrying two things with two different rules, which
is worth stating plainly rather than leaving to be discovered. The rule it
relaxes is the one above, and the reasoning behind that rule stops applying
for this half of the body: the phone has nothing to say about how long you
worked today, and everything to say about what you just did on the phone.
Without the relaxation, "either device counts" is a promise with nothing
keeping it, and an afternoon of reading on the phone with the laptop idle
earns no block there.

What the relaxation costs is bounded by the clamps rather than by trust. A
claim buys `min(span, bank)` against a span the daemon timed on its own
monotonic clock, so the most a captured token buys is the wall clock
behaviour this app had before any of this existed. It cannot make a block end
sooner than that. Which bucket a claim lands in is read off the socket it
arrived on and never off a field in the body, because a sender that could
name its own bucket could pose as several witnesses and raise the figure.

**What several witnesses are owed is a maximum over their unpaid backlogs,
never over their totals.** Each reporter sends a cumulative total for the
session, and each is netted against a baseline of its own before the largest
is taken. The distinction is the whole of it and the first version got it
wrong, in a way every test passed and one live session found in twenty
minutes: with a single baseline for every source, a device that has seen
less of the session than another sits below everything already paid out, and
nothing it reports can be worth anything again. Work five minutes on the
phone, then sit down at the laptop, and the block never ends. An increment
is the same quantity wherever it comes from, so netting per source makes work
on one device additive with later work on the other, while two devices
watching the same minutes still grow by one span between them and credit one
span.

A reporter's first claim is assumed to have been paid for already, up to
whatever the session has actually paid out. A phone paired half way through,
or a laptop whose daemon restarted, hands over a total covering work that was
very likely credited and cannot say which part, so the conservative reading is
that all of it was. At the start of a session nothing has been paid out, so a
first claim there costs nothing.

A send that fails costs nothing and interrupts nothing. The daemon may be
restarting, or may be a build that has never heard of the endpoint, and
neither is a reason to break a countdown. Only one send is ever in flight, so
a wedged daemon cannot collect a thread every five seconds, and a send that
never comes back at all is abandoned after thirty seconds so that guard
cannot become the fault. It did once: the flag stayed raised, the timer went
silent, and with the effort clock a silent timer is a focus phase that no
amount of work can finish. The phone's claim works the same way and waits its
whole interval after a failure rather than retrying on the next sample: a
laptop that is switched off stays switched off, and the claim is cumulative,
so the next one says the same total.

**A failure is no longer dropped without a word.** Three things changed after
an afternoon spent on a timer that was alive and saying nothing.

One bad tick costs one tick. A GLib timeout whose Python callback raises is
removed: the window stays on screen, the process stays alive and nothing ever
ticks again. The tick now catches everything, writes it down and returns.

`focus/x11.py` holds the two settings that are useless a moment late, and runs
them on import: the GDK backend, and `XInitThreads`, which Xlib requires of a
threaded client and names itself when it is missing. Both were two lines at the
top of `overlay.py` and both were bypassed, because `details.py` reaches `gi`
on its own and the test that opens the history window gets there first. Every
module that reaches Gtk or Gdk now imports the preamble above its own `gi`
import, and a test walks the package to keep that true. That took the suite's
abort rate from about two runs in ten to one in twelve rather than to zero,
and the rest is now done: `tests/run.py` gives every module a process of its
own.

There were two causes left, not one. The first was the AT-SPI accessibility
bridge, which GTK loads into any process that opens a window and which
corrupts its own registry when a suite builds and destroys windows as fast as
it can; `tests/__init__.py` turns it off for the suite and leaves it on
everywhere else, because the real window should be reachable by a screen
reader. The second is GTK's own global CSS node cache, which a test cannot
clean up after itself because destroying the window does not empty it. A
process per module is the only reliable answer to that one, and it also means
a module that does crash takes its own process down rather than the run.

Every module, not a list of the ones that draw. A list would be a second place
to record which modules open a window, it would be wrong the first time
somebody added a window test to a module that had none, and nothing would say
so. Measured over eight runs of the whole suite: clean every time, against two
aborts in six with everything in one interpreter. It costs about three
seconds.

The timer keeps a log of its own problems at
`~/.local/state/focus/overlay.log`, deduplicated and capped. It had nowhere to
speak before: the autostart entry discards its output and a GNOME autostarted
process has no journal of its own, so the one component whose silence breaks
enforcement was the one component that could not report it. The `note` each
reporter has always kept, and which nothing ever read, goes there too.

And the daemon says when it is holding a focus phase with no fresh claim from
anybody. It cannot tell a crashed timer from a closed one from somebody who
walked away, and it does not guess; what it says is the thing it knows, which
is that the clock cannot move until something reports or `focusctl stop` is
typed. Once when it starts, every five minutes while it lasts, once when it
ends.

It took two conditions rather than one, and the first live session found that
out one second in by announcing a minute of silence into a session a second
old. No claim being fresh is not the same fact as nothing having reported yet,
and at the start of a session the second is the ordinary one: the timer claims
every five seconds, and the first of those has not arrived. So the line now
waits for the clock to have actually stood still as long as a claim takes to
go stale, which the clock can say and the freshness test cannot. The wait
costs nothing in the case the line exists for, because a reporter that dies
stops moving the clock at the same moment it stops claiming.

#### Reaching the PC, and why it need not stay reached

Every way to reach the PC is tried at once and the first to answer wins.
`core/Endpoints.kt` decides which addresses exist and in what order; the
racing is three lines in the data layer. The order is a latency ranking, not a
preference:

| order | how | why there |
| --- | --- | --- |
| 1 | USB | a port the PC forwards over the cable, so no network is involved at all |
| 2 | saved | known address, costs one connect attempt |
| 3 | discovered | costs seconds of mDNS first |
| 4 | cloud | the only one that leaves the building |

The fourth rung was a hole for a long time: ranked, tested, named in the
status line, and never handed an address. It is built now, and it is in
`cloud/` rather than here, because it is the only part of this that runs on
somebody else's computer. The short version is that it carries calls rather
than sessions: the phone asks for the PC's own paths and `core/api.py`
answers them, so the remote case is not a second implementation of the API
waiting to drift from the first. The phone takes it as a whole URL, and an
http one is treated as no relay at all, because the pairing token travels on
it.

USB is first because it is the only one that works with no signal of any kind,
and when wifi is present it is still the fastest, because no router is in the
path. A PC that is both saved and discovered is raced once, by address, so one
machine is never two candidates.

The order does two things, and neither is breaking ties. It decides which
addresses are tried at all, and it decides **which failure is reported when
they all fail**, so the message is about your cable or your wifi rather than
about whichever timeout happened to expire last. In the race itself the first
answer wins outright; there is no preference applied afterwards.

A refusal counts as an answer. A rejected token means the PC is right there
and the pairing is stale, so racing on would waste time and then report the
wrong problem entirely. Sequential attempts were the alternative and are
worse in the case that actually happens: a phone that has left the house
still has the home address saved, and that fails by timeout rather than by
refusal, so trying one at a time pays the full timeout before reaching the
cable that was plugged in the whole time.

**But staying connected is not what keeps you blocked.** A session here is
three numbers, the plan, when it started, and the effort banked, and everything
else is derived from them. Once the phone has adopted a session it writes all
three into its own store, advances the third from what it can see while the
screen is on, and enforces from there. Wifi dying, leaving the house, the
laptop sleeping: none of them unblock anything, and the conclusion is stronger
than it was, because a disconnected phone credits only what it witnesses
itself and therefore blocks for at least as long as the truth.

What is new is that the two devices can sit in different phases while they are
apart, which is worth stating rather than discovering. Every credit raises the
effort and nothing lowers it, so each device's figure is a floor under the real
one: the phone can still be in a focus phase the laptop has finished, never the
reverse. On reconnect the larger figure wins and both converge upward. A
connection is needed for exactly three moments now, agreeing at the start,
showing the bars, and telling the laptop what the phone watched you do.

That is why there is no Bluetooth. RFCOMM between Android and BlueZ is real
work, it is fragile, and it would buy nothing that the cable and the network
do not already cover for those two moments.

The cable counts as an address in its own right, so a PC that has never been
found on wifi is still reachable. The check that used to refuse to try
without a saved address is gone: it made the one path that always works the
one path that was never tried.

The line under the status says which way it got through, because a user who
cannot see that has no way to tell a setup that works from one working by
luck. On a train with the cable in, it is the only thing that explains it.

`whyNothingToTry` names the reasons that remain, because they are real and
retrying forever while calling it connecting would be a lie: a phone with no
cable, no shared network and no rendezvous has no path, and so does a phone
that was never paired.

#### Making the cable path exist

`adb reverse` points a port on the phone back at this machine, so the phone
asks its own loopback and the packets go down the USB cable. The timer keeps
that forward up, checking every thirty seconds, because a cable is plugged in
at human speed and asking adb every tick would be a subprocess a second for a
cable that has not moved.

The forward is not remembered here. adb already knows whether it is set up,
so asking it is cheaper than keeping a copy and being wrong after a replug.

The prerequisite is real: this needs adb present and USB debugging turned on,
which is a developer setting rather than something a phone has by default.
Nothing breaks without it; the race simply has one fewer address. adb is
looked for on PATH and then where Android Studio puts it, because on this
machine it is in `~/Android/Sdk/platform-tools` and not on PATH at all, so a
check that only asked PATH would have concluded there is no cable path.

An unauthorised phone, the state while the debugging prompt is still on
screen, is not forwarded to. Forwarding to it fails in a way that reads as a
bug rather than as a dialog waiting to be tapped.

#### One view, not a PC tab

The day's bars are on the Timer tab on the phone, the same facts the floating
timer shows on the laptop. They were behind a separate tab because that tab
grew as a pairing screen, and a session you have to go and look at on another
screen is one you do not look at.

The phone keeps what the PC last told it, so the bars survive the laptop
sleeping. They are written only from an answer: a failed check tells you
nothing new about the day, and overwriting what was known with nothing would
make the bars vanish every time wifi hiccuped.

Storage goes through the same parser the wire does. One reader for both means
a day that arrives fine cannot fail to come back out of storage, which is
exactly the sort of bug that only appears once the other machine has gone to
sleep.

Pairing stays on its own tab, because pairing is a thing you do once and the
session is a thing you look at.

There is one session, not one per device. When the phone finds the PC running
something it is not in, it takes it on; when the phone has one the PC does
not, it offers it. Neither is a button any more. The original design said
nothing happens automatically, which is the right default for a tool that
freezes your applications and the wrong one for two devices meant to be one:
a session you have to adopt by hand is a session the phone is not in, and the
phone not being in it is the hole this exists to close.

A conflict is still a button. Two different sessions running at once is the
one case where agreeing means throwing one away, and nothing here knows which
one you meant.

**Stopping has to stick, and at first it did not.** Stopping a session on one
device started it again on both: the phone saw no session on the PC, still
had its own copy, concluded the PC was missing out and offered it back. The
giveaway on the machine was a session reading `no task named`, because a
pushed session carries no task list while one started with `focusctl` does.

Absence was never the fact. "The PC has no session" means two things, never
had one and just ended one, and only the second is a reason to stop. So the
phone remembers the start time of a session the two were both in: finding
that session gone is an ending, and the phone ends its own copy rather than
offering it back. A session this phone started alone, which the PC has never
been in, is still offered.

An unreachable PC ends nothing. Silence is not an ending, and treating a
timeout as one would unblock everything the moment wifi hiccuped.

**Ending from the phone took a second half.** The marker above fixed stopping
on the PC and left the other direction broken in the same shape: tapping End
on the phone ended the phone's copy, the PC was never told, and the next poll
adopted its still running session back. There was no verb for it, so the
phone got one, and ending there now ends both. When the PC cannot be reached
the phone says so in a notification rather than letting the button appear to
have worked, because that session is still running and the phone is about to
rejoin it.

**A pushed session used to arrive with no tasks.** The daemon runs as root
and cannot read the task list in your home: `sudo focusctl` resolves that
through `SUDO_USER`, and a service started at boot has no such thing. So the
day travels with a pushed session, and what the phone sends is the PC's own
list coming back to it. Taking the caller's word for the day is safe in a way
it would not be for the freeze list: the day decides what the bars say, the
allowlist decides what gets held.

The phone asks the PC every ten seconds while the app is in front of you. The
loop lives above the tabs rather than inside the PC one, because the bars are
on the Timer tab now and a refresh that only ran while you were looking
somewhere else would be the one place you never look. It is tied to the
lifecycle, so a phone in your pocket asks nothing.

Ten seconds because the PC's timer reports its figures every fifteen and the
daemon keeps them for two minutes: asking faster mostly fetches the same
numbers, and asking slower stops the two devices feeling like one thing.

A poll is skipped while a check is already in flight, so a slow reply cannot
pile requests up behind it, and skipped entirely when unpaired, where the
answer would be the same sentence every few seconds. It is otherwise the
same call, not a quieter one: a poll that hid its failures would leave
figures from ten minutes ago on screen with nothing to say they were stale.

#### The phone's bars

`core/Bars.kt` decides what every bar says and the Compose file draws it,
which is the same split the desktop uses and for the same reason: deciding
needs no toolkit, no screen and no clock.

None of that text goes through `stringResource`. The wording is not the
phone's to choose: it is a shared fact with the laptop, pinned by
`bars.json`, and a translation applied on one device and not the other would
quietly break the thing that fixture exists to protect.

The phone still knows less than the laptop, and its bars say so rather than
guessing. There is no "at the desk" row, because that row is about one machine
and these figures may have come from either; when nothing has been reported and
nothing measured here, every bar is drawn washed out with `?` for both its
percentages rather than `0.00%`. The phone still draws both, because it has
the width the laptop's 344 pixel window does not.

It does know which task the hours are going to. That travels with the figures
rather than with the session, because the daemon cannot know it: the choice is
a file in your home, the daemon runs as root from boot, and the phone cannot
reach the file at all. The floating timer owns the file and is already saying
the figures out loud every five seconds, so it says this too, and both
screens mark the same bar.

#### The same screen on both devices

The two screens were laid out independently and read differently as a result,
which for one session on two devices is a cost with nothing on the other side
of it. The Timer tab is now in the laptop's order, top to bottom: what this is,
how long it has left, what you can do about it, how far through the plan you
are, the day's figures, what the next hour is going to, and the plan itself.

What moved across with it:

- **The block strip.** The same boxes, the same widths, the same line of
  credit underneath, from `core/Segments.kt` against `segments.json`. Drawn on
  a Compose canvas for the same reason the laptop uses cairo: a five minute
  break beside a twenty five minute block is a width you can only ask for in
  pixels.
- **The session line.** `1 h 55 min of work left · 10:55 earliest`, under the
  ring. The ring says how much work this block has left, which is a different
  question, and "am I free in twenty minutes or in two hours" had no answer on
  the phone at all. Both figures are amounts of work, so the time is a lower
  bound and says so.
- **The task picker, and the refusal.** The same three states, the same
  rows with the priority number and the hours that priority earns, and None
  last and labelled as a choice rather than drawn as the default. Start is
  greyed with the reason beside it, and `FocusService` refuses as well, because
  a start can also arrive from a notification action and the rule is about the
  session rather than about the button.
- **The plan, open by default and foldable.** A panel behind a button is a
  panel nobody opens, and the five numbers in it are the ones worth checking
  before a two hour session.

The colours are roles rather than the laptop's hex. The phone takes its palette
from the wallpaper, so copying the laptop's orange would make the strip the one
thing on screen that ignored the theme. What is copied is the reading: focus
blocks one colour, breaks another, a block not yet reached barely there.

#### Whether you were actually here, on the phone too

The timer runs just as happily while the phone is face down on the table, so
the laptop has always kept two numbers: the minutes the plan promised and the
minutes you were at the desk for. The phone now keeps them too.

The arithmetic is the laptop's, mirrored in `core/Activity.kt` and pinned by
`activity.json`. The rule is stated once, in `isWorking`: you are here at an
instant when your last input was less than fifteen seconds ago. `creditMs` is the
whole measurement, four lines, and the credit for a span is a single clamp
rather than three branches with three chances to be wrong.

What differs is where the reading comes from, and that is the only thing that
differs. GNOME will tell the laptop how long since the last key or mouse
movement. Android will tell no app that, ever, which is what makes a global
key logger impossible for a program like this one. So `InputWatch` assembles
it from the three things the phone will say: taps and scrolls anywhere, from
the accessibility service you already granted; taps inside this app, from the
activity; and whether the screen is on at all. Nothing that arrives carries
what is on the screen, and what is kept is a moment in time and nothing else.

The screen being on is a guard rather than a detail. A phone in a pocket still
produces window changes and a notification arriving is one, so an event with
the screen off is discarded. Without that, every figure would be quietly
flattering, which is the one failure that makes the whole measurement
worthless.

Three things about this are a cost rather than a design, and are worth saying
plainly:

- **The countdown moves, and the figure it moves by is earned.** The service
  samples every five seconds, so the phase it writes down steps five seconds
  at a time. The screen takes one reading four times a second instead, running
  the ledger's own credit function forward from the clock's stamp with the live
  idle reading, so what is drawn is the number the next report will contain
  rather than a guess at it. It is reached and overwritten, never corrected
  downwards.

  The drawing is for drawing. Everything that decides whether an app is held
  reads the figure both devices have agreed on, because the drawn one is ahead
  of it by up to one sampling interval and a block released on a prediction is
  the one failure this project cannot have. Three tests walk the shipped
  sources to keep that true: exactly two files may name the prediction, the
  block screen must name the banked figure, and there may be exactly one place
  the prediction is computed.

  The clamp stops one millisecond short of each phase boundary, and a sweep
  over every instant of a plan is what found that: landing exactly on a
  boundary is landing in the next phase with nothing elapsed in it, so a ring
  that reached it would have flipped the screen to a break while the apps were
  still held. A millisecond is invisible, and it leaves the phase index in the
  hands of the figure both devices share.
- **It samples, so it ticks.** "You stopped touching the phone fifteen
  seconds ago" cannot be computed from a start time; the absence of input has to be
  looked at while nothing is happening. So `FocusService` runs a loop for the
  length of a session and only for its length, at five seconds against the
  laptop's one, because the laptop was already ticking for its clock and this
  is a phone. The interval does not change the arithmetic, which works from
  the clock rather than from how many samples there were; it only locates the
  moment you stopped, to within one interval. The loop stops entirely while
  the screen is off and waits on an `ACTION_SCREEN_ON` receiver rather than on
  a timer, because `InputWatch` refuses input with the screen off and a sample
  taken then can find nothing. That is strictly less work than before, which
  ran the loop through screen off in order to credit nothing.
- **Reading without touching reads as away.** Fifteen seconds of stillness is
  already away, and that is the forgiving end of what was asked for. It is a
  real limit of measuring attention through a touchscreen, not a number to be
  tuned until the figures look nicer.
- **A restarted process has no reading at all.** Which is a third answer,
  distinct from zero and from a long time, and the span across it is dropped
  rather than guessed. That is what keeps "not tracked" different from
  "tracked, and you were away".

The two devices' figures are never added together. A second at the desk with
the phone in your hand is one second, and summing two totals would make the day
longer than the day. `figuresToDraw` picks one: the laptop's report while it is
fresh and about today, this phone's own measurement when it is not, which until
now was an empty set of bars. Having measured nothing is not a figure at all
and does not get a turn. This phone only measures during a session, so an empty
history means it was not watching rather than that the day was empty, and a
zero shown as a fact would read 0.00% where the bars should say they do not
know. The honest cost of that is undercounting work
done on the phone while the laptop is awake and reporting. Undercounting is the
safe direction, and taking the real union would mean sending the minutes
themselves rather than their totals.

#### The task goes with the session, both ways

Each device refuses to start without a task and sends the name with the
session, so each device takes the other's name as its own standing choice.
`adopt_choice` on the laptop and `adoptChoice` on the phone are the same four
rules: an unnamed session says nothing, a name the day does not contain is
refused rather than invented, a choice you made after the session began
outranks the session, and the same name again is not a change, because that
last one is read on every tick and would otherwise rewrite the file four times
a second.

Without it, a session started on the phone arrived on the laptop with no task
and was tracked against nothing at all, so both devices then drew bars with no
current task while a session was running. The gate exists so the hours land
somewhere; a gate on one device only is half a gate.

#### Two implementations of one calculation

The day's hours divide by the same rule on both devices, so the rule exists
twice: `core/tasks.py` and `core/Tasks.kt`. Two implementations of one
calculation drift, and neither can call the other to find out.

They are both tested against one generated file,
`android/app/src/test/resources/allocations.json`, written by
`tools/write_allocations.py` from the Python. The Python's test asserts the
fixture matches what Python computes; the Kotlin's asserts it matches what
Kotlin computes. Change either side and one of those goes red, so drift
cannot be silent, which is the only property worth having here.

There are four such files. `allocations.json` pins the arithmetic,
`bars.json` pins the wording, `segments.json` pins the block strip, both the
state of each box at a given moment and the widths they are drawn with, and
`activity.json` pins the measurement: the credit for a span, the focus time it
is compared against, how a record adds up, and the two sentences either device
says about it. A figure that reads one way on the laptop and another on the
phone is two facts rather than one, and a strip that is a picture of the plan
has to be the same picture.

Only the comparable part is in the contract. The phone words the way out of a
problem differently, because the thing to do about it is on a different screen,
so the note under the bars is deliberately left out, and the "at the desk" row
with it. The selected task used to be left out too,
and is not any more: the current bar is the one you actually look at mid
session, so it was the last row that should have differed.

The allocation sample is 372 cases and deliberately weighted to the small end
of the range, where the remainders are: the divisor for six tasks is 21 and sixty
thousand does not divide by it. A fixture sampled at round hours would divide
evenly every time and prove nothing about the part most likely to be
transcribed wrongly.

### The PC

```
cd desktop
python3 tests/run.py                         # 1681 tests, no dependencies
python3 -m focus.cli plan                    # what would be held, and why not
python3 -m focus.cli status                  # the session, the holder, contents
python3 -m focus.cli studied                 # how much of it you actually worked
python3 -m focus.cli tasks                   # the day's tasks and the hours each gets
python3 -m focus.cli on 2                    # say which task you are on
```

Almost all of it is pure and runs as values. The one exception is
`tests/test_hold_integration.py`, which starts a real process, moves it into a
holder under your own `app.slice` and checks the kernel agrees, because a wrong
assumption about cgroup v2 would otherwise stay invisible until a real session.
It needs no root and skips where there is no systemd user session, which is the
case on a CI runner.

The window tests skip there too, for the same reason and with the same honesty
about what it costs. The runner has no PyGObject and no display, so anything
that opens a Gtk window cannot run. They used to error there instead, twenty
two of them, which is a build reporting failures for tests it never had the
means to attempt. Installing the toolkit and a virtual display in CI would run
them, and used to mean bringing the toolkit's aborts into the build that gates
a release. `tests/run.py` is the answer to that half: a crash is one module's
process rather than the whole run, and the suite has been clean across eight
runs since. Installing PyGObject and Xvfb on the runner is the other half, and
it is not done.

Every guard in the freezing and holding code has been checked by putting its
bug back and watching the suite go red. That found three guards with no test
behind them and one that was decorative: `re.match` already anchors, so a `^`
in the location pattern was doing nothing at all.

The activity tracker was checked the same way, with fifteen bugs put back one
at a time. Two of them survived the first pass, and both for the same reason:
the test meant to catch each one was being satisfied by a different guard
standing in front of it. A sixty second outage was rejected by the thirty
second gap limit before the code under test was reached, and a forced write
was covered by a throttle that happened to be due anyway. The third was better
news: one line could not be caught by any test because it did nothing, the
same reset written twice on two paths, and it was deleted rather than tested.

The daemon has also been run for real across a phase boundary, against a live
process in a sandbox holder, with a session arranged to have four seconds of
focus left. It held, then released within the poll interval of the boundary,
and the whole run produced four lines of log. The first attempt produced
rather more, because `release()` was returning how many processes were in the
holder rather than how many it had just released, so a five minute break would
have logged the same line six hundred times.

One of them walks every tracked source file and fails the build on an em dash.
It caught one within a minute of being written.

Lint reports no issues, and `warningsAsErrors` is on so it stays that way. Five
checks are disabled, each with its reason beside it in
`android/app/build.gradle.kts` rather than buried in a baseline file.
`ObsoleteSdkInt`, whose suggestion breaks the build, and
`InsecureBaseConfiguration`, which is right about the plain HTTP session API
and is overridden knowingly. Then `AndroidGradlePluginVersion`,
`GradleDependency` and `NewerVersionAvailable`, which fail when somebody else
publishes a release: a fact about upstream's calendar rather than about this
code, with no commit that broke them and no commit that fixes them. The last
two turned a merge red with every test green and nothing here changed. When the
versions should move is a deliberate change with its own build, and
`gradle/libs.versions.toml` carries the date they were last checked.

### In CI

`.github/workflows/ci.yml` runs on every pull request and on every push to
`main`: unit tests, then lint, then the build, in that order and each one
blocking. None of it is optional, so a pull request cannot show a green tick
while the tests are red. Reports are uploaded as an artifact when a run fails.

Every action is pinned to an exact released version, and the Android SDK step
installs `platforms;android-37.2` by name, since plain `platforms;android-37`
is canary only and `sdkmanager` abandons the whole install when one package
name is wrong.

### Checked on the device

Run by hand on the Edge 60 Pro (Android 17, API 37) over wireless debugging:
the accessibility service fires, a blocked app is replaced by the block screen
while focus runs, the session ends by itself once its work is done, the
foreground service stops, and the blocked app opens normally afterwards. The
never-block set was confirmed against this phone's real package names rather
than only in theory: `com.motorola.launcher3` for the launcher, and both
`com.google.android.dialer` and `com.truecaller` for the dialer, which means
Truecaller can never be blocked here.

The timer screen also arranges itself for the space it has, checked on the
device on its side: `timerMetrics()` is pure and tested, and puts the ring
beside the controls once the content area is wide and under 400dp tall, rather
than stacking a fixed 260dp ring into roughly 264dp of height and pushing the
start button below the fold.

What is still **not** covered by anything, and needs a long session to judge:
whether the session survives Motorola's battery management with the screen off
over hours, and whether the block screen reads well in day to day use.
