"""Per-project default tests, set only in a trusted terminal:
amazonia project set-tests <project> -- <argv>.
A code_task proposal with write true and no preflight_tests gets the project's
default at propose time, so the approval fingerprint covers it and the proposal
shows it. The default is added only when the isolated test runtime is available
and the coding budget accepts it; otherwise the proposal keeps no tests and
shows a note. No tool, action, capability or chat command can set it: the setter is
project_tests_cli, which only the CLI imports.
"""
from .storage import Blocked, ident

COLLECTION = 'project_tests'


def default_tests(store, project):
    """Return the default test command list for a project, or empty list."""
    if not isinstance(project, str):
        return []
    try:
        key = ident(project)
    except (Blocked, ValueError, TypeError):
        return []
    record = store.get(COLLECTION, key)
    tests = record.get('preflight_tests') if isinstance(record, dict) else None
    if isinstance(tests, list) and tests:
        return [list(argv) for argv in tests]
    return []


def with_default_tests(store, parameters):
    """Return parameters with project default tests added if conditions met."""
    # Return unchanged if not a write task, or if tests already set, or reproduction test set
    if not parameters.get('write'):
        return parameters
    if parameters.get('preflight_tests'):
        return parameters
    if parameters.get('reproduction_test'):
        return parameters

    tests = default_tests(store, parameters.get('project'))
    if not tests:
        return parameters

    from .managed_code import test_runtime_available
    if not test_runtime_available(store):
        return parameters

    candidate = {**parameters, 'preflight_tests': tests}
    from .budgets import coding_budget
    from .autonomy import workspace_limits

    limits = workspace_limits(store)[0]
    # Extract only the keys that are present in candidate
    budget_kwargs = {
        name: candidate[name]
        for name in (
            'write', 'timeout', 'preflight_tests', 'verification_paths',
            'preflight_timeout', 'max_preflight_repairs', 'reproduction_test',
            'exploration_seconds'
        )
        if name in candidate
    }
    try:
        coding_budget(limits=limits, **budget_kwargs)
    except (Blocked, ValueError, TypeError):
        return parameters
    return candidate


def tests_note(store, action, parameters):
    """Return a note if default tests were not added due to sandbox or budget."""
    if action != 'code_task':
        return {}
    if not parameters.get('write'):
        return {}
    if parameters.get('preflight_tests'):
        return {}
    if not default_tests(store, parameters.get('project')):
        return {}
    return {
        'tests_note': (
            'Project default tests were not added: the isolated test sandbox '
            'was unavailable or the test budget did not fit when this was '
            'proposed. Nothing will run tests for this task.'
        )
    }
