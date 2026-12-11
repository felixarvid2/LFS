"""ai-snapshot: snapshots of / for people (the agent can only create, via
ai-snapshotd).

    ai-snapshot list
    ai-snapshot changes <id> [path]        what changed since, default /etc
    sudo ai-snapshot create "before trying X"
    sudo ai-snapshot create --by lpkg "..." used by lpkg; keeps its 20 newest
    sudo ai-snapshot delete <id>
    sudo ai-snapshot rollback <id>         takes effect at the next boot
    sudo ai-snapshot check                 is the btrfs layout right?
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from . import snapshot


def _who() -> str:
    return os.environ.get("SUDO_USER") or getpass.getuser()


def _need_root(what: str) -> None:
    if os.geteuid() != 0:
        raise snapshot.SnapshotError(f"{what} needs root: sudo ai-snapshot {what} ...")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-snapshot", description="btrfs snapshots of /")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    c = sub.add_parser("changes")
    c.add_argument("id")
    c.add_argument("path", nargs="?", default="/etc")
    cr = sub.add_parser("create")
    cr.add_argument("description")
    cr.add_argument("--by", choices=["lpkg"],
                    help="mark as made by this tool and prune its older snapshots")
    d = sub.add_parser("delete")
    d.add_argument("id")
    r = sub.add_parser("rollback")
    r.add_argument("id")
    r.add_argument("--yes", action="store_true", help="do not ask")
    sub.add_parser("check")
    args = p.parse_args(argv)

    try:
        if args.cmd == "list":
            snaps = snapshot.list_snapshots()
            if args.json:
                print(json.dumps(snaps, indent=1))
            for s in snaps if not args.json else []:
                print(f"{s['id']:<18} {s.get('created_by', '?'):<10} {s.get('description', '')}")
        elif args.cmd == "changes":
            out = snapshot.changes(args.id, args.path)
            if args.json:
                print(json.dumps(out, indent=1))
            else:
                for kind, mark in (("added", "+"), ("removed", "-"), ("changed", "~")):
                    for f in out[kind]:
                        print(f"{mark} {f}")
                for f in out["unreadable"]:
                    print(f"? {f} (not readable)")
        elif args.cmd == "create":
            _need_root("create")
            if args.by == "lpkg":
                info = snapshot.create_pruned(args.description, "lpkg", snapshot.LPKG_KEEP)
            else:
                snapshot.check_layout()
                info = snapshot.create(args.description, _who())
            print(info["id"])
        elif args.cmd == "delete":
            _need_root("delete")
            snapshot.delete(args.id)
            print(f"deleted {args.id}")
        elif args.cmd == "rollback":
            _need_root("rollback")
            info = snapshot.get(args.id)
            if not args.yes:
                print(f"Roll back / to {args.id} ({info.get('created')}): "
                      f"{info.get('description')}\n"
                      "The running system is not changed; from the next boot / is the "
                      "snapshot.\nThe current root is kept and can be restored the same way.")
                if input("Continue? [y/N] ").strip().lower() not in ("y", "yes", "j", "ja"):
                    return 1
            out = snapshot.rollback(args.id)
            print(f"Done. Reboot to use {args.id}. The old root is the subvolume "
                  f"{out['previous_root']} on the btrfs top level.")
            for p in out["carried_over"]:
                print(f"  {p}: its own subvolume, carried over as it is now")
            for p in out["not_carried_over"]:
                print(f"  {p}: NOT carried over (the snapshot has files there, or it is "
                      f"read-only or not root's alone); the current one is in "
                      f"{out['previous_root']}{p}")
        elif args.cmd == "check":
            r, s = snapshot.check_layout()
            print(f"ok: / is {r.root}, /.snapshots is {s.root} on {r.source}")
            for d in snapshot.missing_nested():
                print(f"note: {d} is not a subvolume of its own, so every snapshot of / "
                      "keeps a copy of it and a rollback takes it back (docs/bygglista.md, fas 0)")
    except snapshot.SnapshotError as exc:
        print(f"ai-snapshot: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
