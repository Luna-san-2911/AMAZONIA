"""Bounded adversarial checks prevent trusting a passthrough sandbox wrapper."""
from pathlib import Path

import pytest

from amazonia.process import Result
from amazonia.sandbox import inspect
from amazonia.storage import Blocked


def test_passthrough_wrapper_is_rejected(tmp_path):
    wrapper = tmp_path / "not-isolated.sh"
    wrapper.write_text("#!/bin/sh\ncd \"$1\"; shift; exec \"$@\"\n")
    wrapper.chmod(0o700)
    with pytest.raises(Blocked, match="file-isolation probe failed"):
        import os
        import sys
        from amazonia.process import run

        def passthrough(argv, **kwargs):
            return run([sys.executable, *argv[3:]], **kwargs)

        inspect(str(wrapper), runner=passthrough if os.name == "nt" else run)


def test_mock_boundary_wrapper_passes_basic_filesystem_checks(tmp_path):
    wrapper = tmp_path / "mock-wrapper"
    wrapper.write_text("#!/bin/sh\nexit 1\n")
    wrapper.chmod(0o700)
    seen = []
    def protected(argv, *, cwd, **kwargs):
        seen.append(argv[-1])
        if "allowed.txt" in argv[-1]:
            (Path(cwd) / "allowed.txt").write_text("ok")
            return Result(0, "", "")
        return Result(1, "", "outside path denied")
    report = inspect(str(wrapper), runner=protected)
    assert report["passed"] is True
    assert report["network_egress_verified"] is False
    assert report["credentials_isolation_verified"] is False
    assert len(seen) == 3


def test_sandbox_check_requires_configured_wrapper(monkeypatch):
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX", raising=False)
    with pytest.raises(Blocked, match="No executable"):
        inspect()
