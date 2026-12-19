# Focus

A pomodoro blocker for one phone and one laptop, where **a focus block
advances by the work you did, not by the time that passed**. Walk away and the
clock stops. The break is something the work buys.

<p align="center">
  <img src="docs/img/laptop-timer.png" alt="The Linux timer" width="300">
  <img src="docs/img/phone-timer.png" alt="The Android app" width="300">
</p>

- **Blocks apps and sites** during focus, lets them through during breaks.
- **One session across both devices.** Either device's activity counts.
- **Hard to stop in a moment of weakness.** Ending early costs a password.

Built for a Motorola Edge 60 Pro and Ubuntu 22.04 on Wayland. Sideloaded, not
on the Play Store, which rejects accessibility-based blockers.

## How it works

| | |
| --- | --- |
| **The effort clock** | A focus phase advances only while you are active. Idle over 15 seconds earns nothing. |
| **One stored number** | Phase, time left, segments and blocking are all derived from the effort banked. They cannot disagree. |
| **A forgery floor** | Every claim is clamped to a span the daemon timed on its own monotonic clock. A liar does no better than wall-clock behaviour. |
| **Fails open** | No session, or an unreachable daemon, means nothing is blocked. A blocker stuck on is worse than one stuck off. |

This is a commitment device, not a security boundary. The reporter runs as
you, so it can lie; what the design guarantees is that lying cannot make a
block end sooner than it does today.

Full reasoning, trade-offs and the things that were tried and rejected are in
[docs/DESIGN.md](docs/DESIGN.md). The guide, with the window's parts named,
is at [hunter2106.github.io/Focus](https://hunter2106.github.io/Focus).

## Install

### 1. Linux

```bash
sudo desktop/packaging/install.sh
```

```bash
sudo systemctl enable --now focus-daemon
```

Puts the daemon in `/opt/focus`, `focusctl` and `focus` in `/usr/local/bin`,
and the timer in the app drawer. Python 3.10, no dependencies.

### 2. Android

```bash
cd android && ./gw :app:assembleDebug
```

```bash
adb install app/build/outputs/apk/debug/app-debug.apk
```

Then in the app's Setup tab: turn on the accessibility service, then
uninstall protection.

### 3. Chrome

Load `extension/` unpacked at `chrome://extensions`. Manifest V3, no build
step. It asks to read your browsing history, to mirror open tabs to the phone,
and to change data on all websites, which is what Chrome requires before a
blocked page can be redirected to an explanation. It has no content script and
cannot read what is on a page.

### 4. Pair the phone

```bash
focusctl pair
```

Shows six digits. Type them into the phone's PC tab within two minutes and
it takes the rest from there. The code works once, only on your own network,
and only while that window is open.

### 5. Optional: reach it from anywhere

The cable and your own network cover most of it. For the rest, the phone can
reach the PC through a relay. Point the daemon at one:

```bash
sudo tee /etc/focus/relay.json <<< '{"url": "https://YOUR-PROJECT.functions.supabase.co/relay"}'
```

The phone picks the address up from the PC on its next poll, so there is
nothing to paste. The PC tab has a field for it anyway, for the case where
the phone has never reached the PC any other way.

Both apps are behind a sign in now: the phone and the window ask for a
Google account before they will open. Worth being exact about what that
does, because the two are easy to confuse. It is a door in front of the
**interface**. It is not a door in front of the blocking: the
accessibility service covers a blocked app, and the daemon holds its
cgroup, whether or not anybody has signed in or any window is open.

The relay is the only part that actually needs the account, because it is
the only part that costs anything to run. You sign in with Google on the
website, in the apps, or on the PC:

```bash
focusctl account in
```

It opens a browser and listens on `localhost:8732` for a moment while it
comes back. The window has the same thing, as the quietest row in Settings.
Nothing else in Focus asks for an account: the cable and
your own network work with no internet and no Google. Nothing is refused
yet, because there is nothing to buy yet. `cloud/README.md` says what the
relay is, what it costs, what it knows about you, and where the gate is.

Both apps can be put behind that sign in, and for now they are not. `GATE`
in `desktop/focus/core/account.py` and `android/.../core/Account.kt` ships
`False` while Focus itself is being built, so a signed out window and a
signed out phone open straight onto the timer. The door is still there and
still tested both ways; one line in each turns it back on. The relay is
unaffected either way, because it asks the database who is entitled and an
unsigned app has no token to send it.

## Using it

The floating timer is the app: the clock, the blocks, the day's bars, and a
settings panel that holds the session length, the block length and the day's
tasks.

```bash
focusctl status                 # the session, the holder, what is in it
focusctl tasks                  # the day's tasks and the hours each gets
focusctl on 2                   # say which task you are on
focusctl total 6h               # how long you mean to work today
focusctl add Reading 45m        # one more task, lowest priority
focusctl allot 2 1h30           # hours for one task, or 'auto' for a share
focusctl drop 3                 # remove one
focusctl lock                   # block the unlocked browser window again
sudo focusctl start --focus 25  # start a session
sudo focusctl stop              # end one early
```

Lengths read the way they print: `90`, `90m`, `2h`, `1h30`, `1.5h`, `2:30`.

### One browser window for Claude

During focus, Chrome allows the task's sites and `claude.ai`, and blocks
everything else. Claude in Chrome drives the same browser, so it is blocked
on the same terms. One window can be let through:

1. Click Focus in the toolbar of that window, then **Unlock this window**.
2. Approve it in the floating timer. It costs a fingerprint, like stopping.
3. The timer says a window is unlocked until you press **Lock**.

It is friction, not a wall. You can type in that window yourself, and
nothing stops you asking Claude to open something you would rather it did
not. What it buys is that distraction takes a deliberate act instead of a
new tab. The exemption ends when you lock it or when Chrome restarts.

The Claude desktop app is a separate browser and was never blocked by any
of this.

The day is divided in priority order. If the hours you ask for fill the day,
the tasks below get nothing and the window says which and what to do about it.

## Not locking yourself out

The launcher, Settings, the dialer and Focus itself can never be blocked. The
check happens before the blocked set, so no setting and no future feature can
reach them.

Ways out, in order:

1. The session ends itself once the plan's work is done.
2. End it early from the Timer tab, behind a confirmation.
3. During a break, end it from the notification. Not offered during focus.
4. To remove the app, turn off uninstall protection first: Settings, Security,
   Device admin apps.
5. From a computer:

   ```bash
   adb shell dpm remove-active-admin dev.rakshit.focuslock/.service.FocusDeviceAdminReceiver && adb uninstall dev.rakshit.focuslock
   ```

## Development

| Directory | What | Stack |
| --- | --- | --- |
| `android/` | The phone app | Kotlin, Compose |
| `desktop/` | Daemon, `focusctl`, the timer, the tracker | Python 3.10, no dependencies |
| `extension/` | Site allowlist enforcement | Chrome MV3, no build step |
| `cloud/` | The relay, billing, and who is entitled | Supabase, Deno, SQL |
| `docs/` | The website | One HTML file, no build step |

The two halves share no code. `desktop/focus/core/plan.py` mirrors
`android/.../core/FocusPlan.kt`, and shared JSON fixtures pin the numbers so
they cannot drift apart unnoticed.

```bash
python3 desktop/tests/run.py                # 2078 tests, no dependencies
```

```bash
cd android && ./gw :app:testDebugUnitTest   # 649 unit tests
```

```bash
cd extension && npm test                  # 91 tests
node --test "cloud/functions/billing/*.test.mjs"   # 67 tests, the billing decisions
```

Each Python test module runs in its own process; GTK keeps global state that
a test cannot clean up, and without that the suite aborted about one run in
six. Toolchain lives under `~/Android` and `./gw` supplies it, so a fresh
clone builds without touching a shell profile.

Allowed apps and sites are read from `~/.config/focus/allowlist.json`, parsed
by `desktop/focus/core/allowlist.py`.

## Paying for the relay

Two plans, in the `plans` table: ₹99 a month and ₹999 a year. Prices are read
from there by all three screens, and the yearly saving is worked out from the
two figures rather than written anywhere.

Razorpay, domestic India only. It is a gateway, not a merchant of record, so
selling abroad through it would mean registering for tax in each market; that
is why the annual plan exists, since a merchant of record's per-transaction
fee is affordable over a year and not over a month.

`cloud/functions/billing` does three jobs. `POST /checkout` verifies the
caller's token, works the account out from it, and asks Razorpay for a
subscription with the account id in `notes.owner`. `POST /cancel` stops one
at the end of the period already paid for. `POST /webhook/razorpay` takes the
events back, and is the only thing that writes the row. Neither the account
nor the subscription is ever named by a client: both come from the token, or
one person could cancel another's subscription by naming it.

Cancelling is ours to run because Razorpay publishes no page to send a
customer to; its docs show only a server-side call. Always at the end of the
cycle, never immediately, since the rest of the period is already paid for.

One thing worth knowing about the data: a cancelled-at-cycle-end subscription
keeps the status `active` and raises `cancel_at_cycle_end`, so reading the
status alone tells somebody they renew on the very day they stop. All three
screens check the flag first, before any status.

Not yet set, and nothing works until they are:

- `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET`, the API keys.
- `BILLING_SECRET_RAZORPAY`, the webhook secret.
- A row in `plan_providers` per plan, holding Razorpay's own `plan_id`.

Changing a card is the gap: Razorpay documents no way for a customer to do it
themselves, so for now that is a support question rather than a button.

Until then every screen says there is no processor wired up rather than
offering a button that goes nowhere, and the relay's own 503 is what they
show: the refusal comes from the one place that knows.

## Licence

MIT. See [LICENSE](LICENSE).
