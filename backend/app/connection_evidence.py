"""Internal evidence for n8n credential references verified by execution."""

import json
from hashlib import sha256
from typing import Literal

ConnectionApp = Literal["gmail", "excel", "sheets"]


def connection_evidence(app: ConnectionApp, container: str, credential_id: str) -> str:
    payload = json.dumps([app, container, credential_id]).encode()
    return sha256(payload).hexdigest()
