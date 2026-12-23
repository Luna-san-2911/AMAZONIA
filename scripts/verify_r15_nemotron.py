"""Bounded live R15 recall benchmark with fresh synthetic receipt identifiers."""
import argparse
from pathlib import Path
from secrets import token_hex

from amazonia.core_tools import _context_tools
from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.home import Home
from amazonia.project_context import brief
from amazonia.project_memory import observe
from amazonia.storage import Blocked, Store, write_json

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(observe.__code__.co_filename).resolve().is_relative_to(
            Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    original = Store(Path.home() / ".amazonia")
    verified_binary(original)
    args.output.mkdir(exist_ok=False)
    home = Home(args.output / "state", args.output / "vault")
    home.store.put("runtime", "egin", original.get("runtime", "egin"))
    results = []
    for stage, kind in (("verification", "test"), ("planning", "decision"),
                        ("execution", "remote_observation")):
        project = "case-" + stage
        scope = "target:one"
        marker = "receipt-" + token_hex(8)
        observe(home.vault, project, marker, kind, scope, "observed")
        observe(home.vault, "distractor", "other-" + token_hex(8), kind, scope, "observed")
        for index in range(20):
            observe(home.vault, project, f"later-{index}", kind, f"other:{index}", "observed")
        query = f"stage:{stage}/{scope}"
        calls = []
        read = _context_tools(home, project)[0]

        @replay_safe_read
        def read_context(scope: str, project: str, query: str) -> str:
            """Read synthetic project history. Use scope brief and query stage:name/exact:scope."""
            calls.append([scope, project, query])
            if scope != "brief":
                return "Only brief scope is available in this fixture."
            return read(scope, project, query)

        agent = EginSession(home.store, project, ROUTE, "Use the synthetic history reader.",
                            [read_context])
        answer = ""
        status = "returned"
        try:
            prompt = (f"Call read_context with scope brief, project {project}, and query {query}. "
                      "Return only the source identifier of the matching event, without source=.")
            answer = agent.turn(prompt, timeout=90, max_steps=2)["text"].strip()
        except (Blocked, OSError) as error:
            status = type(error).__name__
        state = home.store.get("egin_sessions", project, {})
        results.append({"case": stage, "expected": marker, "answer": answer,
                        "ordinary_brief_contains_source": marker in brief(home.store, project),
                        "calls": calls, "status": status, "stats": state.get("stats", {}),
                        "passed": calls == [["brief", project, query]] and answer == marker})
        write_json(args.output / "receipt.json", {"model": ROUTE, "cases": results})
    passed = sum(result["passed"] for result in results)
    print(f"{passed}/{len(results)} passed")
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
