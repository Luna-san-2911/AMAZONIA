"""Matched B3 release and minimal-instruction ablations on frozen B2 tasks."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import sys
from zipfile import ZipFile

ROOT = Path.home() / "AMAZONIA-bench"
R5 = "a4f81412a94b67624d8bd219b8c465805e85130c"
R5_ARCHIVE_SHA256 = "a0c8cfdf5efeb45f527a6f5e2bac26b05c0b9792816af33a2b87bd74ba46b430"
R12 = "00d482f05e3257458f44c4b7b6b6e5e231cb0b30"
COMPETITIONS = ("spaceship-titanic", "spooky-author-identification",
                "leaf-classification", "random-acts-of-pizza",
                "nomad2018-predict-transparent-conductors")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("r5", "r12", "minimal"))
    parser.add_argument("competition", choices=COMPETITIONS)
    parser.add_argument("name")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if args.arm == "r5":
        source = root / "R5/src"
        archive = root / "R5.zip"
        if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != R5_ARCHIVE_SHA256:
            raise RuntimeError("Frozen R5 archive or extracted source missing")
        with ZipFile(archive) as frozen:
            for name in frozen.namelist():
                if name.startswith("src/amazonia/") and not name.endswith("/"):
                    extracted = root / "R5" / name
                    if not extracted.is_file() or extracted.read_bytes() != frozen.read(name):
                        raise RuntimeError("Extracted R5 source changed: " + name)
        sys.path.insert(0, str(source))
    import amazonia.egin_runtime as runtime
    if args.arm == "r5" and not str(runtime.__file__).startswith(str(root / "R5")):
        raise RuntimeError("R5 runtime not selected")
    if args.arm == "minimal":
        agent = root / "minimal-agent"
        agent.mkdir(exist_ok=True)
        (agent / "connections").mkdir(exist_ok=True)
        packaged = Path(runtime.AGENT)
        for name in ("agent.toml", "connections/amazonia.toml"):
            dest = agent / name
            content = (packaged / name).read_bytes()
            if dest.exists() and dest.read_bytes() != content:
                raise RuntimeError("Minimal agent configuration changed")
            dest.write_bytes(content)
        instructions = agent / "instructions.md"
        plain = b"You are a coding agent. Follow the task and use only the supplied tools.\n"
        if instructions.exists() and instructions.read_bytes() != plain:
            raise RuntimeError("Minimal instruction changed")
        instructions.write_bytes(plain)
        runtime.AGENT = agent
    scripts = Path(__file__).parent
    runner = scripts / ("benchmark_b2.py" if args.competition == "spaceship-titanic"
                        else "benchmark_b2_pilot.py")
    module = runpy.run_path(str(runner))
    baseline = R5 if args.arm == "r5" else R12 if args.arm == "r12" else "minimal-instructions-r12"
    if args.competition == "spaceship-titanic":
        module["pilot"].__globals__["BASE"] = baseline
        result = module["pilot"](root, args.name,
                                  Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe"))
    else:
        module["pilot"].__globals__["b2"]["BASE"] = baseline
        result = module["pilot"](root, args.competition, args.name,
                                  Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe"))
    receipt = root / "runs" / args.name / "b3.json"
    receipt.write_text(json.dumps({"arm": args.arm, "baseline": baseline,
        "runtime_file": str(runtime.__file__),
        "agent_instructions_sha256": hashlib.sha256((Path(runtime.AGENT) / "instructions.md").read_bytes()).hexdigest(),
        "score": result.get("report"), "status": result["status"],
        "model_stats": result["model_stats"]}, indent=2), encoding="utf-8")
    print(json.dumps({"arm": args.arm, "competition": args.competition,
                      "report": result.get("report"), "model_calls": result["model_stats"].get("model_calls"),
                      "run": str(receipt)}))


if __name__ == "__main__":
    main()
