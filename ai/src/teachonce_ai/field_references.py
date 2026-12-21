"""Strict compiler-only field reference syntax for n8n parameters."""

import re
from collections.abc import Mapping
from typing import Any

_FIELD_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_FIELD_REFERENCE_PATTERN = re.compile(r"^=\{\{ \$json\.([A-Za-z_][A-Za-z0-9_]{0,63}) \}\}$")


def is_field_name(value: Any) -> bool:
    return isinstance(value, str) and bool(_FIELD_NAME_PATTERN.fullmatch(value))


def is_field_reference(value: Any) -> bool:
    return isinstance(value, str) and bool(_FIELD_REFERENCE_PATTERN.fullmatch(value))


def is_expression_string(value: Any) -> bool:
    return isinstance(value, str) and value.lstrip().startswith("=")


def find_expressions(value: Any, *, allow_field_references: bool = False) -> list[str]:
    found: list[str] = []
    _collect_expressions(value, found, allow_field_references=allow_field_references)
    return found


def _collect_expressions(
    value: Any, found: list[str], *, allow_field_references: bool
) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if is_expression_string(key):
                found.append(key)
            _collect_expressions(
                nested, found, allow_field_references=allow_field_references
            )
    elif isinstance(value, (list, tuple)):
        for nested in value:
            _collect_expressions(
                nested, found, allow_field_references=allow_field_references
            )
    elif is_expression_string(value) and not (
        allow_field_references and is_field_reference(value)
    ):
        found.append(value)


def render_field_reference(field_name: str) -> str:
    if not is_field_name(field_name):
        raise ValueError(f"Invalid field reference name: {field_name!r}")
    return f"={{{{ $json.{field_name} }}}}"
