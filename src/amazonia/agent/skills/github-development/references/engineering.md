Plan one observable behavior at a time. Trace its public entry point and callers.
State the expected result, constraints and a counterexample. Resolve questions
from existing tests and docs first. Ask only about material unresolved choices.

Debug from the first failing check. Compare actual and expected results,
isolate one cause and name an observation that would disprove it. A missing
dependency, collection error or timeout leaves reproduction unconfirmed.
Report the blocker and request an approved environment fix before retrying.

For a defect, use the approved reproduction receipt on the unchanged base.
Prefer a narrow test with a distinctive failure signature. If no test exists,
propose a test-first change within scope. Never edit protected tests. Without
a failing run, explicitly report that reproduction remains unverified.
Make the smallest repair, rerun the same check, then run the approved suite.
Refactor only after passing and recheck after changes.

Review the diff against the agreed behavior. Trace changed branches through
callers and check equality boundaries, empty inputs, errors and repeated use.
For each finding give a location, concrete triggering input, expected and
actual behavior, and a regression check. Separate hypotheses from observed
failures. A passing test or replayable patch alone cannot establish correctness.
