"""Terminal-only `amazonia project set-tests|show-tests|clear-tests <project> [-- <argv>]`.

Writes the project default tests read by project_tests. Only cli and cli_internal import this
module: no tool, action, capability or chat command reaches it.
"""
import json
import sys
import time
from pathlib import Path

from .project_tests import COLLECTION, default_tests
from .storage import Blocked, ident


def set_tests(store, project, argv):
    """Set the default test command for a project."""
    from .code import validate_preflight
    key = ident(project)
    if not store.get('projects', key):
        raise Blocked('Register the repository first')
    tests = validate_preflight([list(argv)])
    record = {
        'project': key,
        'preflight_tests': tests,
        'set_at': time.time()
    }
    store.put(COLLECTION, key, record)
    return record


def add_parsers(sub):
    """Add the 'project' subcommand to the CLI."""
    parser = sub.add_parser(
        'project',
        help='Set a project default test command (trusted terminal only)'
    )
    parser.add_argument(
        'operation',
        choices=('set-tests', 'show-tests', 'clear-tests')
    )
    parser.add_argument('project')
    parser.add_argument(
        'argv',
        nargs='*',
        help='set-tests: the test command after --'
    )
    parser.add_argument(
        '--state',
        type=Path,
        default=Path.home() / '.amazonia'
    )


def cli(args):
    """CLI entry point for the project command."""
    from .storage import Store

    store = Store(args.state)
    if args.operation == 'show-tests':
        print(json.dumps(default_tests(store, args.project)))
        return 0

    if not (sys.stdin and sys.stdin.isatty()):
        raise Blocked('amazonia project ' + args.operation + ' needs an interactive terminal')

    if args.operation == 'clear-tests':
        question = 'Clear the default tests of ' + args.project + '?'
    else:
        if not args.argv:
            raise Blocked('Give the test command after --')
        question = ('Run ' + json.dumps(args.argv) +
                    ' as the default tests of ' + args.project +
                    ' in the offline sandbox?')
    try:
        answer = input(question + ' [y/N] ').strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ''
    if answer not in {'y', 'yes'}:
        raise Blocked('Nothing changed')

    if args.operation == 'clear-tests':
        key = ident(args.project)
        store.put(COLLECTION, key, {'project': key, 'preflight_tests': [], 'set_at': time.time()})
        print('Cleared')
        return 0

    # set-tests
    record = set_tests(store, args.project, args.argv)
    print('Default tests: ' + json.dumps(record['preflight_tests']))
    return 0
