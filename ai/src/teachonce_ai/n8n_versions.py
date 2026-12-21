"""The one place that defines which n8n versions TeachOnce supports."""

SUPPORTED_N8N_VERSIONS: tuple[str, ...] = ("2.36.7", "2.38.7")
# Used only for fixture profiles that need a version before a container is read.
DEFAULT_N8N_VERSION = SUPPORTED_N8N_VERSIONS[-1]


def is_supported_n8n_version(version: object) -> bool:
    return isinstance(version, str) and version in SUPPORTED_N8N_VERSIONS


def mcp_metadata_version(version: str, server_version: str) -> str:
    return f"n8n-{version}-mcp-server-{server_version}"


def profile_id_prefix(version: str) -> str:
    return f"n8n-{version.replace('.', '-')}"
