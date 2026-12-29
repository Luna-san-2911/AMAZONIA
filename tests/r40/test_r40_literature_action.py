"""R40 D2: `literature_search_plan` end to end, offline.

Recorded provider fixtures (tests/r40/fixtures/literature) stand in for the network; the search
is replaced only by the real `literature.search` with an injected fetch, clock and sleep.
"""
import json
import time
from pathlib import Path

import pytest

from amazonia import action_dispatch, action_effects, class_grants, literature as lit, research
from amazonia.action_contracts import describe_action, expected
from amazonia.action_names import ACTION_NAMES
from amazonia.actions import Actions
from amazonia.class_grants import grant
from amazonia.storage import PreconditionFailed, digest

from r38.conftest import binary, core_call, home, remote  # noqa: F401 - fixtures
from r40.test_r40_literature import Net

SESSION = "replay"
ACTION = "literature_search_plan"
PLAN = {"queries": ["wheat rust resistance", "stripe rust Yr genes"],
        "sources": ["openalex", "semantic_scholar", "pubmed", "europepmc"], "snowball_rounds": 1}
PARAMS = {"project": "repo-1", "question": "Which Yr genes confer durable stripe rust resistance?", "plan": PLAN}
REAL_SEARCH = lit.search


@pytest.fixture
def net(home, tmp_path, monkeypatch, binary):  # noqa: F811
    """The real search with recorded fixtures; no sleeping, no network."""
    fake = Net()
    seen = {"config": []}

    def search(plan, fetch=None, config=None, **kwargs):
        seen["config"].append(config)
        return REAL_SEARCH(plan, fetch=fake, config=config, clock=lambda: 0.0, sleep=lambda s: None, **kwargs)

    monkeypatch.setattr(lit, "search", search)
    for name in ("AMAZONIA_LITERATURE_EMAIL", "AMAZONIA_S2_API_KEY", "AMAZONIA_NCBI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("projects", "repo-1", {"id": "repo-1", "path": str(tmp_path), "head": "0" * 40})
    return fake, seen


# Classification


def test_the_action_is_classified_egress_query_never_auto_and_not_floor():
    assert ACTION in ACTION_NAMES
    assert action_effects.effect_class(ACTION) == "egress-query" and not action_effects.is_floor(ACTION)
    assert ACTION in action_effects.NEVER_AUTO
    assert "external queries" in action_effects.NEVER_AUTO[ACTION] and "dossier" in action_effects.NEVER_AUTO[ACTION]
    assert ACTION in action_effects.render()


def test_grants_made_before_the_new_action_go_stale(home):
    old = {k: v for k, v in action_effects.EFFECT_CLASS.items() if k != ACTION}
    old_never = {k: v for k, v in action_effects.NEVER_AUTO.items() if k != ACTION}
    previous = digest([sorted(old.items()), sorted(action_effects.FLOOR), sorted(old_never)])
    assert previous != action_effects.table_digest()
    record = {"mode": "class_grant", "id": "g-before", "classes": ["egress-query"], "session": SESSION,
              "all_sessions": False, "granted_at": time.time(), "expires_at": time.time() + 86_400,
              "table": previous}
    record["digest"] = class_grants._digest(record)
    home.store.put(class_grants.COLLECTION, record["id"], record)
    assert [r["id"] for r in class_grants.stale(home.store)] == ["g-before"]
    assert class_grants.active(home.store) == []


def test_it_never_auto_runs_under_an_egress_query_grant(home, core_call, net):
    grant(home.store, ["egress-query"], session=SESSION)
    assert class_grants.find(home.store, ACTION, SESSION, PARAMS, home) is None
    failed, out = core_call("propose", {"action": ACTION, "parameters": PARAMS})
    assert not failed, out
    assert out["status"] == "pending" and "approved_under" not in out
    assert net[0].urls == []  # nothing was fetched before the terminal y/N


# Contract


def test_the_contract_has_one_short_valid_example_that_passes_preflight(home, net):
    contract = describe_action(ACTION)["parameters"]
    assert contract["plan"].keys() == {"queries", "sources", "per_source_limit", "snowball_rounds",
                                       "snowball_seeds", "max_records"}
    example = contract["example"]
    example["project"] = "repo-1"
    lit.validate_plan(example["plan"])
    action_dispatch.check_preconditions(home, home.store, ACTION, example)
    text = expected(ACTION)["parameters"]
    assert "example" in text and "truncated" not in text


# Preflight refuses each bound violation without any network


def _plan(**change):
    return {**PLAN, **change}


BAD = [
    ("unknown project", {**PARAMS, "project": "nope-9"}),
    ("bad project id", {**PARAMS, "project": "../x"}),
    ("empty question", {**PARAMS, "question": "  "}),
    ("long question", {**PARAMS, "question": "q" * 4001}),
    ("plan not an object", {**PARAMS, "plan": ["a"]}),
    ("unknown plan field", {**PARAMS, "plan": _plan(fetch="x")}),
    ("no queries", {**PARAMS, "plan": _plan(queries=[])}),
    ("13 queries", {**PARAMS, "plan": _plan(queries=[f"q{i}" for i in range(13)])}),
    ("long query", {**PARAMS, "plan": _plan(queries=["q" * 501])}),
    ("blank query", {**PARAMS, "plan": _plan(queries=[" "])}),
    ("unknown source", {**PARAMS, "plan": _plan(sources=["google"])}),
    ("duplicate source", {**PARAMS, "plan": _plan(sources=["openalex", "openalex"])}),
    ("no source", {**PARAMS, "plan": _plan(sources=[])}),
    ("per source 0", {**PARAMS, "plan": _plan(per_source_limit=0)}),
    ("per source 51", {**PARAMS, "plan": _plan(per_source_limit=51)}),
    ("boolean limit", {**PARAMS, "plan": _plan(per_source_limit=True)}),
    ("3 rounds", {**PARAMS, "plan": _plan(snowball_rounds=3)}),
    ("21 seeds", {**PARAMS, "plan": _plan(snowball_seeds=21)}),
    ("401 records", {**PARAMS, "plan": _plan(max_records=401)}),
    ("config parameter", {**PARAMS, "config": {"contact_email": "x@example.org"}}),
    ("fetch parameter", {**PARAMS, "fetch": "x"}),
    ("missing plan", {"project": "repo-1", "question": "q"}),
]


@pytest.mark.parametrize("label, params", BAD, ids=[b[0] for b in BAD])
def test_preflight_rejects_each_violation_without_network(home, net, monkeypatch, label, params):
    def boom(*a, **k):
        raise AssertionError("preflight reached the network")

    monkeypatch.setattr(lit, "search", boom)
    monkeypatch.setattr(lit, "_fetch", boom)
    with pytest.raises(PreconditionFailed):
        action_dispatch.dispatch_action(home, home.store, ACTION, params)
    assert home.store.items("research_dossiers") == []


# Dispatch on recorded fixtures


def _run(home, params=PARAMS):
    return action_dispatch.dispatch_action(home, home.store, ACTION, params)


def test_dispatch_writes_a_deduplicated_dossier_and_a_note_with_consistent_counts(home, net):
    fake, _ = net
    out = _run(home)
    stored = home.store.get("research_dossiers", out["id"])
    counts = stored["counts"]
    assert out["existing"] is False and out["status"] == stored["status"]
    assert stored["status"] == "metadata_collected" and stored["novelty"] == "undetermined"
    assert stored["scientific_validation"] == "pending" and stored["limitations"] == lit.LIMITATIONS
    # De-duplicated: no two records share a DOI, and the counts add up.
    dois = [r["doi"] for r in stored["records"] if r["doi"]]
    assert len(dois) == len(set(dois))
    assert counts["after_dedup"] == len(stored["records"]) == out["records"]
    identified = sum(counts["identified_per_source"].values())
    assert identified >= counts["after_dedup"] > 0 and counts["snowball_added"] > 0
    assert set(counts["identified_per_source"]) == set(PLAN["sources"])
    assert sum(e["count"] for e in stored["log"]) == identified
    assert any(url for url in fake.urls)
    # The vault note.
    note = (home.vault.root / stored["note"]).read_text(encoding="utf-8")
    assert stored["note"] == f"Projects/repo-1/Research/{out['id']}.md"
    for needle in (PARAMS["question"], "## Plan", "wheat rust resistance", "## Counts (PRISMA-style)",
                   f"| After de-duplication | {counts['after_dedup']} |",
                   f"| Added by snowballing | {counts['snowball_added']} |",
                   f"| Identified, all sources | {identified} |", "## Search log", "| Query or seed | Source |",
                   "## Top ", "open access:", lit.LIMITATIONS, "**Novelty:** undetermined"):
        assert needle in note, needle
    for source, n in counts["identified_per_source"].items():
        assert f"| Identified in {source} | {n} |" in note
    first = stored["records"][0]
    assert first["title"] in note and (first["doi"] in note or first["pmid"] in note or first["arxiv"] in note)
    log_rows = [line for line in note.split("## Search log")[1].split("## Top")[0].splitlines()
                if line.startswith("| ") and "---" not in line and "Query or seed" not in line]
    assert len(log_rows) == len(stored["log"])


def test_a_preprint_is_flagged_in_the_note(home, net):
    out = _run(home)
    stored = home.store.get("research_dossiers", out["id"])
    note = (home.vault.root / stored["note"]).read_text(encoding="utf-8")
    assert any(r["is_preprint"] for r in stored["records"]) == ("preprint, not peer reviewed" in note)


def test_the_same_request_is_idempotent_and_runs_no_second_search(home, net):
    fake, _ = net
    first = _run(home)
    calls = len(fake.urls)
    again = _run(home)
    assert again["existing"] is True and again["id"] == first["id"] and len(fake.urls) == calls
    # Defaults are filled in before hashing, so a spelled-out plan is the same request.
    spelled = {**PARAMS, "plan": {**lit.validate_plan(PLAN)}}
    assert _run(home, spelled)["id"] == first["id"] and len(fake.urls) == calls
    other = _run(home, {**PARAMS, "plan": _plan(queries=["something else"])})
    assert other["id"] != first["id"] and len(fake.urls) > calls


def test_existing_readers_accept_the_dossier(home, net):
    out = _run(home)
    packet = research.review_material(home.store, "repo-1", out["id"], limit=5, include_abstracts=True)
    assert packet["dossier_id"] == out["id"] and packet["question"] == PARAMS["question"]
    assert packet["queries"] == PLAN["queries"] and packet["novelty"] == "undetermined"
    assert packet["returned_sources"] == 5 and all(s["title"] for s in packet["sources"]) and any(s["url"] for s in packet["sources"])
    assert packet["total_sources"] == out["records"]
    assert [row["id"] for row in research.summary(home.store, "repo-1")] == [out["id"]]
    with pytest.raises(Exception):  # another project's dossier is not disclosed
        research.review_material(home.store, "repo-2", out["id"])


def test_a_failing_source_makes_the_dossier_incomplete(home, tmp_path, monkeypatch, net):
    down = Net(fail=("api.openalex.org",))
    monkeypatch.setattr(lit, "search", lambda plan, fetch=None, config=None, **kw: REAL_SEARCH(
        plan, fetch=down, config=config, clock=lambda: 0.0, sleep=lambda s: None, **kw))
    out = _run(home)
    assert out["status"] == "incomplete" and out["errors"]
    stored = home.store.get("research_dossiers", out["id"])
    assert stored["status"] == "incomplete" and stored["incomplete"] is False
    assert "URLError" in (home.vault.root / stored["note"]).read_text(encoding="utf-8")


def test_the_approved_proposal_runs_after_the_terminal_approval(home, core_call, net):
    failed, proposed = core_call("propose", {"action": ACTION, "parameters": PARAMS})
    assert not failed and proposed["status"] == "pending"
    done = Actions(home).execute(proposed["id"], SESSION, proposed["fingerprint"])
    assert done["status"] == "metadata_collected" and done["id"].startswith("rd-"), done
    assert home.store.get("proposals", proposed["id"])["status"] == "completed"
    assert home.store.items("research_dossiers")[0]["request"]["project"] == "repo-1"


# Operator configuration comes from the environment only


def test_config_comes_from_operator_environment_only(home, net, monkeypatch):
    _, seen = net
    _run(home)
    assert seen["config"][-1] == lit.LiteratureConfig()
    monkeypatch.setenv("AMAZONIA_LITERATURE_EMAIL", "ops@example.org")
    monkeypatch.setenv("AMAZONIA_S2_API_KEY", "s2-key")
    monkeypatch.setenv("AMAZONIA_NCBI_API_KEY", "ncbi-key")
    _run(home, {**PARAMS, "question": "A different question"})
    assert seen["config"][-1] == lit.LiteratureConfig("ops@example.org", "s2-key", "ncbi-key")


def test_the_handler_ignores_everything_but_the_three_parameters(home, net, monkeypatch):
    called = {}
    monkeypatch.setattr(research, "literature_dossier", lambda store, root, **kw: called.update(kw) or {})
    action_dispatch._literature_search_plan(home, home.store, ACTION, {**PARAMS, "config": "x", "fetch": "y"})
    assert set(called) == {"project", "question", "plan"}


# The deadline


class Ticking(Net):
    """A fetch that moves a fake clock by `step` seconds per call."""

    def __init__(self, step):
        super().__init__()
        self.now, self.step = 0.0, step

    def __call__(self, url, **kwargs):
        self.now += self.step
        return super().__call__(url, **kwargs)


def test_the_deadline_stops_issuing_calls_and_marks_the_result_incomplete():
    fake = Ticking(100)
    plan = {"queries": ["a", "b", "c"], "sources": ["openalex", "crossref"], "snowball_rounds": 1}
    result = REAL_SEARCH(plan, fetch=fake, clock=lambda: fake.now, sleep=lambda s: None, deadline_seconds=240)
    assert len(fake.urls) == 3  # t = 100, 200, 300: the fourth call is never issued
    assert result["incomplete"] is True
    assert {"source": "all", "error": "Deadline"} in result["errors"]
    assert result["log"][-1] == {"seed": "", "source": "all", "round": 0, "count": 0, "error": "Deadline"}
    assert sum(1 for e in result["errors"] if e["source"] == "all") == 1
    assert result["records"]  # what was found before the deadline is kept


def test_no_deadline_when_the_run_is_fast_and_the_default_is_240():
    fake = Ticking(0.001)
    result = REAL_SEARCH({"queries": ["a"], "sources": ["openalex"]}, fetch=fake, clock=lambda: fake.now,
                         sleep=lambda s: None)
    assert result["incomplete"] is False and result["errors"] == []
    assert lit.DEADLINE_SECONDS == 240 and lit.MAX_DEADLINE_SECONDS == 600


@pytest.mark.parametrize("value", [0, -1, 601, True, "240", None])
def test_deadline_bounds(value):
    with pytest.raises(ValueError, match="deadline_seconds"):
        REAL_SEARCH({"queries": ["a"]}, fetch=Net(), deadline_seconds=value, sleep=lambda s: None)
    REAL_SEARCH({"queries": ["a"], "sources": ["crossref"]}, fetch=Net(), deadline_seconds=600, sleep=lambda s: None)


def test_a_deadline_makes_the_dossier_incomplete(home, monkeypatch, net):
    fake = Ticking(100)
    monkeypatch.setattr(lit, "search", lambda plan, fetch=None, config=None, **kw: REAL_SEARCH(
        plan, fetch=fake, config=config, clock=lambda: fake.now, sleep=lambda s: None, deadline_seconds=150))
    out = _run(home, {**PARAMS, "plan": {"queries": ["a", "b", "c"], "sources": ["openalex"]}})
    stored = home.store.get("research_dossiers", out["id"])
    assert out["status"] == "incomplete" and stored["incomplete"] is True
    assert "Deadline" in (home.vault.root / stored["note"]).read_text(encoding="utf-8")


# The skill


SKILL = Path(__file__).parents[2] / "src" / "amazonia" / "agent" / "skills" / "literature-review"


def test_the_skill_is_listed_with_a_one_line_description_and_a_small_body():
    from amazonia.skills import available_skills, skill_catalog, skill_reference
    assert "literature-review" in available_skills()
    entries = [e for e in skill_catalog() if e.startswith("literature-review: ")]
    assert len(entries) == 1 and len(entries[0].split("\n")) == 1
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\nname: literature-review\ndescription: ") and len(text) < 3000
    assert "absence of results is not novelty" in text.lower() and ACTION in text and "review_science" in text
    assert "references/plan.md" in text
    assert "snowball_rounds" in skill_reference("literature-review", "references/plan.md")


def test_scientific_research_points_to_the_skill():
    text = (SKILL.parent / "scientific-research" / "SKILL.md").read_text(encoding="utf-8")
    assert "`literature-review`" in text


def _down(monkeypatch, fail=("api.openalex.org",)):
    down = Net(fail=fail)
    monkeypatch.setattr(lit, "search", lambda plan, fetch=None, config=None, **kw: REAL_SEARCH(
        plan, fetch=down, config=config, clock=lambda: 0.0, sleep=lambda s: None, **kw))
    return down


def test_an_incomplete_dossier_is_retried_as_a_new_linked_revision(home, monkeypatch, net):
    _down(monkeypatch)
    first = _run(home)
    assert first["status"] == "incomplete"
    monkeypatch.setattr(lit, "search", lambda plan, fetch=None, config=None, **kw: REAL_SEARCH(
        plan, fetch=Net(), config=config, clock=lambda: 0.0, sleep=lambda s: None, **kw))
    second = _run(home)
    assert second["existing"] is False and second["id"] == first["id"] + "-r2"
    assert second["supersedes"] == first["id"] and second["status"] == "metadata_collected"
    old = home.store.get("research_dossiers", first["id"])
    new = home.store.get("research_dossiers", second["id"])
    assert old["status"] == "incomplete" and old["superseded_by"] == second["id"]
    assert new["supersedes"] == first["id"] and new["request"] == old["request"]
    assert (home.vault.root / old["note"]).exists() and (home.vault.root / new["note"]).exists()
    assert old["note"] != new["note"]
    # The complete revision is now idempotent: no further search, the latest id comes back.
    calls = []
    monkeypatch.setattr(lit, "search", lambda *a, **k: calls.append(1))
    again = _run(home)
    assert again["existing"] is True and again["id"] == second["id"] and not calls


def test_a_second_failed_retry_chains_revisions_and_a_complete_dossier_is_never_rerun(home, monkeypatch, net):
    _down(monkeypatch)
    ids = [_run(home)["id"] for _ in range(3)]
    base = ids[0]
    assert ids == [base, base + "-r2", base + "-r3"]
    assert home.store.get("research_dossiers", base + "-r3")["supersedes"] == base + "-r2"
    assert home.store.get("research_dossiers", base + "-r2")["supersedes"] == base


def test_a_complete_dossier_keeps_its_id_and_has_no_supersedes(home, net):
    fake, _ = net
    first = _run(home)
    calls = len(fake.urls)
    again = _run(home)
    assert again["id"] == first["id"] and again["existing"] is True and len(fake.urls) == calls
    assert "supersedes" not in home.store.get("research_dossiers", first["id"])
