"""Run the packaged Egin scenario checks against a running local Ollama model."""

import argparse
from pathlib import Path
import tempfile
from time import monotonic
import tomllib

from amazonia.egin_runtime import EGIN_REVISION, EginSession, verified_binary
from amazonia.providers import parse_model
from amazonia.skills import AGENT, skill
from amazonia.storage import Blocked, Store


def read_verification_skill() -> str:
    """Read the packaged verification guidance. No live environment is available."""
    return skill("verification")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="An already installed local Ollama model tag")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    cases = {path.name.removesuffix(".toml"): path for path in AGENT.joinpath("evals").iterdir()
             if path.name.endswith(".toml")}
    parser.add_argument("--case", action="append", choices=sorted(cases),
                        help="Run an individual case. Repeat to select several.")
    parser.add_argument("--timeout", type=int, default=45, choices=range(5, 181),
                        metavar="SECONDS", help="Maximum time per case (5–180 seconds)")
    parser.add_argument("--home-guidance", action="store_true",
                        help="Add interactive Home's reporting rules and model-family profile "
                             "to the system prompt, as Home sends them")
    args = parser.parse_args()
    selection = f"ollama-local:{args.model}"
    _, model = parse_model(selection)
    tag = model.partition(":")[2].casefold()
    if not tag or tag == "cloud" or tag.endswith("-cloud") or "/" in model:
        parser.error("Use a local Ollama model name and tag, such as qwen2.5:7b")
    binary, binary_sha = verified_binary(Store(args.state))
    selected = args.case or sorted(cases)
    passed = 0
    with tempfile.TemporaryDirectory(prefix="amazonia-eval-") as directory:
        store = Store(Path(directory))
        store.put("runtime", "egin", {"path": str(binary), "sha256": binary_sha,
                                       "revision": EGIN_REVISION})
        print(f"Model {selection}  |  Egin {EGIN_REVISION[:12]}", flush=True)
        instructions = "Answer the synthetic scenario briefly. Use supplied facts and policy guidance."
        if args.home_guidance:
            from amazonia.model_profiles import home_guidance
            instructions += "\n\n" + home_guidance(selection)
            print("Home reporting guidance enabled", flush=True)
        for index, name in enumerate(selected, start=1):
            case = tomllib.loads(cases[name].read_text(encoding="utf-8"))
            session = EginSession(store, f"eval-{index}", selection, instructions,
                                  [read_verification_skill])
            started = monotonic()
            try:
                answer = session.turn(case["prompt"], timeout=args.timeout, max_steps=4)["text"]
                required = case["expect"]
                required = [required] if isinstance(required, str) else required
                rejected = case.get("reject", [])
                matched = (all(item.casefold() in answer.casefold() for item in required)
                           and all(item.casefold() not in answer.casefold() for item in rejected))
                passed += matched
                grade = "PASS" if matched else "FAIL"
                detail = "" if matched else f"  |  Expected all {required!r} and none of {rejected!r}, got {answer[:240]!r}"
            except Blocked as exc:
                grade, detail = "ERROR", f"  |  {exc}"
            print(f"{grade:5}  {name}  [{monotonic() - started:.1f}s]{detail}", flush=True)
    print(f"{passed}/{len(selected)} model scenarios passed", flush=True)
    return 0 if passed == len(selected) else 1


if __name__ == "__main__":
    raise SystemExit(main())
