"""One resource calculation for reviewed Home tasks and Remote coding allocations."""
from dataclasses import dataclass

from .code import validate_exploration, validate_preflight, validate_reproduction
from .workspace_paths import verify_path_list


@dataclass(frozen=True)
class CodingBudget:
    timeout: int
    tests: list
    paths: list
    test_seconds: int
    repairs: int
    exploration: int
    reproduction: dict | None

    @property
    def rounds(self):
        return self.repairs + 1 + int(bool(self.reproduction))

    def reserve(self, used, repair):
        if not self.tests:
            return 0
        return self.test_seconds * (self.rounds - used) // self.rounds + 90 * (self.repairs - repair)


def coding_budget(*, write=False, timeout=600, preflight_tests=None, preflight_timeout=180,
                  max_preflight_repairs=1, verification_paths=None, exploration_seconds=0,
                  reproduction_test=None, limits=None):
    from .autonomy import SUPERVISED
    limits = limits or SUPERVISED
    if type(write) is not bool or type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Approved coding task must have a boolean write flag and bounded walltime")
    tests = validate_preflight(preflight_tests)
    paths = verify_path_list(verification_paths)
    if paths and not tests:
        raise ValueError("Verification paths require approved tests")
    if type(preflight_timeout) is not int or not 1 <= preflight_timeout <= 1200:
        raise ValueError("Invalid bounded preflight timeout")
    repairs = max_preflight_repairs
    if type(repairs) is not int or not 0 <= repairs <= limits.repairs_max:
        raise ValueError("At most three preflight repairs are allowed" if limits.repairs_max == 3
                         else f"At most {limits.repairs_max} preflight repairs are allowed")
    reproduction = validate_reproduction(reproduction_test, tests, write, preflight_timeout, repairs)
    budget = CodingBudget(timeout, tests, paths, preflight_timeout, repairs, exploration_seconds, reproduction)
    available = timeout - budget.reserve(0, 0)
    if tests and available < 30:
        raise ValueError("Reserve sufficient coding, repair and preflight time")
    if tests and preflight_timeout < 2 * budget.rounds:
        raise ValueError("Reserve at least two seconds per test round")
    validate_exploration(exploration_seconds, available, limits.exploration_max)
    return budget


def remote_coding_options(minutes, tests):
    # Keep one minute for scheduler setup and durable evidence. The direct
    # backend uses the same walltime as a worker limit within its estimate.
    if minutes < 3:
        raise ValueError("Code-agent job needs at least three minutes to preserve evidence")
    timeout = min(minutes * 60 - 60, 3600)
    repairs = 1 if timeout >= 180 else 0
    options = {"write": True, "preflight_tests": tests, "timeout": timeout,
               "max_preflight_repairs": repairs,
               "preflight_timeout": min(180, timeout - 90 * repairs - 30)}
    coding_budget(**options)
    return options
