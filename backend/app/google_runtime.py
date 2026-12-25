"""Provision isolated Google credential references in the supported n8n runtime."""

import json
import subprocess
from uuid import uuid4

from app.trial_runner import _acquire_container_lock, validate_container_name


class GoogleCredentialProvisionError(RuntimeError):
    """The managed n8n credential could not be provisioned or verified."""


_CREDENTIAL_TYPES = {"gmail": "gmailOAuth2", "sheets": "googleSheetsOAuth2Api"}
_ERROR = "Google credential provisioning unavailable"

# Only encrypted export is allowed. Keep even the ciphertext inside a private
# temporary directory until the CLI is finished, then let Python verify it.
_EXPORT_SCRIPT = """
set -eu
umask 077
directory=$(mktemp -d)
trap 'rm -rf "$directory"' EXIT
timeout -k 5 60 n8n export:credentials --id="$1" --output="$directory/credential.json" >/dev/null
cat "$directory/credential.json"
"""


def _docker(container: str, *args: str, stdin: str | None = None) -> str:
    options = ["-i"] if stdin is not None else []
    result = subprocess.run(
        ["docker", "exec", *options, container, *args],
        input=stdin, capture_output=True, encoding="utf-8", timeout=70, check=False,
    )
    if result.returncode != 0:
        raise GoogleCredentialProvisionError(_ERROR)
    return result.stdout


def provision_google_credential(
    app: str, token: dict, *, container: str, client_id: str, client_secret: str,
) -> str:
    """Import plaintext over stdin and publish an ID only after encrypted export verification."""
    try:
        validate_container_name(container)
        credential_type = _CREDENTIAL_TYPES[app]
        identifier = "teachonce_google_" + uuid4().hex
        payload = [{
            "id": identifier,
            "name": f"TeachOnce Google {app} {identifier}",
            "type": credential_type,
            "data": {
                "clientId": client_id,
                "clientSecret": client_secret,
                "customScopes": True,
                "enabledScopes": token["scope"],
                "oauthTokenData": token,
            },
        }]
        with _acquire_container_lock(container, 5) as acquired:
            if not acquired or _docker(container, "timeout", "-k", "5", "60", "n8n", "--version").strip() != "2.38.7":
                raise GoogleCredentialProvisionError(_ERROR)
            _docker(
                container, "timeout", "-k", "5", "60", "n8n", "import:credentials", "--input=/dev/stdin",
                stdin=json.dumps(payload),
            )
            exported = json.loads(_docker(container, "sh", "-c", _EXPORT_SCRIPT, "sh", identifier))
            if not isinstance(exported, list) or len(exported) != 1:
                raise GoogleCredentialProvisionError(_ERROR)
            entry = exported[0]
            data = entry.get("data")
            plaintext = ("access_token", "refresh_token", "clientSecret", "oauthTokenData",
                         token.get("access_token"), token.get("refresh_token"), client_secret)
            if (entry.get("id") != identifier or entry.get("type") != credential_type
                    or not isinstance(data, str) or not data.strip()
                    or any(value in data for value in plaintext if isinstance(value, str) and len(value) >= 8)):
                raise GoogleCredentialProvisionError(_ERROR)
        return identifier
    except Exception:
        # Docker/CLI and serialization errors can echo the original input.
        raise GoogleCredentialProvisionError(_ERROR) from None
