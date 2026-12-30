"""R40: one objective carried across many automatic slices with a small context, fake runner only.

200 model steps, 20 KB tool results and a context budget far below the transcript: the three
compaction tiers must keep the run going without a Blocked, the ledger must keep the objective and
the slice count, a proposal made mid-run must stop the continuation, and every event on the way must
be schema-valid. No model, no network, no Egin binary: the runner is a function.
"""
from __future__ import annotations

import json

import pytest

from amazonia import auto_continue as ac, events as ev
from amazonia.actions import Actions
from amazonia.autonomy import ContinuationLimits
from amazonia.chat_engine import ChatEngine
from amazonia.continuation_view import slice_usage
from amazonia.egin_runtime import EginSession, TurnBudgetExhausted
from amazonia.process import Result
from amazonia.task_ledger import ledger
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures: placeholder Egin binary, Home
from r40.test_r40_events import rpc_call

SESSION = "long-run"
MODEL = "ollama-local:fixture"
OBJECTIVE = "Audit all 200 campaign logs and report which ones failed"
STEPS, BIG, SMALL = 200, 20_000, 1_000
FAN_OUT_AT, FAN_OUT = 120, 6  # one step with six 20 KB results at once: more than the whole budget alone


def exchange(step, sizes):
    """The messages Egin appends for one step: one assistant row with N calls and N tool results."""
    calls = [{"id": f"c{step}-{k}", "type": "function",
              "function": {"name": "amazonia__ping", "arguments": json.dumps({"note": str(step)})}}
             for k in range(len(sizes))]
    rows = [{"role": "assistant", "content": f"step {step}", "tool_calls": calls}]
    rows += [{"role": "tool", "tool_call_id": f"c{step}-{k}",
              "content": f"RESULT-{step}-{k} " + "log line " * (size // 9)} for k, size in enumerate(sizes)]
    return rows


class Run:
    """A fake Egin whose every step makes tool calls until STEPS steps have run in total."""

    def __init__(self, home, binary, *, on_step=None):  # noqa: F811
        self.home, self.steps, self.on_step, self.payloads = home, 0, on_step, []

        def ping(note: str) -> str:
            """Fixture capability."""
            return "pong " + note

        self.agent = EginSession(home.store, SESSION, MODEL, "", [ping], runner=self._runner, local_session=True)

    def _runner(self, argv, **kwargs):
        payload = json.loads(kwargs["data"])
        self.payloads.append(payload)
        self.steps += 1
        step = self.steps
        assert not rpc_call(kwargs["env"], "ping", {"note": str(step)})["isError"]
        if self.on_step:
            self.on_step(step)
        sizes = [BIG] * FAN_OUT if step == FAN_OUT_AT else [BIG if step % 6 == 1 else SMALL]
        messages = payload["messages"] + ([{"role": "user", "content": payload["message"]}]
                                          if payload.get("message") else []) + exchange(step, sizes)
        done = step >= STEPS
        if done:
            messages.append({"role": "assistant", "content": "All 200 logs audited"})
        return Result(0, json.dumps({"result": {
            "messages": messages, "events": [{"type": "done", "text": "All 200 logs audited"}] if done else [],
            "stats": {"input_tokens": 10, "output_tokens": 2}, "status": "done" if done else "running"}}) + "\n", "")


def drive(home, run, limits=ContinuationLimits(10, 2)):
    """What `amazonia run --continue` does: one slice through the engine, then the continuation loop."""
    seen = []
    bus = ev.EventBus(SESSION, seen.append)
    engine = ChatEngine(home, run.agent, Actions(home), SESSION)
    try:
        engine.run_turn(OBJECTIVE, bus)
        return seen, bus, None, "done"
    except TurnBudgetExhausted:
        pass
    reply, reason, _ = ac.continue_turn(run.agent, limits, store=home.store, session=SESSION, model=MODEL, bus=bus)
    return seen, bus, reply, reason


def usage(home):
    return home.store.get("egin_sessions", SESSION)["context_usage"]


@pytest.fixture
def small_context(home):  # noqa: F811
    """A 12 288-token window: about 24 KB of budget, so one 20 KB result nearly fills it."""
    home.store.put("runtime", "context_limits", {MODEL: {"tokens": 12288}})


@pytest.fixture
def roomier_context(home):  # noqa: F811
    """The shipped 32 768-token window (about 80 KB): old results age out through tier 1 first."""
    home.store.put("runtime", "context_limits", {MODEL: {"tokens": 32768}})


def test_200_steps_in_slices_use_every_tier_and_never_block(home, binary, roomier_context):  # noqa: F811
    run = Run(home, binary)
    seen, bus, reply, reason = drive(home, run)
    state = home.store.get("egin_sessions", SESSION)
    assert reason == "done" and reply["text"] == "All 200 logs audited"
    assert run.steps == STEPS and bus.errors == 0
    context = state["context_usage"]
    assert context["tier1_clears"] >= 1 and context["compactions"] >= 1
    # Tier 3: the six-result step is far over the budget, so its results were archived whole.
    fan_out = [p for p in run.payloads if any(r.get("tool_call_id", "").startswith(f"c{FAN_OUT_AT}-")
                                              for r in p["messages"])]
    assert fan_out, "the step after the fan-out saw it"
    stubs = [r["content"] for r in fan_out[0]["messages"]
             if r.get("tool_call_id", "").startswith(f"c{FAN_OUT_AT}-")]
    assert len(stubs) == FAN_OUT and all(len(text) < 2_000 for text in stubs)  # cut to an excerpt each
    # ... and the whole results are still recallable from an archive.
    archived = json.dumps([home.store.get("context_archives", key) for key in state["archives"]])
    assert all(f"RESULT-{FAN_OUT_AT}-{k} " in archived for k in range(FAN_OUT))
    # Every step input stayed inside the input budget.
    budget = context["input_budget_bytes"]
    assert max(len(json.dumps(p["messages"])) for p in run.payloads) <= budget


def test_the_ledger_keeps_the_objective_and_counts_every_slice(home, binary, roomier_context):  # noqa: F811
    run = Run(home, binary)
    drive(home, run)
    state = home.store.get("egin_sessions", SESSION)
    slices = slice_usage(home.store, SESSION)
    assert slices >= 6  # 200 steps at 30 per slice, the first slice not counted
    shown = ledger(state, home.store, SESSION)
    assert shown["slices"] == slices
    assert OBJECTIVE in json.dumps(shown) or OBJECTIVE in json.dumps(state["anchors"])
    assert any(OBJECTIVE in str(row.get("content")) for row in state["messages"] if row.get("role") == "user") \
        or OBJECTIVE in json.dumps(state.get("anchors", []))
    # The capsule of the last compaction still carries the objective as the first user request.
    texts = [row["content"] for row in state["messages"] if isinstance(row.get("content"), str)]
    assert any(OBJECTIVE in text for text in texts)


def test_a_window_below_one_result_still_never_blocks(home, binary, small_context):  # noqa: F811
    run = Run(home, binary)
    seen, bus, reply, reason = drive(home, run)
    assert reason == "done" and run.steps == STEPS and bus.errors == 0
    assert usage(home)["compactions"] >= 1
    assert max(len(json.dumps(p["messages"])) for p in run.payloads) <= usage(home)["input_budget_bytes"]


def test_the_event_stream_is_schema_valid_throughout(home, binary, roomier_context):  # noqa: F811
    run = Run(home, binary)
    seen, bus, _, reason = drive(home, run)
    assert reason == "done" and bus.errors == 0
    for event in seen:
        ev.validate(event)
    seqs = [e["seq"] for e in seen]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    kinds = [e["type"] for e in seen]
    assert kinds.count("slice_ended") >= 6 and "compacted" in kinds
    assert kinds.count("tool_started") == kinds.count("tool_finished") == STEPS
    assert kinds.count("model_waiting") == STEPS
    assert [e["reason"] for e in seen if e["type"] == "slice_ended"][-1] == "done"
    assert all(e["ok"] for e in seen if e["type"] == "tool_finished")


def test_a_proposal_made_mid_run_stops_the_continuation(home, binary, roomier_context):  # noqa: F811
    made = {}

    def propose(step):
        if step == 75 and "rec" not in made:
            made["rec"] = Actions(home).propose("remember", {"project": "coffee", "text": "note"}, SESSION)

    run = Run(home, binary, on_step=propose)
    seen, bus, reply, reason = drive(home, run)
    assert reply is None and reason == "pending_proposal"
    assert 75 <= run.steps < STEPS and run.steps % 30 == 0  # it stops at the slice boundary after the proposal
    assert Actions(home).get(made["rec"]["id"], SESSION)["status"] == "pending"
    state = home.store.get("egin_sessions", SESSION)
    assert state["status"] == "running" and OBJECTIVE in json.dumps(state["messages"])
    assert ledger(state, home.store, SESSION)["slices"] == slice_usage(home.store, SESSION)
    for event in seen:
        ev.validate(event)
    # Approving nothing changes nothing: the next slice would be the owner's decision.
    assert run.steps == len(run.payloads)


def test_a_spent_limit_stops_with_the_checkpoint_kept_and_resumable(home, binary, roomier_context):  # noqa: F811
    run = Run(home, binary)
    seen, bus, reply, reason = drive(home, run, ContinuationLimits(2, 2))
    assert reply is None and reason == "slices" and run.steps == 90  # the first slice and two continuations
    assert home.store.get("egin_sessions", SESSION)["status"] == "running"
    # The person's /resume (or a new limit) goes on from the checkpoint: no step is repeated or lost.
    reply, reason, _ = ac.continue_turn(run.agent, ContinuationLimits(10, 2), store=home.store, session=SESSION,
                                        model=MODEL)
    assert reason == "done" and reply["text"] == "All 200 logs audited" and run.steps == STEPS
