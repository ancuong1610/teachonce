"""The Amount column: read by a fixed rule from made-up emails, never by a model."""

import json
import shutil
import subprocess

import pytest
from teachonce_ai.field_references import render_compiler_field_expression

_RUN = """
const [expression, emails] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const read = new Function('$json', 'return ' + expression.slice(3, -2));
console.log(JSON.stringify(emails.map((e) => read(e))));
"""

CASES = [
    ("Total: €119.00", "€119.00"),
    ("Gesamtbetrag (inkl. MwSt.): 1.234,50 EUR", "1.234,50 EUR"),
    ("Item\t20,00 €\nTotal\n119,00 €", "119,00 €"),
    ("Amount due: $42\nPlease pay. Total 42 USD", "$42"),
    ("Tổng cộng: 1.200.000 VND", "1.200.000 VND"),
    ("Your payment of £9.99 was received.", "£9.99"),
    ("Subtotal: €100.00\nTotal: €119.00", "€119.00"),
    # Nothing clear to read: the cell stays empty.
    ("Total: €119.00\nAmount due: €19.00", ""),
    ("You get a €5 voucher next time.", ""),
    ("Subtotal: €100.00\nNet total: €100.00", ""),
    ("Total: 119.00", ""),
    ("Total: -€5.00", ""),
    ("Total VAT: €19.00", ""),
    ("See the attached PDF.", ""),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_amount_expression_reads_only_a_clear_total():
    expression = render_compiler_field_expression("amount", full_message=True)
    assert "}}" not in expression[3:-2]
    emails = [{"subject": "Invoice", "text": text} for text, _ in CASES]
    out = subprocess.run(
        ["node", "-e", _RUN], input=json.dumps([expression, emails]),
        capture_output=True, text=True, check=True,
    ).stdout
    assert dict(zip([t for t, _ in CASES], json.loads(out), strict=True)) == dict(CASES)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_full_message_sender_matches_the_short_form():
    expression = render_compiler_field_expression("From", full_message=True)
    emails = [
        {"headers": {"from": 'From: "Acme, Inc." <billing@acme.example>'}},
        {"headers": {"from": "From: =?utf-8?q?Ren=C3=A9?= <r@x.example>"},
         "from": {"text": "\"René\" <r@x.example>"}},
    ]
    out = subprocess.run(
        ["node", "-e", _RUN], input=json.dumps([expression, emails]),
        capture_output=True, text=True, check=True,
    ).stdout
    assert json.loads(out) == ['"Acme, Inc." <billing@acme.example>', '"René" <r@x.example>']
