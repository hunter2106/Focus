# FocusLock

A pomodoro timer for Android that blocks distracting apps while a focus phase is
running, lets them through during breaks, and resists being uninstalled on a
whim.

Built for one phone: a Motorola Edge 60 Pro. Not aimed at the Play Store.

## Status

Nothing here yet beyond the baseline. `main` is the last known good state.
Work happens on branches.

## Build

Requires the local toolchain in `~/Android` (JDK 21, Android SDK, Gradle).
`local.properties` points at the SDK and is not committed.

```
./gradlew assembleDebug
```
