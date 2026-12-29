"""The shared native-test guard names the expected receipt path; no real binary is needed."""
import json

import pytest

from amazonia.storage import Store

from .native_state import ENV, receipt_path, verified_native_binary


def test_receipt_path_is_where_the_runtime_reads_it(tmp_path):
    assert receipt_path(tmp_path) == tmp_path / "runtime" / "egin.json"
    Store(tmp_path).put("runtime", "egin", {"revision": "x"})
    assert json.loads((tmp_path / "runtime" / "egin.json").read_text()) == {"revision": "x"}


def test_unset_state_skips(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    with pytest.raises(pytest.skip.Exception, match=ENV):
        verified_native_binary(monkeypatch)


def test_state_without_the_receipt_fails_naming_the_path(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV, str(tmp_path))
    with pytest.raises(pytest.fail.Exception) as raised:
        verified_native_binary(monkeypatch)
    message = str(raised.value)
    assert str(tmp_path / "runtime" / "egin.json") in message and ENV in message


def test_state_with_an_unusable_receipt_fails_naming_the_path(tmp_path, monkeypatch):
    Store(tmp_path).put("runtime", "egin", {"revision": "not-the-pinned-one"})
    monkeypatch.setenv(ENV, str(tmp_path))
    monkeypatch.delenv("AMAZONIA_EGIN_BIN", raising=False)
    monkeypatch.delenv("AMAZONIA_EGIN_SHA256", raising=False)
    with pytest.raises(pytest.fail.Exception) as raised:
        verified_native_binary(monkeypatch)
    assert str(tmp_path / "runtime" / "egin.json") in str(raised.value)


def test_a_verified_receipt_exports_the_binary(tmp_path, monkeypatch):
    from amazonia import egin_runtime
    from amazonia.storage import checksum
    binary = tmp_path / "egin"
    binary.write_text("placeholder")
    state = tmp_path / "state"
    Store(state).put("runtime", "egin", {"revision": egin_runtime.EGIN_REVISION, "path": str(binary),
                                        "sha256": checksum(binary)})
    monkeypatch.setenv(ENV, str(state))
    monkeypatch.delenv("AMAZONIA_EGIN_BIN", raising=False)
    monkeypatch.delenv("AMAZONIA_EGIN_SHA256", raising=False)
    path, sha = verified_native_binary(monkeypatch)
    assert path == binary.resolve() and sha == checksum(binary)
