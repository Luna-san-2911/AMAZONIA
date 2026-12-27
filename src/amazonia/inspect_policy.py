"""The inspection path policy shared by `local_inspection` and `inspect_roots`: the
best-effort credential deny-list and the too-wide-root test."""
from __future__ import annotations

from pathlib import Path

_NAMES = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".netrc", "_netrc", ".pgpass",
          ".git-credentials", ".npmrc", ".pypirc", ".env", ".git", "home-config.json", "appdata",
          ".mozilla", "user data", "login data", "web data", "local state", "cookies",
          "cookies.sqlite", "logins.json", "key3.db", "key4.db", "google-chrome", "chromium",
          "bravesoftware", "brave-browser", ".htpasswd", ".terraformrc"}
_SUFFIXES = (".pem", ".key", ".ppk", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".tfstate",
             ".tfvars", "_history")
_PAIRS = {(".docker", "config.json"), ("gh", "hosts.yml")}
_WORDS = ("credential", "secret", "token")


def denied_name(name: str) -> bool:
    n = name.casefold().rstrip(" .")
    return (n in _NAMES or n.startswith((".env.", ".yarnrc", "id_")) or n.endswith(_SUFFIXES)
            or any(word in n for word in _WORDS))


def denied_parts(parts) -> bool:
    folded = [p.casefold().rstrip(" .") for p in parts]
    return any(denied_name(p) for p in parts) or any(pair in _PAIRS for pair in zip(folded, folded[1:]))


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _too_wide(root: Path) -> bool:
    home = Path.home().resolve()
    return root.parent == root or root == Path(root.anchor) or _inside(home, root)
