"""A real controller dies between tmux submission and persisting the job ID."""
import os
from pathlib import Path
import shlex
import shutil
import sys
import time

import pytest

from amazonia.campaign import approve
from amazonia.campaign_owners import launch
from amazonia.models import Campaign, Resources, Step
from amazonia.remote import dispatch
from amazonia.storage import Blocked, checksum


@pytest.mark.skipif(os.name == "nt" or not shutil.which("tmux"), reason="Linux tmux integration")
def test_unattended_recovery_after_submit_and_controller_death(tmp_path):
    from test_tmux import configured
    import amazonia
    store, policy, scheduler, res = configured(tmp_path)
    policy["partitions"]["direct"]["cpus"] = 2
    project = tmp_path / "fixture"
    project.mkdir()
    # Run the current checkout with a disposable controller entrypoint and accelerated clock.
    script = tmp_path / "fixture.py"
    script.write_text("""import os, sys, time
from pathlib import Path
from amazonia.campaign import controller
from amazonia.campaign_owners import reconcile_owner
from amazonia.execution import Tmux
from amazonia.storage import Store
store = Store(Path(sys.argv[sys.argv.index('--state') + 1]))
cid = sys.argv[sys.argv.index('--campaign') + 1]
config = store.get('host', 'config')
class Interrupt(Tmux):
    def submit(self, **kwargs):
        jid = super().submit(**kwargs)
        if len(store.get('controllers', cid)['attempts']) == 1:
            os._exit(27)
        return jid
scheduler = Interrupt(store, config['policy'])
for _ in range(100):
    if store.get('controllers', cid)['attempts'][-1].get('job_id') == os.environ['AMAZONIA_EXECUTION_ID']:
        break
    time.sleep(.05)
else:
    raise RuntimeError('Missing controller identity')
reconcile_owner(store, cid, scheduler=scheduler)
for _ in range(120):
    state = controller(store, cid, config, scheduler=scheduler, max_ticks=1)
    if state in {'technical_complete', 'failed', 'blocked'}:
        sys.exit(0 if state == 'technical_complete' else 1)
    time.sleep(.1)
sys.exit(2)
""")
    wrapper = tmp_path / "python"
    wrapper.write_text("#!/bin/sh\nexport PYTHONPATH=" + shlex.quote(str(Path(amazonia.__file__).parents[1])) +
                       "\nexec " + shlex.join([sys.executable, str(script)]) + ' "$@"\n')
    wrapper.chmod(0o700)
    config = {"id": "fixture", "roots": [str(project)], "policy": policy,
              "python": str(wrapper), "revision": "a" * 40}
    store.put("host", "config", config)
    store.put("host", "state_schema", {"version": 1, "installed_revision": config["revision"]})
    store.put("host", "profile", {"scheduler": scheduler.probe()})
    ledger = tmp_path / "ledger"
    def command(label):
        return [sys.executable, "-c", "import pathlib,time; time.sleep(.45); "
                f"pathlib.Path('value.txt').write_text('{label}'); "
                f"open({str(ledger)!r}, 'a').write('{label}\\n')"]
    c = Campaign("recovery", "Record each synthetic step once", "fixture", "fixture",
                 str(project / "work"), Resources("direct", 1, 128, 1),
                 [Step("first", command("a"), res, outputs=["value.txt"]),
                  Step("second", command("b"), res, depends=["first"], outputs=["value.txt"])],
                 max_cpu_minutes=5)
    approve(store, c, config["roots"])
    request = {"operation": "supervise_campaign", "protocol": 1,
               "payload": {"id": c.id, "fingerprint": c.fingerprint}}
    with pytest.raises(Blocked):
        dispatch(store, request)
    launch(store, c.id, scheduler=scheduler)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        result = dispatch(store, request, scheduler=scheduler)
        if result.get("stop"):
            break
        time.sleep(.15)
    controllers = store.get("controllers", c.id)["attempts"]
    state = store.get("states", c.id, {})
    assert state.get("status") == "technical_complete", (
        state, [p.read_text()[-600:] for p in store.root.rglob("controller.log")])
    assert len(controllers) == 2 and controllers[-1]["automatic_recovery"]
    assert ledger.read_text().splitlines() == ["a", "b"]
    assert all(len(s["attempts"]) == 1 and s["attempts"][0]["job_id"] for s in state["steps"].values())
    assert len(state["artifacts"]) == 2
    for item in state["artifacts"]:
        assert checksum(Path(store.get("artifacts", item["id"])["path"])) == item["sha256"]
    while not scheduler.status(controllers[-1]["job_id"]).terminal and time.monotonic() < deadline:
        time.sleep(.1)
    assert scheduler.status(controllers[-1]["job_id"]).success
