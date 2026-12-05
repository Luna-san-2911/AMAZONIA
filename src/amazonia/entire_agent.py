"""Entire external agent protocol v1 for AMAZONIA's native Egin checkpoints.

Installed as \`entire-agent-amazonia\`. Entire is optional: only an operator
running \`entire enable --agent amazonia\` activates local Git hook capture.
We enforce manual checkpoint pushes for public-repository privacy.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .storage import Blocked, atomic_bytes, canonical, ident

MAX_TRANSCRIPT = 16_000_000
TYPES = {"session-start": 1, "turn-start": 2, "stop": 3, "session-end": 5}


def _root(path="."):
    path = Path(path).resolve(strict=True)
    result = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                            capture_output=True, text=True, check=True, timeout=15)
    return Path(result.stdout.strip()).resolve(strict=True)


def _common_dir(repo):
    value = subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
                           capture_output=True, text=True, check=True, timeout=15).stdout.strip()
    path = Path(value)
    return (repo / path).resolve(strict=True) if not path.is_absolute() else path.resolve(strict=True)


def session_dir(repo):
    return _common_dir(_root(repo)) / "amazonia-entire-sessions"


def session_file(repo, session_id):
    return session_dir(repo) / (ident(session_id) + ".json")


def _safe_ref(path, repo):
    target = Path(path).resolve()
    parent = session_dir(repo).resolve()
    if target.parent != parent or target.suffix != ".json":
        raise Blocked("Entire transcript must stay inside its registered Git session directory")
    ident(target.stem)
    return target


def _input():
    raw = sys.stdin.buffer.read(MAX_TRANSCRIPT + 1)
    if len(raw) > MAX_TRANSCRIPT:
        raise Blocked("Oversized Entire integration payload")
    return json.loads(raw)


def _enabled(repo):
    return (_common_dir(repo) / "amazonia-entire-enabled").is_file()


def _policy(repo):
    return _common_dir(repo) / "entire" / "checkpoint-push-policy"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="entire-agent-amazonia")
    parser.add_argument("command", choices=[
        "info", "detect", "get-session-id", "get-session-dir", "resolve-session-file",
        "read-session", "write-session", "read-transcript", "chunk-transcript",
        "reassemble-transcript", "format-resume-command", "parse-hook",
        "install-hooks", "uninstall-hooks", "are-hooks-installed"])
    parser.add_argument("--repo-path", default=".")
    parser.add_argument("--session-dir", default="")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--session-ref", default="")
    parser.add_argument("--max-size", type=int, default=1_000_000)
    parser.add_argument("--hook", default="")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "info":
            output = {"protocol_version": 1, "name": "amazonia",
                      "type": "AMAZONIA", "description": "AMAZONIA Egin project coding sessions",
                      "protected_dirs": [".amazonia", ".entire"],
                      "hook_names": list(TYPES), "capabilities": {
                          "hooks": True, "transcript_analyzer": False,
                          "transcript_preparer": False, "token_calculator": False,
                          "text_generator": False, "hook_response_writer": False,
                          "subagent_aware_extractor": False}}
        elif args.command == "detect":
            output = {"present": True}
        elif args.command == "get-session-id":
            data = _input()
            output = {"session_id": ident(data["session_id"])}
        elif args.command == "get-session-dir":
            output = {"session_dir": str(session_dir(args.repo_path))}
        elif args.command == "resolve-session-file":
            p = Path(args.session_dir).resolve()
            if p != session_dir(args.repo_path).resolve():
                raise Blocked("Entire session directory mismatch")
            output = {"session_file": str(_safe_ref(p / (ident(args.session_id) + ".json"),
                                                   args.repo_path))}
        elif args.command == "read-session":
            data = _input()
            repo = _root()
            session_id = ident(data["session_id"])
            target = _safe_ref(data["session_ref"], repo)
            if target != session_file(repo, session_id) or not target.is_file():
                raise Blocked("Entire session is not available")
            meta_path = target.with_suffix(".meta.json")
            metadata = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
            output = {"session_id": session_id, "agent_name": "amazonia",
                      "repo_path": str(repo), "session_ref": str(target),
                      "start_time": datetime.fromtimestamp(target.stat().st_mtime, timezone.utc).isoformat(),
                      "native_data": None,
                      "modified_files": metadata.get("modified_files", []),
                      "new_files": metadata.get("new_files", []),
                      "deleted_files": metadata.get("deleted_files", [])}
        elif args.command == "write-session":
            data = _input()
            repo = _root()
            target = session_file(repo, ident(data["session_id"]))
            if _safe_ref(data["session_ref"], repo) != target:
                raise Blocked("Entire session restore path mismatch")
            raw = base64.b64decode(data["native_data"], validate=True)
            if len(raw) > MAX_TRANSCRIPT:
                raise Blocked("Transcript restore exceeds bound")
            atomic_bytes(target, raw)
            return 0
        elif args.command == "read-transcript":
            target = _safe_ref(args.session_ref, _root())
            if not target.is_file() or target.stat().st_size > MAX_TRANSCRIPT:
                raise Blocked("Invalid or oversized Egin checkpoint")
            sys.stdout.buffer.write(target.read_bytes())
            return 0
        elif args.command == "chunk-transcript":
            raw = sys.stdin.buffer.read(MAX_TRANSCRIPT + 1)
            if not 1 <= args.max_size <= MAX_TRANSCRIPT or len(raw) > MAX_TRANSCRIPT:
                raise Blocked("Invalid transcript chunk size")
            output = {"chunks": [base64.b64encode(raw[i:i+args.max_size]).decode("ascii")
                                 for i in range(0, len(raw), args.max_size)]}
        elif args.command == "reassemble-transcript":
            data = _input()
            raw = b"".join(base64.b64decode(chunk, validate=True) for chunk in data["chunks"])
            if len(raw) > MAX_TRANSCRIPT:
                raise Blocked("Restored transcript is oversized")
            sys.stdout.buffer.write(raw)
            return 0
        elif args.command == "format-resume-command":
            ident(args.session_id)
            output = {"command": "amazonia projects --refresh"}
        elif args.command == "parse-hook":
            data = _input()
            kind = args.hook
            if kind not in TYPES:
                raise ValueError("Unsupported Entire hook")
            output = {"type": TYPES[kind], "session_id": ident(data["session_id"]),
                      "session_ref": str(_safe_ref(data["session_ref"], _root())),
                      "timestamp": data.get("timestamp", datetime.now(timezone.utc).isoformat())}
        elif args.command == "install-hooks":
            repo = _root()
            common = _common_dir(repo)
            flag = common / "amazonia-entire-enabled"
            if flag.is_symlink():
                raise Blocked("Unsafe Entire capture configuration")
            # Entire's policy is clone-local. Manual means ordinary git push
            # never publishes transcripts, even to a public GitHub repository.
            policy = _policy(repo)
            policy.parent.mkdir(parents=True, exist_ok=True)
            if policy.is_symlink():
                raise Blocked("Unsafe Entire checkpoint push policy")
            atomic_bytes(policy, b"manual\n")
            atomic_bytes(flag, b"local-only\n")
            output = {"hooks_installed": 4}
        elif args.command == "are-hooks-installed":
            output = {"installed": _enabled(_root())}
        elif args.command == "uninstall-hooks":
            repo = _root()
            (_common_dir(repo) / "amazonia-entire-enabled").unlink(missing_ok=True)
            return 0
        else:
            raise ValueError("Unsupported Entire command")
        print(json.dumps(output))
        return 0
    except (Blocked, ValueError, KeyError, TypeError, OSError,
            subprocess.SubprocessError, UnicodeError) as exc:
        print("AMAZONIA Entire integration failed: " + type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
