"""Build and replay a candidate diff using a private Git index."""
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

from .storage import Blocked, atomic_bytes, checksum
from .workspace_paths import entries, workspace_path


def review_patch(root, evidence, base):
    with tempfile.TemporaryDirectory(dir=evidence) as tmp:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_INDEX_FILE=str(Path(tmp).resolve() / "index"), GIT_TERMINAL_PROMPT="0")

        def git(*args, data=b""):
            command = ["git", "--literal-pathspecs", "-c", "core.fsmonitor=false",
                       "-c", "core.hooksPath=" + tmp, *args]
            try:
                with tempfile.TemporaryFile() as output:
                    result = subprocess.run(command, input=data, stdout=output, stderr=subprocess.DEVNULL,
                                            cwd=root, env=env, timeout=30)
                    if result.returncode or output.tell() > 16_000_000:
                        raise Blocked("Cannot verify candidate patch at Git " + args[0])
                    output.seek(0)
                    return output.read()
            except subprocess.TimeoutExpired as exc:
                raise Blocked("Git patch review timed out") from exc

        git("read-tree", base)
        ignored = set(git("ls-files", "--others", "--ignored", "--exclude-standard", "-z").decode().split("\0"))
        if any(path.relative_to(root).as_posix() in ignored for path in entries(root)):
            raise Blocked("Reviewed snapshot includes Git-ignored files. Reconcile before creating a patch")
        names = git("ls-files", "-z", "--modified", "--deleted", "--others", "--exclude-standard")
        paths = sorted(set(filter(None, names.decode("utf8").split("\0"))))
        if not paths:
            return None
        for name in paths:
            if workspace_path(root, name, create=True).is_dir():
                raise Blocked("A submodule needs separate review")
        git("add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul",
            data=("\0".join(paths) + "\0").encode("utf8"))
        opts = ("diff", "--cached", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color")
        git(*opts, "--check", base)
        patch = git(*opts, "--binary", "--full-index", base)
        if not patch:
            return None
        files = git(*opts, "-z", "--name-only", base).decode().rstrip("\0").split("\0")
        tree = git("write-tree")
        git("read-tree", base)
        git("apply", "--cached", "--whitespace=nowarn", "-", data=patch)
        if git("write-tree") != tree:
            raise Blocked("Patch replay produced a different Git tree")
        path = evidence / ("review-" + uuid4().hex + ".patch")
        atomic_bytes(path, patch)
        return {"path": str(path), "sha256": checksum(path), "base": base,
                "tree": tree.decode().strip(), "files": files, "replayed": True}


def require_patch(receipt):
    patch = receipt.get("patch")
    if patch:
        path = Path(patch["path"])
        if not path.is_file() or checksum(path) != patch["sha256"]:
            raise Blocked("Missing or stale review patch. Reconcile the verified worktree")
