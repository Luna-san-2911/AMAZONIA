# Requirements clarification

Plan one observable behavior at a time. Trace the public entry point and read its tests and callers. Write one
observable acceptance criterion with input, action and expected result.
Record a counterexample when applicable. Put unresolved choices in the
project plan's engineering questions, define overloaded terms in its
glossary, and record accepted constraints as decisions. Ask about material
choices that cannot be resolved from the repository. Link the task to a
coding proposal whose objective includes the agreed criterion and whose
protected checks can observe it. Resolve changes through a new proposal.

# Bug reproduction

Run the approved reproduction check on the unchanged base. Record a
distinctive failure signature, triggering input and expected behavior.
A missing dependency, collection error or timeout leaves reproduction
unconfirmed. Stop and report the environment blocker. If an appropriate
test is absent, propose a test-first change within scope. Preserve the
protected checks. Make the smallest repair, repeat the reproduction check,
and run the approved suite independently. Review the diff and cite both
the failing baseline receipt and the passing final receipt.

# Feature acceptance

Identify the public entry point and one new observable behavior. Check an
ordinary success case, a boundary and the existing behavior that should
survive. Agree on the acceptance check before implementation. Make the
narrowest change that satisfies it. Use the existing output checks when
the acceptance criterion concerns a generated artifact. Review the patch
against the agreed criterion and link the independent result to the plan.

# Behavior-preserving refactor

Establish the behavior to preserve with a passing baseline and list the
callers and invariants. Keep changes to API, data format or user-visible
behavior in a separate feature proposal. Refactor in a small patch and
rerun the same protected checks independently. Compare the diff and
results on both sides. If the baseline fails, record the blocker and
reproduce the fault before refactoring.

# Review and recovery

Review the exact patch against the agreed behavior. Trace changed branches
through callers and check equality boundaries, empty inputs, errors and
repeated use. For each finding give a location, concrete triggering input,
expected and actual behavior, and a regression check. Separate hypotheses
from observed failures. A passing test or replayable patch alone cannot
establish correctness. Reopen the receipt after interruption or any edit.
If evidence is stale, rerun the approved checks before relying on it.
Carry the current result or blocking finding into the project handoff.
