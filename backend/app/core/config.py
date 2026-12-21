from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    mongodb_uri: str = "mongodb://localhost:27017"
    minio_endpoint: str = "localhost:9000"
    draft_provider: str = Field(
        default="unavailable",
        validation_alias=AliasChoices("TEACHONCE_DRAFT_PROVIDER", "draft_provider"),
    )
    draft_timeout_seconds: int = Field(
        default=600,
        gt=0,
        validation_alias=AliasChoices("TEACHONCE_DRAFT_TIMEOUT_SECONDS", "draft_timeout_seconds"),
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
