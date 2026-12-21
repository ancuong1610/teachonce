import json
from copy import deepcopy
from pathlib import Path

FIXTURES = Path(__file__).parents[1] / "fixtures" / "intent"

DESCRIPTION_WITH_ADDRESS = (
    "Copy invoice emails from Acme into Excel with sender, subject and date. "
    "Send the summary to anna.meyer@example.com"
)

# What a good model answers for DESCRIPTION_WITH_ADDRESS.
DESCRIBED = {
    "match": "gmail_invoices_to_excel",
    "emailSearch": "from:acme subject:invoice",
    "emailSearchSource": "described",
    "columns": ["From", "Subject", "Received date"],
    "columnsSource": "described",
    "summaryEmailTo": "anna.meyer@example.com",
}
EMPTY = {
    "match": "gmail_invoices_to_excel",
    "emailSearch": None,
    "emailSearchSource": "guessed",
    "columns": [],
    "columnsSource": "guessed",
    "summaryEmailTo": None,
}


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def packet(description=None):
    """A packet made by the real converter; the description is injected as the
    converter would store it (the real one refuses addresses and colons)."""
    result = deepcopy(fixture("no_description")["packet"])
    if description:
        annotations = [{"kind": "task_description", "text": description}]
        result["goalHint"]["userAnnotations"] = annotations
        result["goalHint"]["summary"] = description
    return result


class FakeIntentModel:
    model_id = "fake-intent-model"

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def generate(self, request, *, max_output_tokens):
        self.calls.append((request, max_output_tokens))
        output = self.outputs[min(len(self.calls), len(self.outputs)) - 1]
        if isinstance(output, Exception):
            raise output
        return deepcopy(output)
