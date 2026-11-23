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

set -eu

PREFIX=/opt/focus
UNIT=/etc/systemd/system/focus-daemon.service
CONFIG=/etc/focus
HERE=$(cd "$(dirname "$0")/.." && pwd)

if [ "$(id -u)" -ne 0 ]; then
    echo "This needs root: it writes to /opt, /etc and /etc/systemd/system." >&2
    exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
    echo "stopping and disabling the service"
    systemctl stop focus-daemon.service 2>/dev/null || true
    systemctl disable focus-daemon.service 2>/dev/null || true
    # Thaw before removing the thing that knows how to thaw.
    if [ -x "$PREFIX/bin/focusctl" ]; then
        "$PREFIX/bin/focusctl" release || true
    fi
    rm -f "$UNIT" /usr/local/bin/focusctl
    rm -rf "$PREFIX"
    systemctl daemon-reload
    echo "removed. $CONFIG is left alone, in case there is an allowlist in it."
    exit 0
fi

if [ ! -d "$HERE/focus" ]; then
    echo "Cannot find the focus package next to this script (looked in $HERE)." >&2
    exit 1
fi

echo "installing the package to $PREFIX"
rm -rf "$PREFIX/focus"
install -d -o root -g root -m 0755 "$PREFIX" "$PREFIX/bin" "$PREFIX/focus"
# Copy only the source, never __pycache__ from whoever ran the tests last.
( cd "$HERE" && find focus -name '*.py' -print ) | while read -r file; do
    install -D -o root -g root -m 0644 "$HERE/$file" "$PREFIX/$file"
done

echo "writing the entry points"
# -I is the important flag: it makes the interpreter ignore PYTHONPATH and the
# user's site-packages, so a root process cannot be made to import code from a
# directory that user can write to. It also means PYTHONPATH cannot be used to
# tell it where the package is, which was checked rather than assumed, so the
# one root owned directory is inserted explicitly instead.
write_wrapper() {
    cat > "$PREFIX/bin/$1" <<WRAPPER
#!/bin/sh
exec /usr/bin/python3 -I -c 'import sys; sys.path.insert(0, "$PREFIX"); from focus.$2 import main; sys.exit(main())' "\$@"
WRAPPER
    chown root:root "$PREFIX/bin/$1"
    chmod 0755 "$PREFIX/bin/$1"
}
write_wrapper focus-daemon daemon
write_wrapper focusctl cli

install -d -o root -g root -m 0755 "$CONFIG"
install -o root -g root -m 0644 "$HERE/packaging/focus-daemon.service" "$UNIT"
ln -sf "$PREFIX/bin/focusctl" /usr/local/bin/focusctl
systemctl daemon-reload

echo
echo "installed:"
echo "  daemon    $PREFIX/bin/focus-daemon"
echo "  command   focusctl  (symlink to $PREFIX/bin/focusctl)"
echo "  unit      $UNIT  (installed, not enabled)"
echo "  config    $CONFIG"
echo
echo "Nothing is running yet. To start it:"
echo "  sudo systemctl enable --now focus-daemon"
echo "  sudo focusctl start --focus 25"
echo "  focusctl status"
