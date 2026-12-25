import json
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from app import google_runtime


TOKEN = {"access_token": "invented-access", "refresh_token": "invented-refresh", "scope": "invented-scope"}


def _provision(app="gmail"):
    return google_runtime.provision_google_credential(
        app, TOKEN, container="n8n-test", client_id="invented-client", client_secret="invented-secret",
    )


@pytest.mark.parametrize("app,kind", [("gmail", "gmailOAuth2"), ("sheets", "googleSheetsOAuth2Api")])
def test_import_tokens_only_stdin_and_verify_encrypted_export(monkeypatch, app, kind):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if "--version" in command:
            return CompletedProcess(command, 0, "2.38.7\n", "")
        if "import:credentials" in command:
            return CompletedProcess(command, 0, "", "")
        return CompletedProcess(command, 0, json.dumps([{
            "id": command[-1], "type": kind, "data": "encrypted-ciphertext",
        }]), "")

    monkeypatch.setattr(google_runtime.subprocess, "run", run)
    identifier = _provision(app)
    assert identifier.startswith("teachonce_google_")
    assert len(calls) == 3
    command, options = calls[1]
    assert command == ["docker", "exec", "-i", "n8n-test", "timeout", "-k", "5", "60", "n8n", "import:credentials", "--input=/dev/stdin"]
    payload = json.loads(options["input"])
    assert payload == [{"id": identifier, "type": kind, "name": f"TeachOnce Google {app} {identifier}", "data": {
        "clientId": "invented-client", "clientSecret": "invented-secret", "customScopes": True,
        "enabledScopes": TOKEN["scope"], "oauthTokenData": TOKEN,
    }}]
    version_command, _ = calls[0]
    export_command, export_options = calls[2]
    assert "export:credentials" in " ".join(export_command)
    assert "--decrypted" not in " ".join(export_command)
    assert export_options["input"] is None
    for command in (version_command, calls[1][0], export_command):
        assert "invented-" not in " ".join(command)


@pytest.mark.parametrize("failure", ["version", "import", "timeout", "wrong_id", "wrong_type", "plaintext", "marker", "token_value"])
def test_failure_never_publishes_credential_or_echoes_token(monkeypatch, failure):
    def run(command, **kwargs):
        if "--version" in command:
            return CompletedProcess(command, 0, "2.36.7\n" if failure == "version" else "2.38.7\n", "")
        if "import:credentials" in command:
            if failure == "timeout":
                raise TimeoutExpired(command, 60, output=TOKEN["access_token"])
            return CompletedProcess(command, int(failure == "import"), "", TOKEN["access_token"])
        entry = {"id": command[-1], "type": "gmailOAuth2", "data": "encrypted-ciphertext"}
        if failure == "wrong_id":
            entry["id"] = "some-other-id"
        elif failure == "wrong_type":
            entry["type"] = "some-other-type"
        elif failure == "plaintext":
            entry["data"] = TOKEN
        elif failure == "marker":
            entry["data"] = json.dumps(TOKEN)
        elif failure == "token_value":
            entry["data"] = TOKEN["access_token"]
        return CompletedProcess(command, 0, json.dumps([entry]), "")

    monkeypatch.setattr(google_runtime.subprocess, "run", run)
    with pytest.raises(google_runtime.GoogleCredentialProvisionError) as error:
        _provision()
    assert str(error.value) == "Google credential provisioning unavailable"
