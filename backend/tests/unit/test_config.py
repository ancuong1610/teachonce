from app.core.config import Settings


def test_settings_reads_storage_configuration(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://localhost:27017")
    monkeypatch.setenv("MINIO_ENDPOINT", "localhost:9000")

    settings = Settings()

    assert settings.mongodb_uri == "mongodb://localhost:27017"
    assert settings.minio_endpoint == "localhost:9000"
