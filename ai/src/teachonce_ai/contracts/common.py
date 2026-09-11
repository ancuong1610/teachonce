import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

SchemaVersion = Annotated[str, StringConstraints(pattern=r"^1\.[0-9]+\.[0-9]+$")]
SchemaVersionV2 = Annotated[str, StringConstraints(pattern=r"^2\.[0-9]+\.[0-9]+$")]
ConnectionRef = Annotated[str, StringConstraints(pattern=r"^conn_[A-Za-z0-9_-]+$")]

_SECRET_NAMES = {
    "secret",
    "credential",
    "credentials",
    "credentialid",
    "n8ncredentialid",
    "password",
    "token",
    "apikey",
    "privatekey",
    "authorization",
}
_CONNECTION_REF_PATTERN = re.compile(r"^conn_[A-Za-z0-9_-]+$")
_CREDENTIAL_VALUE_PATTERNS = (
    re.compile(r"^bearer\s+\S{8,}$", re.IGNORECASE),
    re.compile(r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$"),
    re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"),
    re.compile(r"^(?:gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{8,}$"),
    re.compile(r"^(?:sk-[A-Za-z0-9_-]{20,}|AIza[A-Za-z0-9_-]{20,})$"),
    re.compile(
        r"(?:^|[_-])(?:password|secret|token|api[ _-]?key|private[ _-]?key)"
        r"\s*[:=]\s*\S+.*$",
        re.IGNORECASE,
    ),
)


def reject_secret_payload(value):
    if isinstance(value, BaseModel):
        return reject_secret_payload(
            value.model_dump(mode="python", by_alias=True, exclude_none=False)
        )
    if isinstance(value, dict):
        for key, nested_value in value.items():
            normalized_key = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if any(normalized_key.endswith(name) for name in _SECRET_NAMES) or (
                normalized_key == "classification"
                and isinstance(nested_value, str)
                and re.sub(r"[^a-z0-9]", "", nested_value.lower()) in _SECRET_NAMES
            ):
                raise ValueError("secret-shaped payload content is not allowed")
            reject_secret_payload(nested_value)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            reject_secret_payload(item)
    elif (
        isinstance(value, str)
        and not _CONNECTION_REF_PATTERN.fullmatch(value)
        and any(pattern.search(value) for pattern in _CREDENTIAL_VALUE_PATTERNS)
    ):
        raise ValueError("secret-shaped payload content is not allowed")
    return value


class ContractModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=lambda name: "".join(
            [name.split("_")[0], *[part.title() for part in name.split("_")[1:]]]
        ),
        populate_by_name=True,
        extra="forbid",
    )
