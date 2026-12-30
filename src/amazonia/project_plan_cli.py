"""`amazonia project-plan`: view, save or hand off a project plan from the terminal."""
from __future__ import annotations

import json


def project_plan_command(args):
    from .actions import Actions
    from .home import Home
    from .installation import vault_path
    from .project_plan import MAX_PLAN_BYTES, plan_view, save_plan
    if (args.apply is None) != (args.expect is None):
        raise ValueError("Use --apply and --expect together")
    if (args.handoff and args.apply) or (args.include_notes and not args.handoff):
        raise ValueError("Use --handoff independently of --apply and --include-notes only with --handoff")
    home = Home(args.state, vault_path(args.state))
    try:
        actions = Actions(home)
        if args.handoff:
            from .project_handoff import handoff
            print(handoff(actions, args.project, include_notes=args.include_notes), end="")
            return 0
        if args.apply:
            with args.apply.open("rb") as source:
                raw = source.read(MAX_PLAN_BYTES + 1)
            if len(raw) > MAX_PLAN_BYTES:
                raise ValueError("Project plan file exceeds the byte limit")
            result = save_plan(actions, args.project, json.loads(raw.decode("utf-8-sig")),
                               expected=args.expect)
        else:
            result = plan_view(actions, args.project)
        print(json.dumps(result, indent=2))
        return 0
    finally:
        home.ssh_sessions.close()
