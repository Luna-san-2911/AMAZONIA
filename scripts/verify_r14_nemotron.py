"""Collect bounded live responses. Run the standalone grader separately."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.egin_runtime import EGIN_REVISION, EginSession, verified_binary
from amazonia.storage import Blocked, Store, write_json

ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
CLI_DESCRIPTION = "Collect bounded live R14 responses. Run the standalone grader separately."


def main():
    collect()


def collect(max_cases=4):
    parser = argparse.ArgumentParser(description=CLI_DESCRIPTION)
    parser.add_argument("prompts", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = args.prompts.read_bytes()
    prompts = json.loads(raw)
    if (not isinstance(prompts, dict) or not 1 <= len(prompts) <= max_cases
            or any(not isinstance(prompt, str) or not 1 <= len(prompt) <= 4000
                   for prompt in prompts.values())):
        parser.error(f"Expected one to {max_cases} bounded benchmark prompts")
    module_path = Path(sys.modules[EginSession.__module__].__file__).resolve()
    if not module_path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    binary, sha = verified_binary(Store(Path.home() / ".amazonia"))
    args.output.mkdir(parents=False, exist_ok=False)
    home = Home(args.output / "state", args.output / "vault")
    home.active_model = ROUTE
    store = home.store
    store.put("runtime", "egin", {"path": str(binary), "sha256": sha,
                                  "revision": EGIN_REVISION})
    responses = {}
    receipt = {"route": ROUTE, "egin_revision": EGIN_REVISION, "binary_sha256": sha,
               "prompts_sha256": hashlib.sha256(raw).hexdigest(),
               "max_steps_per_case": 2, "timeout_seconds": 90, "cases": {}}
    for index, (name, prompt) in enumerate(prompts.items()):
        session = f"r14-case-{index}"
        agent = EginSession(store, session, ROUTE, "",
                            create_tools(home, Actions(home), session), local_session=True)
        try:
            reply = agent.turn(prompt, timeout=90, max_steps=2)
            responses[name] = reply["text"]
            status = "returned"
        except (Blocked, OSError) as error:
            responses[name] = None
            status = type(error).__name__
        state = store.get("egin_sessions", session, {})
        receipt["cases"][name] = {"status": status, "stats": state.get("stats", {})}
        write_json(args.output / "responses.json", responses)
        write_json(args.output / "receipt.json", receipt)


if __name__ == "__main__":
    main()
