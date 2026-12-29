"""One public chat interface, narrow internal commands for installed workers."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from . import __version__, action_effects, inspect_roots_cli, project_tests_cli, remote_login, worker_settle
from .cli_internal import internal_command as _internal_command
from .storage import Blocked, Store


def parse():
    parser = argparse.ArgumentParser(prog="amazonia")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("setup", "sandbox-check"):
        help_text = {"setup": "Configure accounts and verify Home readiness",
                     "sandbox-check": "Probe the operator-installed test sandbox"}
        p = sub.add_parser(name, help=help_text[name])
        p.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    sub.choices["setup"].add_argument("component", nargs="?", choices=("model", "obsidian", "github", "entire", "status", "sandbox"), default=None)
    ssh = sub.add_parser("ssh", help="Configure key-based SSH and install an HPC Remote")
    ssh.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    ssh_options = ssh.add_mutually_exclusive_group()
    ssh_options.add_argument("--check", metavar="ALIAS", help="Verify a saved SSH profile and Remote readiness")
    ssh_options.add_argument("--python", metavar="PATH", help="Use an absolute remote bootstrap Python path")
    install = sub.add_parser("install", help="Install independent Home components")
    install.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    install.add_argument("--with-evolution", action="store_true",
                         help="Install or upgrade the optional isolated ShinkaEvolve environment")
    egin = sub.add_parser("install-egin", help="Install the pinned Egin binary; on HPC use a compute allocation")
    egin.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    egin.add_argument("--reinstall", action="store_true",
                      help="Replace a verified binary; chats bound to the old binary digest stop working")
    egin.add_argument("--prebuilt", type=Path, help=argparse.SUPPRESS)  # P5.2: staged by Home
    egin.add_argument("--no-build", action="store_true", help=argparse.SUPPRESS)
    check = sub.add_parser("model-check", help="Test one Egin model using a synthetic tool call")
    check.add_argument("model")
    check.add_argument("--allow-external", action="store_true", help="Allow potentially billable external inference")
    check.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    stop = sub.add_parser("cancel-investigation", help="Stop an approved batch at its next safe boundary")
    stop.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    stop.add_argument("--session", required=True)
    stop.add_argument("proposal")
    watcher = sub.add_parser("supervise-campaign", help="Monitor and recover an approved campaign within its budget")
    watcher.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    watcher.add_argument("campaign")
    watcher.add_argument("--polls", type=int, default=60)
    projects = sub.add_parser("projects", help="Inspect authorized project owners; --refresh checks Remotes")
    projects.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    projects.add_argument("--refresh", action="store_true")
    plan = sub.add_parser("project-plan", help="Read or replace an operator-owned local project plan")
    plan.add_argument("project")
    plan.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    plan.add_argument("--apply", type=Path, help="Read the replacement plan from a local JSON file")
    plan.add_argument("--expect", type=int, help="Required current revision when replacing a plan")
    plan.add_argument("--handoff", action="store_true", help="Print a scoped text handoff")
    plan.add_argument("--include-notes", action="store_true", help="Include reviewed decision and question text")
    sessions = sub.add_parser("sessions", help="Inspect independent Home conversation sessions")
    sessions.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    sessions.add_argument("--session", default="", help="Show one named session")
    sessions.add_argument("--archive", nargs="?", const="", metavar="SESSION",
                          help="Move aside a chat that cannot migrate (dry run unless --yes)")
    sessions.add_argument("--all-unmigratable", action="store_true", help="With --archive: every such chat")
    sessions.add_argument("--include-uncertain", action="store_true",
                          help="With --all-unmigratable: also chats whose last step may have had an effect")
    sessions.add_argument("--restore", metavar="ARCHIVE_ID", help="Put an archived chat back (dry run unless --yes)")
    sessions.add_argument("--force", action="store_true",
                          help="With --archive SESSION: archive an idle chat that could run, to free its name")
    sessions.add_argument("--archived", action="store_true", help="List archived chats")
    sessions.add_argument("--stuck", action="store_true", help="List only chats that need attention")
    sessions.add_argument("--yes", action="store_true", help="Archive or restore instead of reporting")
    trace = sub.add_parser("trace", help="Show per-step timing, tokens, tool errors and context, read-only")
    trace.add_argument("session", help="Home session ID or Egin checkpoint ID (see amazonia sessions)")
    trace.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    trace.add_argument("--json", action="store_true", help="Print the full report as JSON")
    trace.add_argument("--last", type=int, default=None, help="Show only the newest N steps")
    hub = sub.add_parser("hub", help="Serve the local Home supervision interface")
    hub.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    hub.add_argument("--port", type=int, default=0, help="Loopback port (default: select an available port)")
    artifact = sub.add_parser("inspect-artifact", help="Inspect an image or PDF on this computer")
    artifact.add_argument("path", type=Path)
    artifact.add_argument("--page", type=int, default=1)
    artifact.add_argument("--preview", action="store_true", help="Include a small luminance grid")
    artifact.add_argument("--text", action="store_true", help="Extract bounded text from the selected PDF page")
    models = sub.add_parser("models", help="List Ollama models available to select")
    models.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    models.add_argument("--provider", choices=("ollama-cloud", "ollama-local"), default=None)
    selected = sub.add_parser("use-model", help="Select and save the default model")
    selected.add_argument("model", help="model ID or provider:model")
    selected.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    chat = sub.add_parser("chat", help="Talk to AMAZONIA Home")
    chat.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    chat.add_argument("--vault", type=Path, default=None)
    chat.add_argument("--model", default=os.environ.get("AMAZONIA_MODEL"))
    chat.add_argument("--plain", action="store_true", help="Disable colors and live cursor updates")
    run = sub.add_parser("run", help="Run one Home turn headless, events as JSON lines on stdout")
    run.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    run.add_argument("--session", required=True, help="Home conversation ID (see amazonia sessions)")
    run.add_argument("--model", default=os.environ.get("AMAZONIA_MODEL"))
    run.add_argument("--events", choices=("jsonl",), default="jsonl")
    run.add_argument("--continue", dest="continue_slices", type=int, default=None, metavar="N",
                     help="Let a spent turn budget go on by itself for up to N slices (default: the limits "
                          "set with amazonia autonomy continue, else none)")
    run.add_argument("--hours", type=float, default=None, help="With --continue: most hours of continuation")
    run.add_argument("prompt", nargs="?", help="The user message, or - to read it from stdin")
    acp = sub.add_parser("acp", help="Serve AMAZONIA as an Agent Client Protocol (v1) agent on stdio")
    acp.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    acp.add_argument("--model", default=os.environ.get("AMAZONIA_MODEL"))
    acp.add_argument("--env-file", type=Path, default=os.environ.get("AMAZONIA_ENV_FILE") or None,
                     help="Private (mode 600) file of export NAME=value credential lines to load first")
    continuation = sub.add_parser("resume-turn", help="Continue a saved Home turn for one bounded slice")
    continuation.add_argument("session")
    continuation.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    continuation.add_argument("--steps", required=True, type=int)
    continuation.add_argument("--seconds", required=True, type=int)
    autonomy = sub.add_parser("autonomy", help="Show, grant or revoke offline workspace autonomy, class grants and continuation limits")
    autonomy.add_argument("operation", choices=["show", "grant", "revoke", "continue"])
    autonomy.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    autonomy.add_argument("--class", dest="classes", help="Effect classes to grant or revoke, e.g. read,local-write")
    autonomy.add_argument("--session", help="The one AMAZONIA chat session a grant applies to")
    autonomy.add_argument("--all-sessions", action="store_true", help="Grant for every chat session")
    autonomy.add_argument("--days", type=int, default=30, help="Grant lifetime in days (1-90, default 30)")
    autonomy.add_argument("--slices", type=int, help="continue: most automatic continuation slices (1-50)")
    autonomy.add_argument("--hours", type=float, help="continue: most hours of automatic continuation (0.1-24)")
    autonomy.add_argument("--revoke", action="store_true", help="continue: remove the default limits")
    approve = sub.add_parser("approve", help="Approve a pending proposal of another session from this terminal")
    approve.add_argument("proposal", nargs="?", default="", help="Proposal ID (see --list)")
    approve.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    approve.add_argument("--session", default="", help="The proposal's session (default: read from the proposal)")
    approve.add_argument("--list", action="store_true", help="List pending proposals of every session")
    covered = sub.add_parser("covered-route", help="Show, declare or revoke a paid route for unattended queue slices")
    covered.add_argument("operation", choices=["show", "declare", "revoke"])
    covered.add_argument("model", nargs="?", default="", help="Model selection, e.g. ollama-cloud:gemma4:31b, or an ID from show")
    covered.add_argument("--all", action="store_true", help="Revoke every declared route")
    covered.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    covered.add_argument("--max-steps", type=int, help="Most steps one queued session may use (1-10000)")
    covered.add_argument("--max-hours", type=int, help="Most hours one queued session may use (1-24)")
    covered.add_argument("--yes", action="store_true", help="Confirm without a prompt (scripts only)")
    queue = sub.add_parser("turn-queue", help="Supervise a bounded continuation on a local or covered route")
    queue.add_argument("operation", choices=["enqueue", "tick", "show", "pause", "continue", "cancel", "schedule", "clear"])
    queue.add_argument("session")
    queue.add_argument("--reconciled", action="store_true", help="clear: the uncertain slice was reconciled with /work")
    queue.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    for limit in ("steps", "seconds", "hours", "polls", "interval"):
        queue.add_argument("--" + limit, type=int)
    session_options = chat.add_mutually_exclusive_group()
    session_options.add_argument("--session", default=None,
                                 help="Stable ID for this conversation (default: default)")
    session_options.add_argument("--new-session", action="store_true", help="Generate an independent session ID for this terminal")
    remote_login.add_parsers(sub)
    inspect_roots_cli.add_parsers(sub)
    action_effects.add_parsers(sub)
    worker_settle.add_parsers(sub)
    project_tests_cli.add_parsers(sub)
    sub.add_parser("_evolve", help=argparse.SUPPRESS).add_argument("--work", type=Path, required=True)
    for name in ("_rpc", "_configure", "_discover", "_controller", "_project_controller", "_agent_step", "_recover_dependency", "_preflight", "_register_input", "_scientific_qc", "_evolution_tick"):
        p = sub.add_parser(name, help=argparse.SUPPRESS)
        p.add_argument("--state", type=Path, required=True)
        if name in ("_controller", "_agent_step", "_recover_dependency", "_preflight"):
            p.add_argument("--campaign", required=True)
        if name == "_project_controller":
            p.add_argument("--project", required=True)
        if name in ("_agent_step", "_recover_dependency", "_preflight"):
            p.add_argument("--step", required=True)
        if name == "_register_input":
            p.add_argument("--key", required=True)
        if name == "_scientific_qc":
            p.add_argument("--campaign", required=True)
    return parser.parse_args()


def _inspect(args):
    """Local inspection: sessions with their migration status, per-step traces; and the session archive."""
    if args.command == "trace":
        from .trace import trace_command
        print(trace_command(args.state, args.session, as_json=args.json, last=args.last))
        return 0
    from .sessions_cli import cli
    return cli(Store(args.state), args)


def main():
    args = parse()
    try:
        if args.command == "model-check":
            from .model_probe import probe
            result = probe(Store(args.state), args.model, allow_external=args.allow_external)
            print(json.dumps(result, indent=2))
            return 0 if result["status"] == "verified" else 1
        if args.command == "inspect-artifact":
            from .artifact_inspection import inspect_file
            print(json.dumps(inspect_file(args.path.expanduser(), page=args.page, preview=args.preview,
                                          include_text=args.text), indent=2))
            return 0
        if args.command == "hub":
            from .hub import serve
            if not 0 <= args.port <= 65535:
                raise ValueError("Choose a port between 0 and 65535")
            return serve(Store(args.state), args.port)
        if args.command in {"sessions", "trace"}:
            return _inspect(args)
        if args.command == "cancel-investigation":
            from .investigation_plan import cancel
            print(json.dumps(cancel(Store(args.state), args.session, args.proposal)))
            return 0
        if args.command == "supervise-campaign":
            from .campaign_watch import supervise
            from .home import Home
            from .installation import vault_path
            home = Home(args.state, vault_path(args.state))
            try:
                print(json.dumps(supervise(home, args.campaign, args.polls)))
                return 0
            finally:
                home.ssh_sessions.close()
        if args.command == "approve":
            from .approve_cli import approve_command
            return approve_command(args)
        if args.command == "acp" and args.env_file:
            from .env_file import load
            loaded = load(args.env_file)  # before anything reads the environment; values are never printed
            if loaded["rejected"]:
                print(f"AMAZONIA: ignored {loaded['rejected']} line(s) of the env file that are not credentials.",
                      file=sys.stderr)
            if not args.model:
                args.model = os.environ.get("AMAZONIA_MODEL")
        if args.command == "autonomy":
            from . import autonomy as workspace, class_grants
            store = Store(args.state)
            if args.operation == "continue":
                return workspace.continue_cli(args, store)
            if args.operation != "show" and not args.classes:
                workspace.set_workspace(store, args.operation == "grant")
            return class_grants.cli(args, store)
        if args.command == "covered-route":
            from .covered_routes import cli as covered_route
            return covered_route(args)
        if args.command == "turn-queue":
            from .turn_queue import cli
            return cli(args)
        if args.command == "resume-turn":
            from .home import Home
            from .installation import vault_path
            from .turn_continuation import resume
            home = Home(args.state, vault_path(args.state))
            try:
                result = resume(home, args.session, steps=args.steps, seconds=args.seconds)
                print(json.dumps(result, ensure_ascii=True))
                return 0
            finally:
                home.ssh_sessions.close()
        if args.command == "project-plan":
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
        if args.command == "projects":
            from .home import Home
            from .installation import vault_path
            home = Home(args.state, vault_path(args.state))
            try:
                rows = home.projects(refresh=args.refresh, connect=args.refresh)
                print(json.dumps(rows, indent=2))
            finally:
                home.ssh_sessions.close()
            return int(any("refresh_error" in row for row in rows))
        if args.command == "install":
            from .installation import install
            return install(args.state, with_evolution=args.with_evolution)
        if args.command == "install-egin":
            from .remote_egin import cli_install
            return cli_install(args)
        if args.command == "ssh":
            from .ssh_onboarding import check_remote, setup_remote
            if args.check is not None:
                return check_remote(args.state, args.check)
            return setup_remote(args.state, python=args.python)
        if args.command in {"setup", "chat", "run", "acp", "sandbox-check", "models", "use-model"}:
            from .onboarding import setup, load_home
            if args.command == "sandbox-check":
                from .sandbox import inspect
                print(json.dumps(inspect()))
                return 0
            if args.command == "setup":
                if args.component == "sandbox":
                    from .setup_steps import DOCKER_HINT, prepare_sandbox
                    if not prepare_sandbox(Store(args.state)):
                        raise Blocked(DOCKER_HINT)
                    print("Offline test sandbox prepared")
                    return 0
                from .account_setup import all_accounts, obsidian, github, entire, summary
                if args.component == "model":
                    result = setup(args.state)
                    if result:
                        return result
                    from .onboarding import verify_runtime
                    return verify_runtime(args.state, probe_provider=True)
                if args.component == "obsidian":
                    return 0 if obsidian(args.state) in {"local-only", "connected: sync not enabled"} else 1
                if args.component == "github":
                    return 0 if github(args.state) == "connected" else 1
                if args.component == "entire":
                    return 0 if entire(args.state) == "login completed; project not enabled" else 1
                if args.component == "status":
                    summary(args.state)
                    return 0
                return all_accounts(args.state)
            if args.command == "models":
                from .onboarding import model_list
                return model_list(args.state, args.provider)
            if args.command == "use-model":
                from .onboarding import switch_model
                return switch_model(args.state, args.model)
            args.model = load_home(args.state, args.model)
        if args.command == "run":
            from .chat import _tolerant_output
            from .headless import read_prompt, run_turn
            from .home import Home
            from .installation import vault_path
            prompt = read_prompt(args.prompt or "", sys.stdin)
            _tolerant_output()
            home = Home(args.state, vault_path(args.state))
            try:
                return run_turn(home, model=args.model, session=args.session, prompt=prompt,
                                out=sys.stdout, err=sys.stderr, continue_slices=args.continue_slices,
                                continue_hours=args.hours)
            finally:
                home.ssh_sessions.close()
        if args.command == "acp":
            from .acp import serve
            from .home import Home
            from .installation import vault_path
            home = Home(args.state, vault_path(args.state))
            try:
                return serve(home, model=args.model)
            finally:
                home.ssh_sessions.close()
        if args.command == "chat":
            from .home import Home
            from .chat import chat
            from .installation import vault_path
            home = Home(args.state, args.vault or vault_path(args.state))
            if args.new_session:
                from .session_registry import new_session_id
                args.session = new_session_id()
                print("AMAZONIA session ID: " + args.session)
            elif args.session is None:
                args.session = "default"
            try:
                return chat(home, model=args.model, session=args.session, plain=args.plain)
            finally:
                home.ssh_sessions.close()
        return _internal_command(args)
    except (Blocked, ValueError, KeyError, TypeError, OSError, __import__("subprocess").SubprocessError) as exc:
        print(f"AMAZONIA: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
