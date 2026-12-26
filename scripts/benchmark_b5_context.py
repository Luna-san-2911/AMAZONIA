"""B5 run-store model context (R38 P3.6), loaded by scripts/benchmark_b3.py.

A new NaviGator Nemotron checkpoint pins `context_ceiling` from the `model_contexts` record in
its own store, and `output_limit` from route_context.OUTPUT_LIMITS (R38 P3.1, P3.4). A B5 run
store starts empty, so without the record every run would pin 32,768. `freeze` therefore
reads the route's `/v1/models` once through the frozen source's own writer
(`route_context.observe`), keeps the record in the plan, and every planned run writes that
record into its fresh store under the same category and key before the Egin session exists.

Both arms get the record: the minimal arm swaps only instructions.md and runs the same
non-Home EginSession on the same route, so it pins the same ceiling and cap. Neither arm is a
Home session. All helpers take the frozen modules explicitly; nothing here imports amazonia.
"""
from pathlib import Path
import tempfile

ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
# What a new NaviGator Nemotron chat pins at the phase-3 source; a plan measures exactly this.
EXPECTED = {"context_ceiling": 131072, "output_limit": 8192}


def applies(rc):
    """Whether the frozen source pins per-route context for the benchmark route."""
    return rc is not None and ROUTE in getattr(rc, "CEILINGS", {})


def probe(rc, storage, folder):
    """One authorized GET of the route's model list, written by the frozen route_context.observe.

    Returns the plan's `model_context`; raises before a plan exists if the record is missing
    or would not give EXPECTED pins."""
    store = storage.Store(Path(folder))
    try:
        outcome = rc.observe(store, ROUTE)
    except Exception as exc:  # Blocked: unreachable, HTTP error or missing key; no secret in it
        raise RuntimeError(f"Model list probe failed ({type(exc).__name__}: {exc})") from None
    record = rc.stored_record(store, ROUTE)
    if (outcome or {}).get("status") != "reported" or not record:
        raise RuntimeError("Model list gave no usable context length: " + str((outcome or {}).get("status")))
    context = {"selection": ROUTE, "record": record, "pins": dict(EXPECTED)}
    check_new_session(rc, storage, context, folder=Path(folder).parent)
    return context


def write_record(rc, storage, store, context):
    """Write the plan's record into a run store exactly where observe writes it."""
    store.put(rc.CATEGORY, storage.digest(context["selection"]), context["record"])


def new_session_pins(rc, store, selection):
    """The pins the frozen runtime gives a checkpoint created now in `store`."""
    return rc.session_settings(store, selection, None, {})[1]


def check_new_session(rc, storage, context, *, store=None, selection=None, folder=None):
    """Write the record and refuse unless a new checkpoint would pin the plan's pins.

    Without `store` this runs in a throwaway store under `folder`, before any intent or model call."""
    selection = selection or context["selection"]
    if selection != context["selection"]:
        raise RuntimeError("Benchmark route differs from the plan's model_contexts route")
    if store is None:
        with tempfile.TemporaryDirectory(dir=folder) as scratch:
            return check_new_session(rc, storage, context, store=storage.Store(Path(scratch)),
                                     selection=selection)
    write_record(rc, storage, store, context)
    pins = new_session_pins(rc, store, selection)
    if pins != context["pins"] or pins != EXPECTED:
        raise RuntimeError(f"New checkpoint would pin {pins}, not {EXPECTED}; the run would not measure "
                           "the NaviGator context; refusing before any model call")
    return pins


def checkpoint_pins(state):
    state = state if isinstance(state, dict) else {}
    return {key: state.get(key) for key in EXPECTED}


def check_checkpoint(state, context):
    """After the run: the Egin checkpoint itself must carry the plan's pins."""
    pins = checkpoint_pins(state)
    if pins != context["pins"]:
        raise RuntimeError(f"Run checkpoint pinned {pins}, not {context['pins']}; see b3.json")
    return pins
