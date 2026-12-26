from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.codex_model import (
    DEFAULT_CODEX_EXECUTABLE,
    DEFAULT_CODEX_MODEL,
    DEFAULT_CODEX_TIMEOUT_SECONDS,
    MAX_CODEX_TIMEOUT_SECONDS,
    MIN_CODEX_TIMEOUT_SECONDS,
)
from app.trial_runner import (
    DEFAULT_TRIAL_TIMEZONE,
    MIN_TRIAL_TIMEOUT_SECONDS,
    max_trial_duration_seconds,
    validate_timezone,
)


class Settings(BaseSettings):
    mongodb_uri: str = "mongodb://localhost:27017"
    google_connections_enabled: bool = Field(default=False, validation_alias="TEACHONCE_GOOGLE_CONNECTIONS_ENABLED")
    google_client_id: str = Field(default="", validation_alias="TEACHONCE_GOOGLE_CLIENT_ID")
    google_client_secret: SecretStr = Field(default=SecretStr(""), validation_alias="TEACHONCE_GOOGLE_CLIENT_SECRET")
    google_n8n_container_name: str = Field(default="", validation_alias="TEACHONCE_GOOGLE_N8N_CONTAINER_NAME")
    google_dashboard_origin: str = Field(default="http://localhost:5173", validation_alias="TEACHONCE_GOOGLE_DASHBOARD_ORIGIN")
    google_callback_url: str = Field(default="http://localhost:8000/api/v1/connections/google/callback", validation_alias="TEACHONCE_GOOGLE_CALLBACK_URL")

    @model_validator(mode="after")
    def _local_google_setup(self) -> "Settings":
        from urllib.parse import urlsplit
        dashboard = urlsplit(self.google_dashboard_origin)
        _ = dashboard.port
        if (dashboard.scheme != "http" or dashboard.hostname != "localhost" or dashboard.username
                or dashboard.password or dashboard.query or dashboard.fragment or dashboard.path not in ("", "/")):
            raise ValueError("Google dashboard CORS origin must be an exact http://localhost origin")
        self.google_dashboard_origin = self.google_dashboard_origin.rstrip("/")
        if self.google_connections_enabled:
            callback = urlsplit(self.google_callback_url)
            for url in (callback,):
                if url.scheme != "http" or url.hostname != "localhost" or url.username or url.password or url.query or url.fragment:
                    raise ValueError("Google connections currently support only local http://localhost URLs")
            if callback.path != "/api/v1/connections/google/callback":
                raise ValueError("Invalid Google dashboard or callback path")
        return self

    spreadsheet: Literal["excel", "sheets"] = Field(
        default="excel",
        validation_alias=AliasChoices("TEACHONCE_SPREADSHEET", "spreadsheet"),
    )
    draft_provider: str = Field(
        default="unavailable",
        validation_alias=AliasChoices("TEACHONCE_DRAFT_PROVIDER", "draft_provider"),
    )
    model_provider: Literal["openrouter", "codex_cli"] = Field(
        default="openrouter",
        validation_alias=AliasChoices("TEACHONCE_MODEL_PROVIDER", "model_provider"),
    )
    codex_model: str = Field(
        default=DEFAULT_CODEX_MODEL,
        validation_alias=AliasChoices("TEACHONCE_CODEX_MODEL", "codex_model"),
    )
    codex_executable: str = Field(
        default=DEFAULT_CODEX_EXECUTABLE,
        validation_alias=AliasChoices("TEACHONCE_CODEX_EXECUTABLE", "codex_executable"),
    )
    codex_timeout_seconds: int = Field(
        default=DEFAULT_CODEX_TIMEOUT_SECONDS,
        ge=MIN_CODEX_TIMEOUT_SECONDS,
        le=MAX_CODEX_TIMEOUT_SECONDS,
        validation_alias=AliasChoices("TEACHONCE_CODEX_TIMEOUT_SECONDS", "codex_timeout_seconds"),
    )
    draft_timeout_seconds: int = Field(
        default=600,
        gt=0,
        validation_alias=AliasChoices("TEACHONCE_DRAFT_TIMEOUT_SECONDS", "draft_timeout_seconds"),
    )
    trial_container_name: str = Field(
        default="",
        validation_alias=AliasChoices("TEACHONCE_TRIAL_CONTAINER_NAME", "trial_container_name"),
    )
    trial_gmail_credential_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID", "trial_gmail_credential_id"
        ),
    )
    trial_excel_credential_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "TEACHONCE_TRIAL_EXCEL_CREDENTIAL_ID", "trial_excel_credential_id"
        ),
    )
    trial_workbook_id: str = Field(
        default="",
        validation_alias=AliasChoices("TEACHONCE_TRIAL_WORKBOOK_ID", "trial_workbook_id"),
    )
    trial_worksheet_id: str = Field(
        default="",
        validation_alias=AliasChoices("TEACHONCE_TRIAL_WORKSHEET_ID", "trial_worksheet_id"),
    )
    trial_sheets_credential_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "TEACHONCE_TRIAL_SHEETS_CREDENTIAL_ID", "trial_sheets_credential_id"
        ),
    )
    trial_spreadsheet_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "TEACHONCE_TRIAL_SPREADSHEET_ID", "trial_spreadsheet_id"
        ),
    )
    trial_sheet_name: str = Field(
        default="Invoices",
        validation_alias=AliasChoices(
            "TEACHONCE_TRIAL_SHEET_NAME", "trial_sheet_name"
        ),
    )
    trial_label_id: str = Field(
        default="",
        validation_alias=AliasChoices("TEACHONCE_TRIAL_LABEL_ID", "trial_label_id"),
    )
    trial_timeout_seconds: int = Field(
        default=120,
        ge=MIN_TRIAL_TIMEOUT_SECONDS,
        validation_alias=AliasChoices("TEACHONCE_TRIAL_TIMEOUT_SECONDS", "trial_timeout_seconds"),
    )

    trial_timezone: str = Field(
        default=DEFAULT_TRIAL_TIMEZONE,
        validation_alias=AliasChoices("TEACHONCE_TRIAL_TIMEZONE", "trial_timezone"),
    )

    live_run_enabled: bool = Field(default=False, validation_alias="TEACHONCE_LIVE_RUN_ENABLED")
    live_run_container_name: str = Field(default="", validation_alias="TEACHONCE_LIVE_RUN_CONTAINER_NAME")
    live_run_gmail_credential_id: str = Field(default="", validation_alias="TEACHONCE_LIVE_RUN_GMAIL_CREDENTIAL_ID")
    live_run_excel_credential_id: str = Field(default="", validation_alias="TEACHONCE_LIVE_RUN_EXCEL_CREDENTIAL_ID")
    live_run_workbook_id: str = Field(default="", validation_alias="TEACHONCE_LIVE_RUN_WORKBOOK_ID")
    live_run_worksheet_id: str = Field(default="", validation_alias="TEACHONCE_LIVE_RUN_WORKSHEET_ID")
    live_run_sheets_credential_id: str = Field(
        default="", validation_alias="TEACHONCE_LIVE_RUN_SHEETS_CREDENTIAL_ID"
    )
    live_run_spreadsheet_id: str = Field(
        default="", validation_alias="TEACHONCE_LIVE_RUN_SPREADSHEET_ID"
    )
    live_run_sheet_name: str = Field(
        default="Invoices", validation_alias="TEACHONCE_LIVE_RUN_SHEET_NAME"
    )
    live_run_label_id: str = Field(default="", validation_alias="TEACHONCE_LIVE_RUN_LABEL_ID")
    live_run_timeout_seconds: int = Field(
        default=300,
        ge=MIN_TRIAL_TIMEOUT_SECONDS,
        le=3600,
        validation_alias="TEACHONCE_LIVE_RUN_TIMEOUT_SECONDS",
    )

    @field_validator("codex_model", "codex_executable")
    @classmethod
    def _check_codex_setting(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
            raise ValueError("Codex CLI settings must be non-empty single-line values")
        return cleaned

    @field_validator("trial_timezone")
    @classmethod
    def _check_trial_timezone(cls, value: str) -> str:
        return validate_timezone(value)

    @model_validator(mode="after")
    def _check_draft_timeout_exceeds_trial(self) -> "Settings":
        max_trial = max_trial_duration_seconds(self.trial_timeout_seconds)
        if self.draft_timeout_seconds <= max_trial:
            raise ValueError(
                f"TEACHONCE_DRAFT_TIMEOUT_SECONDS ({self.draft_timeout_seconds}) must be "
                f"greater than the longest possible trial ({max_trial}s)."
            )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
