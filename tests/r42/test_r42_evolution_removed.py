"""Retired evolution actions cannot run, and their existing records stay readable."""
from __future__ import annotations

import time

import pytest

from amazonia import class_grants
from amazonia.actions import Actions
from amazonia.action_registry import registry
from amazonia.proposal_expiry import require_known
from amazonia.storage import digest
from amazonia.telemetry import append_event
from amazonia.tool_errors import ToolError
from r38.conftest import binary, core_call, home, remote  # noqa: F401 - fixtures
from r39.test_r39_class_grants import _code, coding, handlers  # noqa: F401 - fixtures
from r42.test_r42_removed_actions import no_effect  # noqa: F401 - fixture


EVOLUTION_ACTIONS = (
    "save_evolution_policy",
    "schedule_evolution",
    "set_evolution_enabled",
    "start_evolution",
)

BASE_EVOLUTION_PROPOSALS = {
    "save_evolution_policy": (
        {"policy": {"enabled": True, "id": "safe-evolve", "interval_hours": 24,
                    "max_api_cost": 1.5, "max_evaluations": 2, "max_generations": 2,
                    "objective": "Improve correctness", "target": "code"}},
        "e745d1f289c1bb6735ca8e3ca7bf967946636f4736488e7a57051f43d166399d",
    ),
    "schedule_evolution": (
        {"expected_evaluator_hash": "0", "expected_seed_hash": "0",
         "model": "ollama-local:fixture", "policy_id": "safe-evolve", "task_root": "<checkout>"},
        "8d28b4b7ca0cde08bfe586a0aa7d645b4e21c0367492e4375e5cf7e65a046da8",
    ),
    "set_evolution_enabled": (
        {"enabled": False, "policy_id": "safe-evolve"},
        "a0c621dbe22eda3546faa1e90c245bab704046a7a79d34a996962b00397f5ba5",
    ),
    "start_evolution": (
        {"expected_evaluator_hash": "0", "expected_seed_hash": "0",
         "model": "ollama-local:fixture", "policy_id": "safe-evolve", "task_root": "<checkout>"},
        "f20377156c17d47e4f679032fce1e20dc4633263505d1d6575db50e1d88686cd",
    ),
}


def test_evolution_actions_are_removed_and_saved_proposals_are_refusable(home, no_effect):
    actions = Actions(home)
    store = home.store
    for name in EVOLUTION_ACTIONS:
        assert name not in registry().actions
        parameters, fingerprint = BASE_EVOLUTION_PROPOSALS[name]
        body = {"action": name, "parameters": parameters, "session": "replay"}
        assert digest(body) == fingerprint
        key = "p-" + name
        rec = {"id": key, **body, "fingerprint": fingerprint, "status": "pending",
               "created_at": time.time()}
        store.put("proposals", key, rec)
        path = store.path("proposals", key)
        before = path.read_bytes()
        assert key in {row["id"] for row in actions.pending("replay")}
        assert actions.receipt(key, "replay")["status"] == "pending"
        with pytest.raises(ToolError, match=name):
            require_known(rec)
        with pytest.raises(ToolError, match=name) as refused:
            actions.execute(key, "replay", fingerprint)
        assert refused.value.details["next"] == "reject " + key
        assert path.read_bytes() == before
        assert actions.reject(key, "replay") == {"rejected": key}
        assert actions.receipt(key, "replay")["status"] == "rejected"
        assert "needs_reconciliation" not in store.get("proposals", key)

        completed = {**rec, "status": "completed", "result": {"status": "candidates_unverified"}}
        store.put("proposals", key, completed)
        assert actions.receipt(key, "replay")["result"] == completed["result"]


def test_legacy_evolution_collections_and_ledger_still_open(home, core_call, remote):
    store = home.store
    store.path("hosts", "host-1").unlink()
    parameters, _ = BASE_EVOLUTION_PROPOSALS["save_evolution_policy"]
    policy = parameters["policy"]
    store.put("evolution_policies", policy["id"],
              {"policy": policy, "last_review": None, "next_review": time.time()})
    store.put("evolution_runs", "legacy", {"id": "legacy", "policy": policy["id"],
                                         "status": "candidates_unverified"})
    event = append_event(store, "evolution", "evolution-legacy",
                         status="candidates_unverified", metrics={"evaluations": 1})
    paths = [store.path("evolution_policies", policy["id"]), store.path("evolution_runs", "legacy"),
             store.path("telemetry", "head"), store.path("telemetry_events", "000000000001")]
    before = [path.read_bytes() for path in paths]
    failed, overview = core_call("inspect_status", {"scope": "overview"})
    assert not failed and "autonomy" in overview
    failed, activity = core_call("inspect_status", {"scope": "activity", "key": "raw"})
    assert not failed, activity
    assert activity["ledger"]["verified"]
    assert activity["ledger"]["head_sha256"] == event["hash"]
    assert activity["events"][0]["kind"] == "evolution"
    failed, _ = core_call("inspect_status", {"scope": "evolution"})
    assert failed
    assert [path.read_bytes() for path in paths] == before
    assert remote.requests == []


def test_base_effect_table_grant_is_stale_and_runs_nothing(home, core_call, coding):
    now = time.time()
    grant = {
        "mode": "class_grant",
        "id": "g-base-table",
        "classes": ["local-write"],
        "session": "",
        "all_sessions": True,
        "granted_at": now,
        "expires_at": now + 86_400,
        "table": "206b44c78c4616d27be65e889b64c01b631a04828d69956e582b2458d21e2b54",
    }
    grant["digest"] = class_grants._digest(grant)
    home.store.put(class_grants.COLLECTION, grant["id"], grant)

    assert class_grants.active(home.store, now) == []
    assert class_grants.show(home.store, now)[0]["state"].startswith("stale")
    failed, overview = core_call("inspect_status", {"scope": "overview"})
    assert not failed and overview["autonomy"]["stale_grants"] == 1
    pending = _code(core_call)
    assert pending["status"] == "pending" and coding == []
    assert "approved_under" not in home.store.get("proposals", pending["id"])

    class_grants.grant(home.store, ["local-write"], all_sessions=True)
    assert _code(core_call)["status"] == "completed" and coding == ["code_task"]
