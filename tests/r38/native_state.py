"""One shared guard for the native tests that need the installed Egin binary.

AMAZONIA_EGIN_TEST_STATE unset: the native test is skipped. Set: the test is wanted, so a state
directory without a usable receipt fails with the path that was expected instead of an obscure
"Install the pinned Egin runtime" from deep inside the runtime.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from amazonia import egin_runtime
from amazonia.storage import Blocked, Store

ENV = "AMAZONIA_EGIN_TEST_STATE"


def receipt_path(state) -> Path:
    """Where the installer writes the Egin receipt: <state>/runtime/egin.json."""
    return Store(Path(state)).path("runtime", "egin")


def verified_native_binary(monkeypatch):
    """(binary, sha256) of the installed Egin, also exported as AMAZONIA_EGIN_BIN/SHA256."""
    source = os.environ.get(ENV)
    if not source:
        pytest.skip(f"Set {ENV} to the installed Egin state directory")
    path = receipt_path(source)
    if not path.is_file():
        pytest.fail(f"{ENV}={source} has no Egin receipt: expected the file {path}. Point {ENV} at the "
                    "state directory that `amazonia install` filled (the one holding runtime/egin.json), "
                    f"or unset {ENV} to skip the native tests", pytrace=False)
    try:
        binary, sha = egin_runtime.verified_binary(Store(Path(source)))
    except Blocked as exc:
        pytest.fail(f"{ENV}={source}: the Egin receipt {path} is unusable: {exc}", pytrace=False)
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    return binary, sha
