#!/bin/sh
# Install the PC half of Focus, or remove it again with --uninstall.
#
# The package is copied to /opt/focus rather than run from a git checkout, and
# that is a security decision rather than tidiness. A root service that
# executes code from a directory its own user can write to is a root service
# that user can rewrite, and rewriting the daemon is a way to stop the daemon.
# The whole point of the sudo requirement is that stopping it is hard.
#
# Run with sudo. It installs but does not enable or start anything: when the
# daemon runs is your decision, not the installer's.
#
# Set DESTDIR to stage the whole thing somewhere else, as yourself, with no
# root and nothing touched outside that directory. That is not a courtesy to
# packagers, it is how this script gets tested before anyone runs it with sudo
# over their real /opt and /etc.

set -eu

DESTDIR=${DESTDIR:-}
PREFIX=$DESTDIR/opt/focus
UNIT_DIR=$DESTDIR/etc/systemd/system
CONFIG=$DESTDIR/etc/focus
LINK_DIR=$DESTDIR/usr/local/bin
APPS_DIR=$DESTDIR/usr/share/applications
ICON_DIR=$DESTDIR/usr/share/icons/hicolor/scalable/apps
AUTOSTART_DIR=$DESTDIR/etc/xdg/autostart
STATE_DIR=$DESTDIR/var/lib/focus
HERE=$(cd "$(dirname "$0")/.." && pwd)

# The path baked into the wrappers is where the files will actually be at run
# time, which is never the staging directory.
RUNTIME_PREFIX=/opt/focus

if [ -z "$DESTDIR" ] && [ "$(id -u)" -ne 0 ]; then
    echo "This needs root: it writes to /opt, /etc and /etc/systemd/system." >&2
    echo "To try it without root, stage it instead:" >&2
    echo "  DESTDIR=/tmp/focus-staged $0" >&2
    exit 1
fi

# Ownership can only be set by root. A staged install skips it, so the check
# that the layout is right can run as anyone.
if [ "$(id -u)" -eq 0 ]; then
    OWN="-o root -g root"
else
    OWN=""
fi

if [ "${1:-}" = "--uninstall" ]; then
    echo "stopping and disabling the service"
    if [ -z "$DESTDIR" ]; then
        systemctl stop focus-daemon.service 2>/dev/null || true
        systemctl disable focus-daemon.service 2>/dev/null || true
        # Thaw before removing the thing that knows how to thaw.
        if [ -x "$PREFIX/bin/focusctl" ]; then
            "$PREFIX/bin/focusctl" release || true
        fi
    fi
    rm -f "$UNIT_DIR/focus-daemon.service" "$LINK_DIR/focusctl" \
          "$LINK_DIR/focus" "$LINK_DIR/focus-overlay" \
          "$APPS_DIR/focus.desktop" "$ICON_DIR/focus.svg" \
          "$AUTOSTART_DIR/focus-overlay.desktop"
    if [ -z "$DESTDIR" ]; then
        update-desktop-database "$APPS_DIR" 2>/dev/null || true
        gtk-update-icon-cache -f -t "$DESTDIR/usr/share/icons/hicolor" 2>/dev/null || true
    fi
    rm -rf "$PREFIX"
    if [ -z "$DESTDIR" ]; then
    systemctl daemon-reload
    # GNOME usually notices a new entry on its own; these make it immediate.
    update-desktop-database "$APPS_DIR" 2>/dev/null || true
    gtk-update-icon-cache -f -t "$DESTDIR/usr/share/icons/hicolor" 2>/dev/null || true
fi
    echo "removed. $CONFIG is left alone, in case there is an allowlist in it."
    echo "$STATE_DIR is left alone too; it is only meaningful beside a session."
    exit 0
fi

if [ ! -d "$HERE/focus" ]; then
    echo "Cannot find the focus package next to this script (looked in $HERE)." >&2
    exit 1
fi

echo "installing the package to $PREFIX"
rm -rf "$PREFIX/focus"
# shellcheck disable=SC2086
install -d $OWN -m 0755 "$PREFIX" "$PREFIX/bin"
# Only the source, never a __pycache__ from whoever last ran the tests.
( cd "$HERE" && find focus -name '*.py' -print ) | while read -r file; do
    # shellcheck disable=SC2086
    install -D $OWN -m 0644 "$HERE/$file" "$PREFIX/$file"
done

echo "writing the entry points"
# -I is the important flag: the interpreter then ignores PYTHONPATH and the
# user's site-packages, so a root process cannot be made to import code from a
# directory that user can write to. It also means PYTHONPATH cannot be used to
# say where the package is, which was checked rather than assumed, so the one
# root owned directory is inserted explicitly instead.
#
# -B is not a security flag. Without it the daemon writes __pycache__ into
# /opt/focus on its first start, root owned and harmless, but it means the
# install directory is no longer what the installer put there and cannot be
# checksummed or diffed against the repository. Observed on a real install
# rather than predicted. The startup cost is irrelevant for a daemon that runs
# for hours and a few milliseconds for focusctl.
write_wrapper() {
    cat > "$PREFIX/bin/$1" <<WRAPPER
#!/bin/sh
exec /usr/bin/python3 -I -B -c 'import sys; sys.path.insert(0, "$RUNTIME_PREFIX"); from focus.$2 import main; sys.exit(main())' "\$@"
WRAPPER
    [ "$(id -u)" -eq 0 ] && chown root:root "$PREFIX/bin/$1"
    chmod 0755 "$PREFIX/bin/$1"
}
write_wrapper focus-daemon daemon
write_wrapper focusctl cli
# Both names run the one window. `focus` is what the drawer entry and a
# person at a prompt reach for; `focus-overlay` is kept because the
# autostart entry and muscle memory both use it, and an alias costs a
# four line shell script.
write_wrapper focus overlay
write_wrapper focus-overlay overlay

# shellcheck disable=SC2086
install -d $OWN -m 0755 "$CONFIG" "$UNIT_DIR" "$LINK_DIR" \
    "$APPS_DIR" "$ICON_DIR" "$AUTOSTART_DIR" "$STATE_DIR"

echo "registering the app with the desktop"
# shellcheck disable=SC2086
install $OWN -m 0644 "$HERE/packaging/focus.desktop" "$APPS_DIR/focus.desktop"
# shellcheck disable=SC2086
install $OWN -m 0644 "$HERE/packaging/icons/focus.svg" "$ICON_DIR/focus.svg"
# The autostarted timer shows nothing while no session runs, so this costs an
# idle process rather than something on screen, and means the timer appears by
# itself when a session starts instead of being launched by hand every time.
# shellcheck disable=SC2086
install $OWN -m 0644 "$HERE/packaging/focus-overlay-autostart.desktop" \
    "$AUTOSTART_DIR/focus-overlay.desktop"
# shellcheck disable=SC2086
install $OWN -m 0644 "$HERE/packaging/focus-daemon.service" "$UNIT_DIR/focus-daemon.service"
for linked in focusctl focus focus-overlay; do
    ln -sf "$RUNTIME_PREFIX/bin/$linked" "$LINK_DIR/$linked"
done
if [ -z "$DESTDIR" ]; then
    systemctl daemon-reload
    # GNOME usually notices a new entry on its own; these make it immediate.
    update-desktop-database "$APPS_DIR" 2>/dev/null || true
    gtk-update-icon-cache -f -t "$DESTDIR/usr/share/icons/hicolor" 2>/dev/null || true
fi

echo
echo "installed:"
echo "  daemon    $PREFIX/bin/focus-daemon"
echo "  command   focusctl  (symlink in $LINK_DIR)"
echo "  window    focus     (symlink in $LINK_DIR)"
echo "  same, alias focus-overlay  (symlink in $LINK_DIR)"
echo "  unit      $UNIT_DIR/focus-daemon.service  (installed, not enabled)"
echo "  config    $CONFIG  (the session, the token, the unlocked window)"
echo "  state     $STATE_DIR  (the effort clock, written by the daemon)"
echo "  drawer    $APPS_DIR/focus.desktop"
echo "  icon      $ICON_DIR/focus.svg"
echo "  autostart $AUTOSTART_DIR/focus-overlay.desktop"
if [ -n "$DESTDIR" ]; then
    echo
    echo "This was a staged install under $DESTDIR. Nothing outside it changed,"
    echo "and the wrappers point at $RUNTIME_PREFIX, where a real install puts them."
    exit 0
fi
echo
echo "Focus is now in the app drawer. It opens the floating timer, which is the app."
echo
echo "If the daemon is not running yet:"
echo "  sudo systemctl enable --now focus-daemon"
