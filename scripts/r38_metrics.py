"""Summarise Egin checkpoints into aggregate R38 reliability metrics, read-only.

Paths with a component starting with pytest or test_ (relative to a root) are pytest fixtures and
are skipped unless --include-fixtures is given. egin_markers_in_context is a lower bound: it sees
only the harness markers that survive in each checkpoint's final context.
"""
import argparse
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

DEFAULT_ROOTS = (Path.home() / ".amazonia", Path.home() / "AMAZONIA-bench")
GENERIC = "Check required fields, types and bounds"
OPAQUE = re.compile(r"error:?\s*Capability failed: [A-Za-z_][\w.]*")
SAFE_NAME = re.compile(r"[\w.:\-]{1,80}")
NUDGES = frozenset({"egin_leak_nudge", "egin_empty_nudge", "egin_jobs_nudge", "egin_output_nudge",
                    "egin_check_in", "egin_wrap_up", "egin_test_guard", "egin_deps_guard",
                    "egin_deadline", "egin_review"})


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def safe_name(value, fallback="unknown"):
    """Only identifier-like names leave the script; host-like dotted names become "other"."""
    if not isinstance(value, str) or not SAFE_NAME.fullmatch(value):
        return fallback
    return "other" if value.count(".") >= 2 else value


def is_fixture(path, root):
    return any(part.startswith(("pytest", "test_")) for part in path.relative_to(root).parts)


def checkpoint_files(roots):
    """Yield (path, is_fixture) once per checkpoint file under any egin_sessions folder."""
    seen = set()
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        dirs = [root] if root.name == "egin_sessions" else []
        for folder in [*dirs, *root.rglob("egin_sessions")]:
            for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
                if path.is_file() and path.resolve() not in seen:
                    seen.add(path.resolve())
                    yield path, is_fixture(path, root)


def load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def items(data, key):
    value = data.get(key)
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def mapping(data, key):
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def error_code(output):
    """Classify a tool error by its structured code, else as opaque or unparsed."""
    try:
        data = json.loads(output.split(":", 1)[1])
    except (IndexError, ValueError):
        data = None
    if not isinstance(data, dict):
        return "opaque" if OPAQUE.fullmatch(output.strip()) else "unparsed"
    error = data.get("error")
    return safe_name((error if isinstance(error, dict) else data).get("code"), "unparsed")


def tool_metrics(events):
    result = {"tool_results": 0, "tool_errors": 0, "generic": 0, "opaque": 0,
              "by_tool": Counter(), "by_code": Counter()}
    for event in events:
        if event.get("type") != "tool_result":
            continue
        result["tool_results"] += 1
        output = event.get("output")
        if not isinstance(output, str) or not output.startswith("error"):
            continue
        result["tool_errors"] += 1
        result["by_tool"][safe_name(event.get("tool"), "<invalid>")] += 1
        result["by_code"][error_code(output)] += 1
        result["generic"] += GENERIC in output
        result["opaque"] += bool(OPAQUE.fullmatch(output.strip()))
    return result


def message_metrics(messages):
    reasoning = sum(len(json.dumps(m["reasoning_content"], ensure_ascii=False)[1:-1].encode("utf-8"))
                    for m in messages if isinstance(m.get("reasoning_content"), str))
    total = len(json.dumps(messages, ensure_ascii=False, default=str).encode("utf-8")) if messages else 0
    markers = Counter(safe_name(key, "egin_<invalid>") for m in messages if m.get("role") == "user"
                     for key in m if isinstance(key, str) and key.startswith("egin_"))
    return {"reasoning_bytes": reasoning, "message_bytes": total, "markers": markers}


def session_record(data):
    events, stats = items(data, "events"), mapping(data, "stats")
    assistants = [e for e in events if e.get("type") == "assistant"]
    models = Counter(safe_name(e.get("model")) for e in assistants if e.get("model"))
    prompts = [number(e["usage"].get("prompt")) for e in assistants if isinstance(e.get("usage"), dict)
               and "prompt" in e["usage"]]
    compactions = number(mapping(data, "context_usage").get("compactions"))
    inflight = data.get("inflight") is True
    return {"model": models.most_common(1)[0][0] if models else "unknown",
            "model_calls": number(stats.get("model_calls")),
            "prompt_tokens": number(stats.get("prompt_tokens")),
            "cached_tokens": number(stats.get("cached_tokens")),
            "completion_tokens": number(stats.get("completion_tokens")),
            "reasoning_tokens": number(stats.get("reasoning_tokens")),
            "max_call_prompt": max(prompts) if prompts else None,
            "compactions": compactions,
            "inflight": inflight,
            "running_paused": data.get("status") == "running" and not inflight,
            "error": data.get("status") == "error",
            **tool_metrics(events), **message_metrics(items(data, "messages"))}


def ratio(part, whole):
    return round(part / whole, 4) if whole else 0.0


def calls_per_session(records):
    calls = sorted(r["model_calls"] for r in records)
    if not calls:
        return {"max": 0, "median": 0.0, "p90": 0, "zero_call_sessions": 0}
    return {"max": calls[-1], "median": float(statistics.median(calls)),
            "p90": calls[max(0, math.ceil(0.9 * len(calls)) - 1)],
            "zero_call_sessions": sum(1 for c in calls if c == 0)}


def largest_prompt(records):
    calls = [r["max_call_prompt"] for r in records if r["max_call_prompt"] is not None]
    if calls:
        return {"tokens": max(calls), "source": "single_call"}
    return {"tokens": max((r["prompt_tokens"] for r in records), default=0), "source": "session_total"}


def total(records, key):
    return sum(r[key] for r in records)


def counted(records, key):
    """Merge per-session counters, ordered by count descending then name."""
    result = Counter()
    for record in records:
        result.update(record[key])
    return dict(sorted(result.items(), key=lambda item: (-item[1], item[0])))


def flags(records, *keys):
    return {key: sum(1 for r in records if r[key]) for key in keys}


def summarise(records):
    results, errors = total(records, "tool_results"), total(records, "tool_errors")
    prompt, cached = total(records, "prompt_tokens"), total(records, "cached_tokens")
    markers = counted(records, "markers")
    return {
        "sessions": len(records),
        "model_calls": total(records, "model_calls"),
        "tool_results": results,
        "tool_errors": errors,
        "tool_error_rate": ratio(errors, results),
        "generic_invalid_arguments": {"count": total(records, "generic"),
                                      "rate": ratio(total(records, "generic"), results)},
        "opaque_errors": total(records, "opaque"),
        "errors_by_tool": counted(records, "by_tool"),
        "errors_by_code": counted(records, "by_code"),
        "calls_per_session": calls_per_session(records),
        "largest_prompt": largest_prompt(records),
        "reasoning_share_of_context_bytes": ratio(total(records, "reasoning_bytes"),
                                                  total(records, "message_bytes")),
        "reasoning_token_share": ratio(total(records, "reasoning_tokens"), total(records, "completion_tokens")),
        "cached": {"tokens": cached, "prompt_tokens": prompt, "ratio": ratio(cached, prompt)},
        "compactions": {"total": total(records, "compactions"),
                        "sessions": sum(1 for r in records if r["compactions"] > 0)},
        "egin_markers_in_context": {"nudges_total": sum(n for k, n in markers.items() if k in NUDGES),
                                    "by_key": markers},
        "session_state": flags(records, "inflight", "running_paused", "error"),
    }


def build_report(roots, include_fixtures=False):
    records, scanned, invalid, excluded = [], 0, 0, 0
    for path, fixture in checkpoint_files(roots):
        if fixture and not include_fixtures:
            excluded += 1
            continue
        scanned += 1
        data = load(path)
        if data is None:
            invalid += 1
        else:
            records.append(session_record(data))
    models = Counter(r["model"] for r in records)
    return {"files": {"scanned": scanned, "invalid": invalid, "excluded": excluded},
            "overall": summarise(records),
            "by_model": {m: summarise([r for r in records if r["model"] == m])
                         for m, _ in models.most_common()}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=Path,
                        help="Directory to scan for egin_sessions (repeatable)")
    parser.add_argument("--include-fixtures", action="store_true",
                        help="Also scan pytest* and test_* fixture folders")
    parser.add_argument("--json-out", type=Path, help="Also write the report to this file")
    args = parser.parse_args(argv)
    text = json.dumps(build_report(args.root or DEFAULT_ROOTS, args.include_fixtures), indent=2)
    if args.json_out:
        args.json_out.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
