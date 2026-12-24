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
    ("Item\t20,00 €\r\nTotal\r\n119,00 €\r\n", "119,00 €"),
    ("Amount due: $42\nTotal 42 USD", "$42"),
    ("Tổng cộng: 1.200.000 VND", "1.200.000 VND"),
    ("  Total  £9.99 (incl. VAT)", "£9.99"),
    ("Subtotal: €100.00\nTotal€119.00", "€119.00"),
    ("Item 1.000,00 €\nGesamt: 1.190,00 €", "1.190,00 €"),
    ("Total: €100.00\nTotal incl. VAT: €119.00", ""),
    ("Gesamt 100,00 €\nGesamt inkl. MwSt. 119,00 €", ""),
    ("Total: $100.00\nTax: $9.00\nOrder total: $109.00", ""),
    ("Tổng cộng: 100.000 VND\nVAT 10%: 10.000 VND\nSố tiền thanh toán: 110.000 VND", ""),
    ("Total: €100.00\nplus VAT 19%", ""),
    ("Unit price\nTotal\n€50.00\n€100.00", ""),
    ("Total: €10.00\nBalance: €1 234,56", ""),
    # Nothing clear to read: the cell stays empty.
    ("Total: €119.00\nAmount due: €19.00", ""),
    ("You get a €5 voucher next time.", ""),
    ("Total: 119.00", ""),
    ("Total: -€5.00", ""),
    ("Total VAT: €19.00", ""),
    ("See the attached PDF.", ""),
    ("Gesamt 100,00 € netto\nzzgl. MwSt 19,00 €\nBruttobetrag 119,00 €", ""),
    ("Betrag: 100,00 €\nRechnungssumme: 119,00 €", "119,00 €"),
    ("Total €100.00 excl. VAT\nTotal incl. VAT €119.00", ""),
    ("MwSt.-Betrag: 19,00 €", ""),
    ("Tổng tiền: 100.000 VND\nThuế 10.000 VND\nTổng thanh toán: 110.000 VND", ""),
    ("Rabatt gesamt: 10,00 €", ""),
    ("Shipping total: $5.00", ""),
    ("Previous amount due: €50.00", ""),
    ("Netto-Gesamt: 100,00 €", ""),
    ("Sub  total: $100", ""),
    ("Total: €1 234,56", ""),
    ("Total: €1’234.50", ""),
    ("Total: $1.5M", ""),
    ("Total: $50 AUD", ""),
    ("Qty Price Total\n€50.00 €50.00 €100.00", ""),
    ("Total\n€50.00 €50.00 €100.00", ""),
    ("Total2€50.00", ""),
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
