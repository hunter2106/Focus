"""
focusctl: the command line side of the PC half.

Enough to hold and release apps and to prove the holder is inescapable,
before the daemon and the sync exist. Every subcommand that changes anything
needs root, and says so plainly rather than failing with a permission error
from somewhere inside a write.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

from . import cgroups
from .core.allowlist import Allowlist
from .core.holding import DEFAULT_HOLDER, is_system_holder

# The apps actually installed on this machine, read off it rather than guessed:
# all four are snaps. Thunderbird is deliberately not here, because email
# during a focus phase is a judgement call rather than an obvious distraction.
DEFAULT_BLOCKED = ("discord", "telegram-desktop", "slack", "vlc")

CONFIG_PATH = pathlib.Path("/etc/focus/allowlist.json")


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


def _need_root(action: str) -> bool:
    if cgroups.running_as_root():
        return True
    print(
        f"{action} needs root. The holder lives outside the subtree systemd\n"
        f"delegates to you, which is the entire point of it: if you could write\n"
        f"to it, you could thaw a blocked app by hand. Run it with sudo.",
        file=sys.stderr,
    )
    return False


def cmd_status(args) -> int:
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

    results = []

    print("1. thaw the holder by hand")
    try:
        (cgroups._abs(holder) / "cgroup.freeze").write_text("0")
        print("   SUCCEEDED, so the holder is not protecting anything")
        results.append(False)
    except OSError as error:
        print(f"   refused: {error.__class__.__name__}, errno {error.errno}")
        results.append(True)

    print("\n2. migrate a held process out into a cgroup you own")
    if not held:
        print("   nothing held, so nothing to try")
    else:
        own = cgroups.self_cgroup()
        try:
            (cgroups._abs(own) / "cgroup.procs").write_text(str(held[0].pid))
            print(f"   SUCCEEDED, pid {held[0].pid} escaped into {own}")
            results.append(False)
        except OSError as error:
            print(f"   refused: {error.__class__.__name__}, errno {error.errno}")
            print("   this is the delegation containment rule: the common ancestor of")
            print("   the holder and anything of yours is the root cgroup, and its")
            print("   cgroup.procs is root owned")
            results.append(True)

    print()
    if all(results) and results:
        print("Held apps cannot be freed without root.")
        return 0
    print("At least one escape worked. The holder is not giving the guarantee.", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="focusctl", description=__doc__.strip().splitlines()[0])
    parser.add_argument("--holder", default=DEFAULT_HOLDER, help="cgroup to hold apps in")
    parser.add_argument("--allowlist", help=f"allowlist json to read the freeze list from (default {CONFIG_PATH})")
    parser.add_argument("--blocked", help="comma separated process names, overriding the allowlist")
    sub = parser.add_subparsers(dest="command", required=True)

    for name, handler, help_text in (
        ("status", cmd_status, "show the holder and what is in it"),
        ("plan", cmd_plan, "show what would be held, and what is refused and why"),
        ("hold", cmd_hold, "move blocked apps into the frozen holder (root)"),
        ("release", cmd_release, "thaw the holder (root)"),
        ("verify-escape", cmd_verify_escape, "prove a held app cannot be freed without root"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.set_defaults(func=handler)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (cgroups.HolderUnavailable, cgroups.RefusedFreeze, cgroups.CgroupsUnavailable) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
