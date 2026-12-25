import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app import ai_provider, codex_model
from app.codex_model import (
    DEFAULT_CODEX_MODEL,
    DISABLED_FEATURES,
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    CodexCliStructuredModel,
    CodexModelError,
    build_codex_subprocess_env,
    is_strict_output_schema,
    resolve_codex_executable,
)
from app.core.config import Settings, settings
from app.draft_provider import ProviderNotConfiguredError

REPO_ROOT = Path(__file__).resolve().parents[2]

STRICT_SCHEMA = {
    "type": "object",
    "properties": {
        "match": {
            "type": "string",
            "enum": ["gmail_invoices_to_excel", "other_task", "unclear"],
        },
        "emailSearch": {"type": ["string", "null"]},
        "columns": {
            "type": "array",
            "items": {"type": "string", "enum": ["From", "Subject"]},
        },
    },
    "required": ["match", "emailSearch", "columns"],
    "additionalProperties": False,
}

NON_STRICT_SCHEMA = {
    "$defs": {"Step": {"type": "object", "properties": {"id": {"type": "string"}}}},
    "type": "object",
    "properties": {"steps": {"type": "array", "items": {"$ref": "#/$defs/Step"}}},
    "required": ["steps"],
}


def _flag_value(argv: list[str], flag: str) -> str:
    idx = argv.index(flag)
    return argv[idx + 1]


def _disabled_features(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, token in enumerate(argv) if token == "--disable"]


def test_config_defaults_and_validation(monkeypatch):
    monkeypatch.delenv("TEACHONCE_MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("TEACHONCE_CODEX_MODEL", raising=False)
    monkeypatch.delenv("TEACHONCE_CODEX_EXECUTABLE", raising=False)
    monkeypatch.delenv("TEACHONCE_CODEX_TIMEOUT_SECONDS", raising=False)

    cfg = Settings()
    assert cfg.model_provider == "openrouter"
    assert cfg.codex_model == DEFAULT_CODEX_MODEL
    assert cfg.codex_executable == "codex"
    assert cfg.codex_timeout_seconds == 120

    monkeypatch.setenv("TEACHONCE_MODEL_PROVIDER", "codex_cli")
    monkeypatch.setenv("TEACHONCE_CODEX_TIMEOUT_SECONDS", "90")
    cfg = Settings()
    assert cfg.model_provider == "codex_cli"
    assert cfg.codex_timeout_seconds == 90

    monkeypatch.setenv("TEACHONCE_MODEL_PROVIDER", "invalid_provider")
    with pytest.raises(ValidationError):
        Settings()

    monkeypatch.setenv("TEACHONCE_MODEL_PROVIDER", "codex_cli")
    monkeypatch.setenv("TEACHONCE_CODEX_TIMEOUT_SECONDS", "9999")
    with pytest.raises(ValidationError):
        Settings()

    monkeypatch.setenv("TEACHONCE_CODEX_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("TEACHONCE_CODEX_MODEL", "   ")
    with pytest.raises(ValidationError):
        Settings()

    monkeypatch.setenv("TEACHONCE_CODEX_MODEL", "gpt-6.2-sol")
    monkeypatch.setenv("TEACHONCE_CODEX_EXECUTABLE", "codex\n--danger")
    with pytest.raises(ValidationError):
        Settings()


def test_is_strict_output_schema():
    assert is_strict_output_schema(STRICT_SCHEMA) is True
    assert is_strict_output_schema(NON_STRICT_SCHEMA) is False
    assert is_strict_output_schema(None) is False
    assert is_strict_output_schema({"type": "object", "properties": {}, "required": []}) is False
    assert is_strict_output_schema(
        {
            "type": "object",
            "properties": {"a": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
            "required": ["a"],
            "additionalProperties": False,
        }
    ) is False


def test_real_ai_schemas_compatibility():
    intent = pytest.importorskip("teachonce_ai.intent")
    change = pytest.importorskip("teachonce_ai.change")
    assert is_strict_output_schema(intent.intent_output_schema()) is True
    assert is_strict_output_schema(change.change_output_schema()) is True


def test_generate_flags_stdin_privacy_schema_and_temp_cleanup(monkeypatch):
    captured: dict = {}
    secret_marker = "SYNTHETIC_PACKET_SECRET_SUBJECT_12345"

    def fake_runner(argv, **kwargs):
        captured["argv"] = list(argv)
        captured["kwargs"] = dict(kwargs)
        work_dir = Path(_flag_value(argv, "-C"))
        output_path = Path(_flag_value(argv, "--output-last-message"))
        schema_path = Path(_flag_value(argv, "--output-schema"))
        captured["work_dir"] = work_dir
        captured["output_path"] = output_path
        captured["schema_exists_during_run"] = schema_path.is_file()
        captured["schema_loaded"] = json.loads(schema_path.read_text(encoding="utf-8"))
        output_path.write_text(
            json.dumps({"match": "other_task", "emailSearch": None, "columns": []}),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(
            argv, returncode=0, stdout=b"raw-stdout-noise", stderr=b"raw-stderr-noise"
        )

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(
        model_id="gpt-6.2-sol",
        executable="codex",
        timeout_seconds=45,
        runner=fake_runner,
    )
    request = {
        "instructions": "Classify task.",
        "taskDescription": secret_marker,
        "outputSchema": STRICT_SCHEMA,
    }

    result = model.generate(request, max_output_tokens=512)

    assert result == {"match": "other_task", "emailSearch": None, "columns": []}
    argv = captured["argv"]
    kwargs = captured["kwargs"]

    assert argv[0] == "C:/fake/codex.exe"
    assert argv[1] == "exec"
    assert argv[-1] == "-"
    for required_flag in (
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--no-subagents",
        "--no-read-memories",
    ):
        assert required_flag in argv
    assert _flag_value(argv, "--sandbox") == "read-only"
    assert _flag_value(argv, "--web-search") == "disabled"
    assert _flag_value(argv, "--reasoning-summary") == "none"
    assert _flag_value(argv, "--verbosity") == "low"
    assert _flag_value(argv, "--effort") == "low"
    assert _flag_value(argv, "--model") == "gpt-6.2-sol"
    assert set(_disabled_features(argv)) == set(DISABLED_FEATURES)
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv
    assert "--dangerously-bypass-hook-trust" not in argv

    # Packet data must live only in UTF-8 stdin JSON, never in argv.
    assert secret_marker not in " ".join(argv)
    stdin_text = kwargs["input"].decode("utf-8")
    assert secret_marker in stdin_text
    assert "untrusted data" in stdin_text.lower()
    assert kwargs["shell"] is False
    assert kwargs["timeout"] == 45
    assert kwargs["stdout"] is subprocess.PIPE
    assert kwargs["stderr"] is subprocess.PIPE

    # Strict schema passed as --output-schema file during run.
    assert captured["schema_exists_during_run"] is True
    assert captured["schema_loaded"] == STRICT_SCHEMA

    # Temporary directory is outside the repo and cleaned up afterward.
    work_dir = captured["work_dir"]
    assert not work_dir.resolve().is_relative_to(REPO_ROOT.resolve())
    assert not work_dir.exists()


def test_generate_omits_output_schema_when_non_strict(monkeypatch):
    captured: dict = {}

    def fake_runner(argv, **kwargs):
        captured["argv"] = list(argv)
        captured["stdin"] = kwargs["input"].decode("utf-8")
        output_path = Path(_flag_value(argv, "--output-last-message"))
        output_path.write_text(json.dumps({"steps": []}), encoding="utf-8")
        return subprocess.CompletedProcess(argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=fake_runner)

    result = model.generate({"outputSchema": NON_STRICT_SCHEMA}, max_output_tokens=256)

    assert result == {"steps": []}
    assert "--output-schema" not in captured["argv"]
    assert "$defs" in captured["stdin"]


@pytest.mark.parametrize(
    ("returncode", "stderr", "expected_code"),
    [
        (1, b"Error: usage limit reached SECRET_TOKEN_123", "codex_quota_exceeded"),
        (1, b"Error: please log in first SECRET_TOKEN_123", "codex_auth_required"),
        (2, b"boom SECRET_TOKEN_123 raw stderr", "codex_failed"),
    ],
)
def test_nonzero_exit_errors_are_generic_and_clean_up(
    monkeypatch, returncode, stderr, expected_code
):
    work_dirs: list[Path] = []

    def fake_runner(argv, **kwargs):
        work_dirs.append(Path(_flag_value(argv, "-C")))
        return subprocess.CompletedProcess(argv, returncode=returncode, stdout=b"RAW_OUT", stderr=stderr)

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=fake_runner)

    with pytest.raises(CodexModelError) as exc_info:
        model.generate({"taskDescription": "SECRET_PACKET"}, max_output_tokens=100)

    assert exc_info.value.code == expected_code
    message = str(exc_info.value)
    for forbidden in ("SECRET_TOKEN_123", "SECRET_PACKET", "RAW_OUT", "codex.exe", "--model"):
        assert forbidden not in message
    assert len(work_dirs) == 1
    assert not work_dirs[0].exists()


def test_timeout_error_is_generic_and_cleans_up(monkeypatch):
    work_dirs: list[Path] = []

    def fake_runner(argv, **kwargs):
        work_dirs.append(Path(_flag_value(argv, "-C")))
        raise subprocess.TimeoutExpired(argv, timeout=10, output=b"RAW_OUT", stderr=b"RAW_ERR")

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(timeout_seconds=10, runner=fake_runner)

    with pytest.raises(CodexModelError) as exc_info:
        model.generate({"taskDescription": "SECRET_PACKET"}, max_output_tokens=100)

    assert exc_info.value.code == "codex_timeout"
    assert "RAW_OUT" not in str(exc_info.value)
    assert "SECRET_PACKET" not in str(exc_info.value)
    assert not work_dirs[0].exists()


@pytest.mark.parametrize(
    "content",
    [
        "not json at all SECRET_LEAK",
        '["a", "list", "not", "object"]',
        "42",
        None,
    ],
)
def test_malformed_or_non_object_output_rejected(monkeypatch, content):
    def fake_runner(argv, **kwargs):
        if content is not None:
            Path(_flag_value(argv, "--output-last-message")).write_text(content, encoding="utf-8")
        return subprocess.CompletedProcess(argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=fake_runner)

    with pytest.raises(CodexModelError) as exc_info:
        model.generate({"ok": True}, max_output_tokens=100)

    assert exc_info.value.code == "codex_malformed_output"
    assert "SECRET_LEAK" not in str(exc_info.value)


def test_input_and_output_size_bounds(monkeypatch):
    def fake_runner(argv, **kwargs):
        Path(_flag_value(argv, "--output-last-message")).write_text(
            json.dumps({"data": "x" * (MAX_OUTPUT_BYTES + 10)}), encoding="utf-8"
        )
        return subprocess.CompletedProcess(argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=fake_runner)

    with pytest.raises(CodexModelError) as exc_in:
        model.generate({"blob": "a" * (MAX_INPUT_BYTES + 10)}, max_output_tokens=100)
    assert exc_in.value.code == "codex_input_too_large"

    with pytest.raises(CodexModelError) as exc_out:
        model.generate({"ok": True}, max_output_tokens=100)
    assert exc_out.value.code == "codex_output_too_large"


def test_missing_cli_raises_generic_error(monkeypatch):
    monkeypatch.setattr(codex_model.shutil, "which", lambda _name: None)

    with pytest.raises(CodexModelError) as exc_info:
        CodexCliStructuredModel(executable="missing-codex-binary")

    assert exc_info.value.code == "codex_missing"
    assert "missing-codex-binary" not in str(exc_info.value)


def test_ai_provider_injects_codex_model_without_openrouter_vars(monkeypatch):
    pytest.importorskip("teachonce_ai")
    from teachonce_ai import drafting

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("TEACHONCE_PLAN_MODEL", raising=False)
    monkeypatch.setattr(settings, "model_provider", "codex_cli")
    monkeypatch.setattr(settings, "codex_model", "gpt-6.2-sol")
    monkeypatch.setattr(settings, "codex_executable", "codex")
    monkeypatch.setattr(settings, "codex_timeout_seconds", 60)
    monkeypatch.setattr(ai_provider, "_cached_deps", {})
    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")

    deps = ai_provider._get_dependencies(drafting, "gmail-to-excel")
    assert isinstance(deps.model, ai_provider._CodexAiModelAdapter)
    assert isinstance(deps.model._model, CodexCliStructuredModel)
    assert deps.model._model._secret_checker is not None
    assert deps.model.model_id == "gpt-6.2-sol"

    # Changing relevant model settings uses a separate cache entry.
    monkeypatch.setattr(settings, "codex_model", "gpt-6.2-alt")
    deps_alt = ai_provider._get_dependencies(drafting, "gmail-to-excel")
    assert deps_alt is not deps
    assert deps_alt.model.model_id == "gpt-6.2-alt"


def test_secret_request_rejected_before_subprocess(monkeypatch):
    reject_secret_payload = pytest.importorskip("teachonce_ai.contracts.common").reject_secret_payload
    runner = Mock()
    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=runner, secret_checker=reject_secret_payload)
    secret_value = "sk-1234567890abcdefghijklmnop"

    with pytest.raises(CodexModelError) as exc_info:
        model.generate({"note": secret_value}, max_output_tokens=100)

    assert exc_info.value.code == "codex_secret_rejected"
    assert secret_value not in str(exc_info.value)
    assert "note" not in str(exc_info.value)
    runner.assert_not_called()

    # Also verify rejection with a secret-shaped key name before subprocess.
    with pytest.raises(CodexModelError) as exc_key:
        model.generate({"apiKey": "fake-key-value-999"}, max_output_tokens=100)

    assert exc_key.value.code == "codex_secret_rejected"
    assert "apiKey" not in str(exc_key.value)
    assert "fake-key-value-999" not in str(exc_key.value)
    runner.assert_not_called()


def test_malformed_output_triggers_intent_correction_retry(monkeypatch):
    pytest.importorskip("teachonce_ai")
    from pydantic import BaseModel
    from teachonce_ai.adapters.openrouter import OpenRouterAdapterError, OpenRouterMalformedOutput
    from teachonce_ai.contracts.common import reject_secret_payload
    from teachonce_ai.intent import call_structured_model

    class SampleOutput(BaseModel):
        ok: bool

    calls: list[dict] = []

    def fake_runner(argv, **kwargs):
        calls.append({"stdin": kwargs["input"].decode("utf-8")})
        output_path = Path(_flag_value(argv, "--output-last-message"))
        if len(calls) == 1:
            output_path.write_text("not valid json SECRET_LEAK", encoding="utf-8")
        else:
            output_path.write_text(json.dumps({"ok": True}), encoding="utf-8")
        return subprocess.CompletedProcess(argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    raw_model = CodexCliStructuredModel(runner=fake_runner, secret_checker=reject_secret_payload)
    wrapped = ai_provider._CodexAiModelAdapter(
        raw_model,
        error_cls=CodexModelError,
        adapter_error_cls=OpenRouterAdapterError,
        malformed_error_cls=OpenRouterMalformedOutput,
    )

    result = call_structured_model(wrapped, {"task": "check"}, SampleOutput)
    assert result.ok is True
    assert len(calls) == 2
    assert "malformed_json" in calls[1]["stdin"]


@pytest.mark.parametrize(
    ("returncode", "stderr", "expected_message"),
    [
        (1, b"usage limit reached SECRET_TOKEN_123", "Local Codex CLI usage limit was reached."),
        (1, b"please log in SECRET_TOKEN_123", "Local Codex CLI sign-in is required."),
        (2, b"boom SECRET_TOKEN_123", "Local Codex CLI request failed."),
    ],
)
def test_wrapped_runtime_errors_are_openrouter_adapter_errors_and_sanitized(
    monkeypatch, returncode, stderr, expected_message
):
    pytest.importorskip("teachonce_ai")
    from teachonce_ai.adapters.openrouter import OpenRouterAdapterError, OpenRouterMalformedOutput
    from teachonce_ai.contracts.common import reject_secret_payload

    def fake_runner(argv, **kwargs):
        return subprocess.CompletedProcess(argv, returncode=returncode, stdout=b"RAW_OUT", stderr=stderr)

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    raw_model = CodexCliStructuredModel(runner=fake_runner, secret_checker=reject_secret_payload)
    wrapped = ai_provider._CodexAiModelAdapter(
        raw_model,
        error_cls=CodexModelError,
        adapter_error_cls=OpenRouterAdapterError,
        malformed_error_cls=OpenRouterMalformedOutput,
    )

    with pytest.raises(OpenRouterAdapterError) as exc_info:
        wrapped.generate({"taskDescription": "SECRET_PACKET"}, max_output_tokens=100)

    assert not isinstance(exc_info.value, OpenRouterMalformedOutput)
    assert str(exc_info.value) == expected_message
    assert "SECRET_TOKEN_123" not in str(exc_info.value)
    assert "SECRET_PACKET" not in str(exc_info.value)
    assert "RAW_OUT" not in str(exc_info.value)


def test_ai_provider_missing_codex_cli_maps_to_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "codex_cli")
    monkeypatch.setattr(settings, "codex_executable", "missing-codex-binary")
    monkeypatch.setattr(ai_provider, "_cached_deps", {})
    monkeypatch.setattr(codex_model.shutil, "which", lambda _name: None)

    drafting = Mock()
    with pytest.raises(ProviderNotConfiguredError) as exc_info:
        ai_provider._get_dependencies(drafting, "gmail-to-excel")

    assert "missing-codex-binary" not in str(exc_info.value)
    drafting.load_drafting_dependencies.assert_not_called()


def test_ai_provider_default_openrouter_keeps_existing_call_shape(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(settings, "model_provider", "openrouter")
    monkeypatch.setattr(ai_provider, "_cached_deps", {})
    fake_drafting = SimpleNamespace(
        DraftingError=ValueError,
        load_drafting_dependencies=Mock(return_value=sentinel),
    )

    deps = ai_provider._get_dependencies(fake_drafting, "gmail-to-excel")

    assert deps is sentinel
    fake_drafting.load_drafting_dependencies.assert_called_once_with(task="gmail-to-excel")


def test_subprocess_env_allowlist_strips_secrets_and_preserves_required_vars(monkeypatch):
    fake_env = {
        # Required runtime/login/temp/locale/proxy/cert vars (mixed Windows casing)
        "Path": r"C:\Windows\System32",
        "SystemRoot": r"C:\Windows",
        "UserProfile": r"C:\Users\example",
        "LocalAppData": r"C:\Users\example\AppData\Local",
        "Temp": r"C:\Temp",
        "TMP": r"C:\Temp",
        "LANG": "en_US.UTF-8",
        "https_proxy": "http://proxy.local:8080",
        "SSL_CERT_FILE": r"C:\certs\ca.pem",
        "CODEX_HOME": r"C:\Users\example\.codex",
        # Synthetic backend secrets that must NEVER be forwarded
        "OPENROUTER_API_KEY": "SENTINEL_OPENROUTER_SECRET",
        "OPENAI_API_KEY": "SENTINEL_OPENAI_SECRET",
        "GOOGLE_CLIENT_SECRET": "SENTINEL_GOOGLE_SECRET",
        "MONGO_URI": "mongodb://user:SENTINEL_MONGO@localhost/db",
        "MINIO_SECRET_KEY": "SENTINEL_MINIO_SECRET",
        "TEACHONCE_CUSTOM_SECRET": "SENTINEL_CUSTOM_SECRET",
    }

    win_env = build_codex_subprocess_env(fake_env, is_windows=True)
    # Windows matching is case-insensitive and preserves original key casing.
    assert win_env["Path"] == r"C:\Windows\System32"
    assert win_env["SystemRoot"] == r"C:\Windows"
    assert win_env["UserProfile"] == r"C:\Users\example"
    assert win_env["LocalAppData"] == r"C:\Users\example\AppData\Local"
    assert win_env["Temp"] == r"C:\Temp"
    assert win_env["TMP"] == r"C:\Temp"
    assert win_env["LANG"] == "en_US.UTF-8"
    assert win_env["https_proxy"] == "http://proxy.local:8080"
    assert win_env["SSL_CERT_FILE"] == r"C:\certs\ca.pem"
    assert win_env["CODEX_HOME"] == r"C:\Users\example\.codex"
    for secret_key in (
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "GOOGLE_CLIENT_SECRET",
        "MONGO_URI",
        "MINIO_SECRET_KEY",
        "TEACHONCE_CUSTOM_SECRET",
    ):
        assert secret_key not in win_env

    posix_env = build_codex_subprocess_env(fake_env, is_windows=False)
    assert posix_env["CODEX_HOME"] == r"C:\Users\example\.codex"
    assert posix_env["https_proxy"] == "http://proxy.local:8080"
    assert posix_env["SSL_CERT_FILE"] == r"C:\certs\ca.pem"
    assert "OPENROUTER_API_KEY" not in posix_env
    assert "GOOGLE_CLIENT_SECRET" not in posix_env
    assert "MONGO_URI" not in posix_env

    # Verify generate() passes the filtered env dict to runner.
    monkeypatch.setenv("OPENROUTER_API_KEY", "SENTINEL_OPENROUTER_SECRET")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "SENTINEL_GOOGLE_SECRET")
    monkeypatch.setenv("MONGO_URI", "mongodb://SENTINEL_MONGO")
    monkeypatch.setenv("CODEX_HOME", r"C:\fake\codex-home")
    captured_env: dict[str, str] = {}

    def fake_runner(argv, **kwargs):
        captured_env.update(kwargs["env"])
        Path(_flag_value(argv, "--output-last-message")).write_text(
            json.dumps({"ok": True}), encoding="utf-8"
        )
        return subprocess.CompletedProcess(argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=fake_runner)
    model.generate({"ok": True}, max_output_tokens=64)

    assert captured_env["CODEX_HOME"] == r"C:\fake\codex-home"
    assert "OPENROUTER_API_KEY" not in captured_env
    assert "GOOGLE_CLIENT_SECRET" not in captured_env
    assert "MONGO_URI" not in captured_env


def test_resolve_codex_executable_rejects_windows_shims(monkeypatch, tmp_path):
    cmd_shim = tmp_path / "codex.cmd"
    bat_shim = tmp_path / "codex.bat"
    ps1_shim = tmp_path / "codex.ps1"
    native_exe = tmp_path / "codex.exe"
    for p in (cmd_shim, bat_shim, ps1_shim, native_exe):
        p.write_text("", encoding="utf-8")

    # Explicit non-.exe paths are rejected on Windows.
    for shim in (cmd_shim, bat_shim, ps1_shim):
        with pytest.raises(CodexModelError) as exc_info:
            resolve_codex_executable(str(shim), is_windows=True)
        assert exc_info.value.code == "codex_missing"

    # Explicit .exe path is accepted on Windows.
    assert resolve_codex_executable(str(native_exe), is_windows=True) == str(native_exe.resolve())

    # Bare shim name or shim resolved from PATH is rejected on Windows.
    monkeypatch.setattr(codex_model.shutil, "which", lambda _name: str(cmd_shim))
    with pytest.raises(CodexModelError) as exc_info:
        resolve_codex_executable("codex", is_windows=True)
    assert exc_info.value.code == "codex_missing"

    with pytest.raises(CodexModelError) as exc_info:
        resolve_codex_executable("codex.cmd", is_windows=True)
    assert exc_info.value.code == "codex_missing"

    # Native .exe resolved from PATH is accepted on Windows.
    monkeypatch.setattr(codex_model.shutil, "which", lambda _name: str(native_exe))
    assert resolve_codex_executable("codex", is_windows=True) == str(native_exe.resolve())

    # Non-Windows (Linux) allows extensionless executables resolved by path or PATH.
    linux_bin = tmp_path / "codex"
    linux_bin.write_text("", encoding="utf-8")
    assert resolve_codex_executable(str(linux_bin), is_windows=False) == str(linux_bin.resolve())
    monkeypatch.setattr(codex_model.shutil, "which", lambda _name: str(linux_bin))
    assert resolve_codex_executable("codex", is_windows=False) == str(linux_bin.resolve())


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected_code"),
    [
        # Echoed user JSON containing quota/401/429 in stdout or stderr -> generic codex_failed
        (
            b'{"taskDescription": "Review quota 401 and 429 invoice"}',
            b"",
            "codex_failed",
        ),
        (
            b"",
            b'{"error": "usage limit reached", "code": 429, "status": 401}',
            "codex_failed",
        ),
        (
            b"",
            b'  "note": "please log in, quota exceeded 401 429",',
            "codex_failed",
        ),
        (
            b"",
            b'Error: {"message": "quota exceeded 401 429"}',
            "codex_failed",
        ),
        (
            b"",
            b"Error: failed processing invoice 401 from batch 429",
            "codex_failed",
        ),
        # Recognizable CLI error lines still classify properly without leaking raw text
        (b"", b"Error: HTTP 429 Too Many Requests SECRET_RAW", "codex_quota_exceeded"),
        (b"", b"Error: HTTP 401 Unauthorized SECRET_RAW", "codex_auth_required"),
    ],
)
def test_error_classification_ignores_echoed_json_and_ambiguous_numbers(
    monkeypatch, stdout, stderr, expected_code
):
    def fake_runner(argv, **kwargs):
        return subprocess.CompletedProcess(argv, returncode=1, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(codex_model, "resolve_codex_executable", lambda _exe: "C:/fake/codex.exe")
    model = CodexCliStructuredModel(runner=fake_runner)

    with pytest.raises(CodexModelError) as exc_info:
        model.generate({"taskDescription": "quota 401 429"}, max_output_tokens=100)

    assert exc_info.value.code == expected_code
    assert "SECRET_RAW" not in str(exc_info.value)
    assert "invoice" not in str(exc_info.value)
