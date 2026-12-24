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
# The amount of an invoice, read from the subject and body by a fixed rule. A line has to
# start with a total label and end with its money. Anything else, two different totals,
# or wording that says a figure is before tax, leaves the cell empty.
_NUMBER = r"\d+(?:[.,']\d{3})*(?:[.,]\d{1,2})?"
_CURRENCY = r"(?:€|\$|£|₫|EUR\b|USD\b|GBP\b|CHF\b|VND\b)"
_MONEY = rf"(?:{_CURRENCY}[ \t\u00a0]?{_NUMBER}|{_NUMBER}[ \t\u00a0]?{_CURRENCY})"
_GAP = r"[ \t\u00a0*|]*"
_TAX_NOTE = r"(?:\((?:incl|inkl)[^()\n]{0,20}\))?"
_TOTAL_LABEL = (
    r"(?:grand total|total amount due|total amount|total due|amount due|amount paid"
    r"|amount charged|balance due|invoice total|invoice amount|total"
    r"|gesamtbetrag|rechnungsbetrag|rechnungssumme|bruttobetrag|gesamtsumme|endbetrag"
    r"|zahlbetrag|zu zahlen|gesamt"
    r"|tổng thanh toán|tổng cộng|tổng tiền)"
)
_BEFORE_TAX = r"zzgl|\bexcl|\bexkl|(?:plus|\+) ?(?:vat|tax|mwst)|chưa (?:bao gồm )?(?:thuế|vat)"
# Every figure with a currency, spaced thousands included. A larger one than the total
# line means that line may be a net or a unit figure, so the cell stays empty.
_FIGURE = r"\d+(?:[.,'’ \u00a0]\d{3})*(?:[.,]\d{1,2})?"
_ANY_MONEY = rf"{_CURRENCY}[ \t\u00a0]?{_FIGURE}|{_FIGURE}[ \t\u00a0]?{_CURRENCY}"
_VALUE = (
    "((s) => Number(s.replace(/[^0-9.,]/g, '').replace(/[.,](?=\\d{3}(?!\\d))/g, '')"
    ".replace(',', '.')))"
)
_AMOUNT_EXPRESSION = (
    "={{ ((text) => ((found) => found.length && found.every((f) => f[0] === found[0][0]) "
    f"&& Array.from(text.matchAll(/{_ANY_MONEY}/gi)).every((m) => {_VALUE}(m[0]) <= {_VALUE}(found[0][1])) "
    "? found[0][1] : '')("
    f"/{_BEFORE_TAX}/i.test(text) ? [] : Array.from(text.matchAll("
    f"/^{_GAP}{_TOTAL_LABEL}{_GAP}{_TAX_NOTE}{_GAP}[:=]?\\s*({_MONEY})"
    f"(?={_GAP}{_TAX_NOTE}[ \\t\\u00a0*|.]*\\r?$)/gim), "
    "(m) => [m[1].replace(/[^0-9.,]/g, '') + m[1].replace(/[0-9.,'\\s]/g, '').toUpperCase()"
    ".replace('EUR', '€').replace('USD', '$').replace('GBP', '£'), m[1]])))"
    "(String($json.subject ?? '') + '\\n' + String($json.text ?? '')) }}"
)


def _text_expression(source: str) -> str:
    return f'={{{{ String({source}).replace(/^[=+\\-@\\t\\r]/, "\'$&") }}}}'


# Only the full message has the body. It names the fields differently, so a mapping
# that asks for the amount reads the other columns from the full message too.
_FULL_MESSAGE_EXPRESSIONS: dict[str, str] = {
    # The raw header line is what the short form returns; use it unless it is encoded.
    "From": _text_expression(
        "/=\\?/.test($json.headers?.from ?? '=?') ? ($json.from?.text ?? '') "
        ": $json.headers.from.replace(/^from:\\s*/i, '').replace(/\\r?\\n\\s+/g, ' ').trim()"
    ),
    "Subject": _text_expression("$json.subject ?? ''"),
    "internalDate": (
        "={{ $json.date ? DateTime.fromJSDate(new Date($json.date))"
        ".toFormat('yyyy-MM-dd HH:mm') : '' }}"
    ),
    "amount": _AMOUNT_EXPRESSION,
}
# Columns worked out here rather than returned by Gmail.
AMOUNT_FIELD = "amount"
_COMPILER_EXPRESSION_VALUES = frozenset(_COMPILER_FIELD_EXPRESSIONS.values()) | frozenset(
    _FULL_MESSAGE_EXPRESSIONS.values()
)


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


def render_compiler_field_expression(field_name: str, *, full_message: bool = False) -> str:
    if not is_field_name(field_name):
        raise ValueError(f"Invalid field reference name: {field_name!r}")
    if full_message and field_name in _FULL_MESSAGE_EXPRESSIONS:
        return _FULL_MESSAGE_EXPRESSIONS[field_name]
    return _COMPILER_FIELD_EXPRESSIONS.get(field_name, render_field_reference(field_name))
