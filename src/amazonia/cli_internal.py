"""Dispatch of the narrow internal commands for installed workers (moved from cli.py, unchanged)."""
from __future__ import annotations

import json
import sys

from . import __version__, PROTOCOL, action_effects, inspect_roots_cli, project_tests_cli, remote_login, worker_settle
from .storage import Blocked, Store


def read_request():
    raw = sys.stdin.buffer.read(500_001)
    if len(raw) > 500_000:
        raise Blocked("Request too large")
    return json.loads(raw)


def internal_command(args):
    if args.command in remote_login.COMMANDS:
        return remote_login.cli(args)
    if args.command == "inspect":  # terminal-only extra inspect_local roots (R39 F1.3)
        return inspect_roots_cli.cli(args)
    if args.command == "code-task":  # terminal-only: the owner settles a stuck worker run
        return worker_settle.cli(args)
    if args.command == "project":  # terminal-only: the owner sets a project's default tests
        return project_tests_cli.cli(args)
    if args.command == "actions":  # read-only effect-class table (R39 F2.1)
        return action_effects.cli(args)
    if args.command == "_evolve":  # no Home store in the worker (R38 P5.7)
        from .evolution import worker_main
        print(json.dumps(worker_main(args.work)))
        return 0
    from .remote import configure, config_for, dispatch, run_controller
    store = Store(args.state)
    if args.command == "_rpc":
        try:
            response = {"ok": True, "result": dispatch(store, read_request())}
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            response = {"ok": False, "error": str(exc)}
        installed = store.get("host", "config", {})
        schema = store.get("host", "state_schema", {})
        print(json.dumps({"protocol": PROTOCOL, "version": __version__,
                          "revision": installed.get("revision"),
                          "headquarters_id": installed.get("headquarters_id"),
                          "state_schema": schema.get("version"), **response}))
        return 0
    if args.command == "_configure":
        print(json.dumps(configure(store, read_request())))
        return 0
    if args.command == "_discover":
        from .discovery import refresh
        print(json.dumps(refresh(store, config_for(store))))
        return 0
    if args.command == "_evolution_tick":
        from .evolution import tick_due
        print(json.dumps(tick_due(store)))
        return 0
    if args.command == "_scientific_qc":
        from .scientific_qc import run_qc
        print(json.dumps(run_qc(store, config_for(store), args.campaign)))
        return 0
    if args.command == "_register_input":
        from .inputs import run_registration
        print(json.dumps(run_registration(store, args.key, config_for(store))))
        return 0
    if args.command == "_preflight":
        from .preflight import run_step_preflight
        print(json.dumps(run_step_preflight(store, args.campaign, args.step)))
        return 0
    if args.command == "_recover_dependency":
        from .dependency_recovery import run_recovery
        run_recovery(store, args.campaign, args.step)
        return 0
    if args.command == "_agent_step":
        from .remote import run_agent_step
        print(json.dumps(run_agent_step(store, args.campaign, args.step)))
        return 0
    if args.command == "_project_controller":
        from .project_runtime import run_controller as project_controller
        status = project_controller(store, args.project)
        print(status)
        return 0 if status in {"completed", "waiting_science", "paused", "successor_pending"} else 1
    if args.command == "_controller":
        state = run_controller(store, args.campaign)
        print(state)
        return 0 if state in {"technical_complete", "paused"} else 1
