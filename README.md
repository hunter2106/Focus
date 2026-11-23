# Focus

A pomodoro timer for Android that blocks the apps you choose while a focus
phase is running, lets them through during the breaks, and resists being
uninstalled in a moment of weakness.

Built for one phone, a Motorola Edge 60 Pro, and installed by sideloading. Not
aimed at the Play Store, which rejects accessibility-based blockers.

## Layout

The Android app lives in `android/`. Gradle commands run from there, not from
the repository root.

## How it works

Android gives no app the power to block another one outright. There are two
ways to get close, and this app takes the one that does not require wiping the
phone:

- **Accessibility service.** The service is told when a window comes to the
  front, checks the package name, and if that app is blocked during the current
  phase it puts its own screen on top. This is how every app blocker on the
  Play Store works. It asks for the window change event only, not window
  content, so it never sees what is on your screen.
- **Device owner** (not used). `setPackagesSuspended` genuinely suspends an
  app, but becoming device owner needs a factory reset with no accounts added
  during setup. That is too much for a daily driver. The blocking decision is
  a single pure function, so adding this later is a small change.

Uninstall protection is a **device admin** receiver. While it is active,
Android refuses to uninstall the app, from Settings and from adb alike. It
requests no policies, because being an active admin is by itself what blocks
the uninstall.

## The one design decision worth knowing

The timer is **derived, never stored**. A session is one immutable fact: the
plan, plus when it started. Which phase is running, how much time is left and
whether apps are blocked are all pure functions of that fact, computed on
demand in `core/FocusPlan.kt`.

This is deliberate. The usual bug in a timer app is a stored "seconds
remaining" that is ticked down, plus a separate "is focus active" flag, which
drift apart until the timer says break while the blocker says focus. Here
those two facts are never written down separately, so they cannot disagree.

It has three further consequences:

- **No ticking.** The service wakes once per phase boundary on an exact alarm,
  and the notification counts itself down. Nothing runs every second, which
  matters on a Motorola, where background loops get killed.
- **A reboot does not reset anything.** The start time is stored, so the phase
  is recomputed correctly on boot.
- **Winding the clock forward does not end a focus phase early.** The start is
  recorded against both the monotonic clock and the wall clock, and the
  monotonic one wins unless the phone has rebooted.

## Not locking yourself out

`shouldBlock()` checks a never-block set *before* the blocked set. The launcher,
Settings, the dialer and this app itself can never be blocked, however the
settings are stored or whatever a future feature does. The app picker does not
even offer them. This is the one failure the app has to make structurally
impossible rather than merely unlikely.

Ways out, in order of escalation:

1. A session always ends by itself when the plan finishes.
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
./gw :app:testDebugUnitTest     # 39 unit tests
./gw :app:assembleDebug         # app/build/outputs/apk/debug/app-debug.apk
./gw :app:lintDebug
```

`local.properties` points at the SDK and is not committed.

## Versions

Checked against Google Maven and Maven Central on 2026-11-22 rather than
recalled: AGP 9.5.2, Gradle 9.9.2, Kotlin 2.4.21, Compose BOM 2026.11.01,
compileSdk 37.2, minSdk 31.

Two things worth remembering about this combination:

- **AGP 9 supplies Kotlin itself.** The `org.jetbrains.kotlin.android` plugin
  must not be applied, and `kotlinOptions` is replaced by a top level
  `kotlin { compilerOptions { } }` block.
- **API 37 ships as minor versions** on the stable channel: 37.0, 37.1, 37.2.
  Current AndroidX needs 37 or newer and Compose 1.13 needs 37.1 or newer, so
  the build sets `compileSdk = 37` with `compileSdkMinor = 2`.

## Tests

`core/` is pure Kotlin with no Android imports, so it is tested on the JVM with
no device and no emulator. 39 tests cover the plan shape, phase boundaries,
clock tampering, settings clamping, the lockout case, time formatting, what the
block screen should do before anything has loaded, and how the timer screen
sizes itself.

One of them walks every tracked source file and fails the build on an em dash.
It caught one within a minute of being written.

Lint reports no issues, and `warningsAsErrors` is on so it stays that way. One
check is disabled, `ObsoleteSdkInt`, because its suggestion breaks the build;
the reason is written next to it in `android/app/build.gradle.kts`.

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
while focus runs, the session ends on its own exact alarm, the foreground
service stops, and the blocked app opens normally afterwards. The never-block
set was confirmed against this phone's real package names rather than only in
theory: `com.motorola.launcher3` for the launcher, and both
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
