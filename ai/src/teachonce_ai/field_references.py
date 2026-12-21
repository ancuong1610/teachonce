"""Strict compiler-only field reference syntax for n8n parameters."""

import re
from collections.abc import Mapping
from typing import Any

_FIELD_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_FIELD_REFERENCE_PATTERN = re.compile(r"^=\{\{ \$json\.([A-Za-z_][A-Za-z0-9_]{0,63}) \}\}$")

_INTERNAL_DATE_EXPRESSION = (
    "={{ $json.internalDate != null && $json.internalDate !== '' "
    "&& Number.isFinite(Number($json.internalDate)) "
    "? DateTime.fromMillis(Number($json.internalDate)).toFormat('yyyy-MM-dd HH:mm') "
    ": '' }}"
)
_FORMULA_SAFE_TEXT_FIELDS = ("From", "To", "Cc", "Bcc", "Subject", "snippet")
_COMPILER_FIELD_EXPRESSIONS: dict[str, str] = {
    "internalDate": _INTERNAL_DATE_EXPRESSION,
    **{
        field: (
            f'={{{{ String($json.{field} ?? \'\').replace(/^[=+\\-@\\t\\r]/, "\'$&") }}}}'
        )
        for field in _FORMULA_SAFE_TEXT_FIELDS
    },
}
_COMPILER_EXPRESSION_VALUES = frozenset(_COMPILER_FIELD_EXPRESSIONS.values())


def is_field_name(value: Any) -> bool:
    return isinstance(value, str) and bool(_FIELD_NAME_PATTERN.fullmatch(value))


def is_field_reference(value: Any) -> bool:
    return isinstance(value, str) and bool(_FIELD_REFERENCE_PATTERN.fullmatch(value))


def is_compiler_field_expression(value: Any) -> bool:
    return isinstance(value, str) and value in _COMPILER_EXPRESSION_VALUES


def is_expression_string(value: Any) -> bool:
    return isinstance(value, str) and value.lstrip().startswith("=")


def find_expressions(
    value: Any,
    *,
    allow_field_references: bool = False,
    allow_compiler_expressions: bool = False,
) -> list[str]:
    found: list[str] = []
    _collect_expressions(
        value,
        found,
        allow_field_references=allow_field_references,
        allow_compiler_expressions=allow_compiler_expressions,
    )
    return found


def _collect_expressions(
    value: Any,
    found: list[str],
    *,
    allow_field_references: bool,
    allow_compiler_expressions: bool,
) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if is_expression_string(key):
                found.append(key)
            _collect_expressions(
                nested,
                found,
                allow_field_references=allow_field_references,
                allow_compiler_expressions=allow_compiler_expressions,
            )
    elif isinstance(value, (list, tuple)):
        for nested in value:
            _collect_expressions(
                nested,
                found,
                allow_field_references=allow_field_references,
                allow_compiler_expressions=allow_compiler_expressions,
            )
    elif is_expression_string(value) and not (
        (allow_field_references and is_field_reference(value))
        or (allow_compiler_expressions and is_compiler_field_expression(value))
    ):
        found.append(value)


def render_field_reference(field_name: str) -> str:
    if not is_field_name(field_name):
        raise ValueError(f"Invalid field reference name: {field_name!r}")
    return f"={{{{ $json.{field_name} }}}}"


def render_compiler_field_expression(field_name: str) -> str:
    if not is_field_name(field_name):
        raise ValueError(f"Invalid field reference name: {field_name!r}")
    return _COMPILER_FIELD_EXPRESSIONS.get(field_name, render_field_reference(field_name))
