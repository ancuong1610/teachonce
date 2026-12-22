from app.core.config import Settings


def test_settings_reads_storage_configuration(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://localhost:27017")

    settings = Settings()

    assert settings.mongodb_uri == "mongodb://localhost:27017"
