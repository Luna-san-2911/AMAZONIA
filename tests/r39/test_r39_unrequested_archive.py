"""F1.4: `user_turns` moves with its chat on archive and comes back on restore.

Modelled on tests/r38/test_r38_session_archive.py (round trip of NAME_KEYED records).
"""
from __future__ import annotations

import base64

from amazonia.session_archive import ARCHIVE, archive, restore
from amazonia.user_turn import COLLECTION, record_user_turn

from r38.conftest import binary  # noqa: F401
from r38.test_r38_migration import keys  # noqa: F401
from r38.test_r38_session_archive import seeded  # noqa: F401


def test_user_turns_round_trips_through_archive_and_restore(home, seeded):  # noqa: F811
    name = "pr33-generic-paused"
    record_user_turn(home.store, name, "please register project proj-x")
    before = home.store.path(COLLECTION, name).read_bytes()
    entry, = archive(home.store, name, yes=True)["archived"]
    stored = home.store.get(ARCHIVE, entry["archive_id"])
    assert base64.b64decode(stored["records"][COLLECTION]["raw"]) == before
    assert not home.store.path(COLLECTION, name).exists()
    restore(home.store, entry["archive_id"], yes=True)
    assert home.store.path(COLLECTION, name).read_bytes() == before
