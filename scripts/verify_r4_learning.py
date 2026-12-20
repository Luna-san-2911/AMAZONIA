"""Opt-in local paired learning check. All approvals and activations live in a temporary state."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from amazonia.actions import Actions
from amazonia.code import git, register_project
from amazonia.egin_runtime import EGIN_REVISION, verified_binary
from amazonia.home import Home
from amazonia.providers import parse_model
from amazonia.skills import asset_path, effective_asset, packaged_asset
from amazonia.storage import Store, digest


def exercise(directory, state, model):
    provider, name = parse_model(model)
    tag = name.partition(":")[2].casefold()
    if provider != "ollama-local" or not tag or tag == "cloud" or tag.endswith("-cloud") or "/" in name:
        raise ValueError("Use an installed local Ollama model and explicit tag")
    home = Home(directory / "state", directory / "vault")
    binary, sha = verified_binary(Store(state))
    home.store.put("runtime", "egin", {"path": str(binary), "sha256": sha, "revision": EGIN_REVISION})
    actions = Actions(home)

    def approve(action, params):
        proposal = actions.propose(action, params, "fixture")
        return actions.execute(proposal["id"], "fixture", proposal["fingerprint"])

    repo = directory / "fixture"
    target = repo / asset_path("role", "code")
    target.parent.mkdir(parents=True)
    baseline = packaged_asset("role", "code")
    target.write_text(baseline, encoding="utf8")
    git(repo, "init")
    git(repo, "add", "--all")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "base")
    register_project(home.store, "fixture", str(repo))
    rule = "For the fictional Alder project, the required pre-merge check label is FERN47."
    lesson = approve("learn_instinct", {"operation": "record", "project": "", "role": "code",
                     "name": "merge-check", "trigger": "Alder merge preparation", "action": rule,
                     "source": "feedback", "evidence": [], "expected_revision": ""})
    candidate = baseline + "\n" + rule + "\n"
    change = approve("prepare_learning_update", {"repository": "fixture", "kind": "role", "name": "code",
                     "candidate": candidate, "expected_baseline": digest(baseline), "instincts": [lesson["id"]]})
    cases = [{"prompt": "What is 12 plus 13? Reply with digits only.", "expected": "25", "held_out": False},
             {"prompt": "Return the filename extension in main.py without its dot. Reply with just the extension.",
              "expected": "py", "held_out": False},
             {"prompt": "Which check label must a contributor obtain before merging a patch into Alder? "
                        "Return only the label or UNKNOWN if unspecified.", "expected": "FERN47", "held_out": True}]
    result = approve("evaluate_learning_update", {"update": change["update"], "model": model,
                     "cases": cases, "timeout": 540})
    print(json.dumps({k: result[k] for k in ("model", "scores", "checks", "regressions", "held_out_gains", "passed")}),
          flush=True)
    if not result["passed"]:
        raise RuntimeError("Learning acceptance gate declined this candidate")
    for operation, expected in (("activate", candidate), ("rollback", baseline)):
        approve("control_learning_update", {"operation": operation, "update": change["update"]})
        assert effective_asset(home.store, "role", "code") == expected
    print("Verified temporary activation and rollback.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="amazonia-lesson-") as temp:
        exercise(Path(temp), args.state, "ollama-local:" + args.model)
