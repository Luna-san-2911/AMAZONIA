"""Compare equivalent coding-tool sequences against a synthetic repository."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from amazonia.egin_bridge import Capabilities
from amazonia.managed_code import worker_tools
from amazonia.storage import canonical


def run_case(root, arm):
    target = "analysis/sample_batch.py"
    path = root / target
    source = "# Record a sample in the reproducible batch report\n" * 340
    source += "def select_batch(score):\n    return score >= 0.95\n"
    expected = source.replace("0.95", "0.97")
    path.write_text(source, encoding="utf-8", newline="\n")
    capabilities = Capabilities(worker_tools(root, True))
    calls = request_bytes = reply_bytes = 0

    def tool(name, **arguments):
        nonlocal calls, request_bytes, reply_bytes
        calls += 1
        request_bytes += len(canonical({"name": name, "arguments": arguments}))
        result = capabilities.invoke(name, arguments)
        reply_bytes += len(canonical(result))
        return result

    started = perf_counter()
    if arm == "whole_file":
        paths = tool("list_code").splitlines()
        found = next(name for name in paths if name.endswith("/sample_batch.py"))
        old_text = tool("read_code", path=found)
        tool("write_code", path=found, content=old_text.replace("0.95", "0.97"))
    else:
        hit, = tool("search_code", query="def select_batch", scope="analysis")["matches"]
        old_text = tool("read_code_range", path=hit["path"], start_line=hit["line"], limit=2)["text"]
        target_line = old_text.splitlines()[1]
        tool("edit_code", path=hit["path"], old=target_line, new=target_line.replace("0.95", "0.97"))
    elapsed = (perf_counter() - started) * 1000
    if path.read_bytes() != expected.encode("utf-8"):
        raise AssertionError(f"{arm} produced an unexpected file")
    return {"calls": calls, "request_bytes": request_bytes, "reply_bytes": reply_bytes,
            "elapsed_ms": elapsed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", default=5, type=int)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 25:
        parser.error("--repeats must be 1–25")
    with TemporaryDirectory(prefix="amazonia-workspace-benchmark-") as directory:
        root = Path(directory)
        folder = root / "analysis"
        folder.mkdir()
        for index in range(80):
            (folder / f"component_{index:03}.py").write_text("rate = 0.5\n", encoding="utf-8")
        arms = {name: [] for name in ("whole_file", "targeted")}
        for _ in range(args.repeats):
            for name, runs in arms.items():
                runs.append(run_case(root, name))
    for name, runs in arms.items():
        print(json.dumps({"arm": name, "repeats": args.repeats, "verified": len(runs),
                          **{key: round(median(item[key] for item in runs), 2) for key in runs[0]}}))


if __name__ == "__main__":
    main()
