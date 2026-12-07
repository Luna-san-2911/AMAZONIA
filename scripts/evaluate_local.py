"""Run the packaged Egin scenario checks against a running local Ollama model."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from amazonia.egin_runtime import _agent_folder, model_settings, verified_binary
from amazonia.providers import parse_model
from amazonia.skills import AGENT
from amazonia.storage import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="An already installed local Ollama model tag")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    args = parser.parse_args()
    selection = f"ollama-local:{args.model}"
    _, model = parse_model(selection)
    tag = model.partition(":")[2].casefold()
    if not tag or tag == "cloud" or tag.endswith("-cloud") or "/" in model:
        parser.error("Use a local Ollama model name and tag, such as qwen2.5:7b")
    binary, _ = verified_binary(Store(args.state))
    settings, credentials = model_settings(selection)
    settings.update(max_turns=3, deadline=45)
    # Egin eval grades the answer in a fresh context. Live MCP and checkpoint
    # behavior are tested through the normal Home entry point separately.
    with tempfile.TemporaryDirectory(prefix="amazonia-eval-") as directory:
        root = Path(directory)
        instructions = AGENT.joinpath("instructions.md").read_text(encoding="utf-8")
        _agent_folder(root, settings, instructions)
        root.joinpath("connections", "amazonia.toml").unlink()
        root.joinpath("evals").mkdir()
        for case in AGENT.joinpath("evals").iterdir():
            root.joinpath("evals", case.name).write_bytes(case.read_bytes())
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"}}
        result = subprocess.run([str(binary), "eval", str(root), "--jobs", "1"],
                                env={**env, **credentials}, check=False, timeout=600)
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
