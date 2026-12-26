"""`amazonia sessions`: the migration listing and the archive options (session_archive)."""
from __future__ import annotations

import json

from .session_archive import archive, archived, restore
from .session_status import survey


def cli(store, args):
    """`amazonia sessions` and its archive options; conflicting options are refused."""
    chosen = [name for name, on in (("--archive", args.archive is not None), ("--restore", bool(args.restore)),
                                    ("--archived", args.archived), ("--session", bool(args.session))) if on]
    if len(chosen) > 1:
        raise ValueError("Use only one of " + ", ".join(chosen))
    if args.all_unmigratable and args.archive != "":
        raise ValueError("--all-unmigratable goes with --archive and no session name")
    if args.force and not args.archive:
        raise ValueError("--force goes with --archive <session>")
    if args.include_uncertain and not args.all_unmigratable:
        raise ValueError("--include-uncertain goes with --archive --all-unmigratable")
    if args.yes and args.archive is None and not args.restore:
        raise ValueError("--yes goes with --archive or --restore")
    if args.restore:
        result = restore(store, args.restore, yes=args.yes)
    elif args.archive is not None:
        result = archive(store, args.archive, all_unmigratable=args.all_unmigratable,
                         include_uncertain=args.include_uncertain, yes=args.yes, force=args.force)
    elif args.archived:
        result = archived(store)
    else:
        result = survey(store, args.session)
    print(json.dumps(result, indent=2))
    return 0
