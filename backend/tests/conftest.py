from types import SimpleNamespace

import pytest

from app import connection_bindings


@pytest.fixture(autouse=True)
def empty_legacy_binding_store(monkeypatch):
    """Legacy execution tests have no managed bindings and need no real Mongo."""
    if not getattr(connection_bindings.settings, "google_connections_enabled", False):
        monkeypatch.setattr(
            connection_bindings, "bindings_collection", lambda: SimpleNamespace(find_one=lambda _: None),
        )
