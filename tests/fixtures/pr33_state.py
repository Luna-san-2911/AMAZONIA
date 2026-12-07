"""Generate synthetic upgrade records through the installed PR #33 code."""
from pathlib import Path
import json
import sys
from unittest.mock import patch

from amazonia.actions import Actions
from amazonia.code import git, register_project
from amazonia.home import Home
from amazonia.models import Campaign, Resources, Step
from amazonia.onboarding import switch_model
from amazonia.project_authorization import ProjectGrant
from amazonia.remote import Host
from amazonia.skills import asset_path, packaged_asset
from amazonia.ssh_onboarding import _save_profile
from amazonia.ssh_sessions import SSHProfile
from amazonia.storage import checksum, digest


class SyntheticRemote:
    def __init__(self, host):
        self.host = host

    def stage_bundle(self, bundle):
        return {"path": self.host.root + "/wheel.whl", "sha256": bundle["sha256"]}

    def bootstrap(self, **kwargs):
        return "101"

    def request(self, operation, **kwargs):
        if operation in ("submit", "project_start"):
            return {"job_id": "102", "status": "submitted"}
        raise AssertionError(operation)


def seed(root, wheel):
    state, vault = root / "home", root / "vault"
    home = Home(state, vault, remote_factory=SyntheticRemote)
    home.store.put("runtime", "vault", {"path": str(vault)})
    # A preconfigured optional environment receipt, with no external login.
    home.store.put("runtime", "installation", {"evolution_python": sys.executable})
    switch_model(state, "ollama-local:fixture")
    from amazonia.managed_clients import OB_VERSION, install_client
    client = state / "runtime" / "clients" / f"obsidian-headless-{OB_VERSION}" / "node_modules" / "obsidian-headless"
    client.mkdir(parents=True)
    (client / "package.json").write_text(json.dumps({"name": "obsidian-headless", "version": OB_VERSION}))
    (client / "cli.js").write_text("// Synthetic pre-existing optional CLI")
    with patch("amazonia.node_runtime.obsidian_node", return_value=(Path(sys.executable), wheel)), \
            patch("amazonia.managed_clients._verified_program", return_value=True):
        install_client(state, "ob")
    actions = Actions(home)

    def approve(action, parameters):
        row = actions.propose(action, parameters, "upgrade")
        return actions.execute(row["id"], "upgrade", row["fingerprint"])

    approve("remember", {"project": "cedar", "text": "Cedar reviewed evidence"})
    approve("remember", {"project": "maple", "text": "Maple isolated observation"})
    actions.propose("remember", {"project": "cedar", "text": "Still awaiting approval"}, "upgrade")
    uncertain = actions.propose("remember", {"project": "cedar", "text": "Never replay this"}, "upgrade")
    with patch.object(actions, "_dispatch", side_effect=OSError("Synthetic disconnect")):
        try:
            actions.execute(uncertain["id"], "upgrade", uncertain["fingerprint"])
        except OSError:
            assert actions.get(uncertain["id"], "upgrade")["status"] == "needs_reconciliation"

    _save_profile(home.store, SSHProfile("fixture", "fixture.invalid", "researcher",
                                        str(root / "synthetic-key"), "key"))
    pinned = "def6b7b511e1f3c1280301c17c5b7a88088c0b5b"
    host = Host("fixture", "fixture", "/synthetic/remote", pinned)
    res = Resources("cpu", 1, 100, 10)
    bundle = {"revision": pinned, "name": wheel.name, "sha256": checksum(wheel),
              "size_bytes": wheel.stat().st_size}
    with patch("amazonia.bootstrap_package.build_bundle", return_value=bundle):
        home.register_host(host, roots=["/synthetic/data"], resources=res, policy={})
    grant = ProjectGrant(id="cedar", host="fixture", objective="Check synthetic input integrity",
                         workspace="/synthetic/data/cedar", model="ollama-local:fixture",
                         method="verification", method_revision="a" * 64,
                         method_scope="Synthetic records only", controller=res, step_ceiling=res,
                         permitted_executables=["sort"], code_projects=[], input_artifacts=[],
                         max_cpu_minutes=100, max_gpu_minutes=0)
    home.authorize_project(grant, grant.fingerprint)
    campaign = Campaign(id="legacy-campaign", objective=grant.objective, project=grant.id,
                        host=grant.host, workspace=grant.workspace, controller=res,
                        steps=[Step(id="sort", argv=["sort", "--version"], resources=res,
                                    depends=[], outputs=["result.txt"])], max_cpu_minutes=100)
    home.submit(campaign, approved_fingerprint=campaign.fingerprint)

    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Synthetic migration")
    git(repo, "config", "user.email", "fixture@example.invalid")
    baseline = packaged_asset("role", "code")
    path = repo / asset_path("role", "code")
    path.parent.mkdir(parents=True)
    path.write_text(baseline, encoding="utf-8")
    git(repo, "add", "--all")
    git(repo, "commit", "-m", "Synthetic guidance baseline")
    register_project(home.store, "guidance", str(repo))
    approve("authorize_entire_review", {"project": "guidance", "enabled": True})
    instinct = approve("learn_instinct", {"operation": "record", "project": "", "role": "code",
                      "name": "fixture", "expected_revision": "", "trigger": "Check a fixture",
                      "action": "Use fixture checksums.", "source": "feedback", "evidence": []})
    candidate = baseline + "\nReuse reviewed fixture checksums.\n"
    update = approve("prepare_learning_update", {"repository": "guidance", "kind": "role",
                     "name": "code", "candidate": candidate, "expected_baseline": digest(baseline),
                     "instincts": [instinct["id"]]})
    cases = [{"prompt": f"case {i}", "expected": "checksum", "held_out": i == 2} for i in range(3)]
    def answer(store, model, asset, prompt, timeout):
        return "unsafe" if asset == baseline and prompt == "case 2" else "checksum"
    with patch("amazonia.learning_assets._answer", answer):
        approve("evaluate_learning_update", {"update": update["update"], "cases": cases,
                "model": "ollama-local:fixture", "timeout": 60})
    approve("control_learning_update", {"operation": "activate", "update": update["update"]})


if __name__ == "__main__":
    seed(Path(sys.argv[1]), Path(sys.argv[2]))
