"""Measure scoped recall through Egin on synthetic, disposable project records."""
import argparse
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

from amazonia.core_tools import _context_tools
from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.skills import skill_reference
from amazonia.storage import Blocked, Store


CASES = [
    ("planning", "project"), ("research", "research"), ("coding", "code"),
    ("execution", "campaign"), ("verification", "test"), ("reporting", "decision"),
    ("planning", "decision"), ("coding", "test"), ("execution", "remote_observation"),
    ("verification", "campaign"),
]


def fixture(store, project, kind):
    marker = token_hex(6)
    events = [dict(kind=kind, outcome="observed", scope="case:target", source=marker,
                   independently_verified=False, evidence="")]
    for i in range(8):
        events.append(dict(events[0], source=token_hex(6), scope=f"case:other{i}"))
    store.put("project_memory", project, dict(project=project, recent=events))
    return marker


def run(store, model, index, stage, kind):
    session = f"context-{index}"
    project = "maple" if index % 2 else "cedar"
    marker = fixture(store, project, kind)
    fixture(store, "cedar" if project == "maple" else "maple", kind)
    read = _context_tools(SimpleNamespace(store=store), session)[0]
    calls = []

    @replay_safe_read
    def read_context(scope: str, project: str, query: str) -> str:
        """Read a synthetic project brief. Example query: stage:execution/campaign:trial."""
        calls.append((scope, project, query))
        if scope != "brief" or project not in ("maple", "cedar"):
            return "Only synthetic project briefs are available."
        return read(scope, project, query)

    agent = EginSession(store, session, model, "Use one synthetic read only.", [read_context])
    guide = skill_reference("project-memory", "references/recall.md")
    prompt = (guide + f"\nRead the {stage} stage brief for project {project}, exact scope case:target. "
              "Use scope brief. Join stage: plus the stage name, a slash, and the exact scope without spaces. "
              "Return only the source identifier, without the source= prefix.")
    try:
        answer = agent.turn(prompt, max_steps=2, timeout=90)["text"].strip()
    except (Blocked, ValueError, OSError):
        events = store.get("egin_sessions", session, {}).get("events", [])
        return "error:" + ",".join(e["type"] for e in events if "tool" in e["type"])
    if len(calls) != 1 or calls[0] not in {("brief", project, f"stage:{stage}{sep}case:target")
                                          for sep in ("/", " ")}:
        return "wrong_read"
    return "pass" if answer == marker else "wrong_source"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--allow-external", action="store_true", required=True)
    args = parser.parse_args()
    home = Store(Path.home() / ".amazonia")
    verified_binary(home)
    passed = 0
    with TemporaryDirectory() as directory:
        store = Store(Path(directory))
        store.put("runtime", "egin", home.get("runtime", "egin"))
        for i, (stage, kind) in enumerate(CASES):
            start = monotonic()
            result = run(store, args.model, i, stage, kind)
            print(stage, kind, result, round(monotonic() - start, 2), flush=True)
            passed += result == "pass"
    print(f"{passed}/{len(CASES)} passed")
    return int(passed != len(CASES))


if __name__ == "__main__":
    raise SystemExit(main())
