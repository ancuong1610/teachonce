"""Which emails a real run has already written, one entry per Gmail message.

The key is destination + Google account + message id, never the draft, so a new
version of a workflow does not write the same email again. No email content is
stored here.

States: reserved (a job may be appending right now, or died while doing so),
written (append confirmed), handled (also labelled), unknown (the append could
not be confirmed). reserved and unknown entries are held: nothing retries them.
"""

import hashlib
import json
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from pymongo import WriteConcern
from pymongo.errors import DuplicateKeyError

from app.drafts import drafts_collection

Claim = Literal["new", "written", "held"]


@lru_cache
def ledger_collection():
    return drafts_collection().database.live_ledger.with_options(
        write_concern=WriteConcern(w="majority"),
    )


class LiveLedger:
    """The entries of one destination sheet and Google account."""

    def __init__(self, collection, *, spreadsheet_id: str, sheet_name: str, account_subject: str):
        if not all((spreadsheet_id, sheet_name, account_subject)):
            raise ValueError("the ledger needs a sheet, a tab and a verified account")
        self._collection = collection
        self._scope = (spreadsheet_id, sheet_name, account_subject)

    def _key(self, message_id: str) -> str:
        return hashlib.sha256(json.dumps([*self._scope, message_id]).encode()).hexdigest()

    def claim(self, message_id: str, run_id: str) -> Claim:
        """Reserve a new email, or say why this run must not append it."""
        try:
            self._collection.insert_one({
                "_id": self._key(message_id), "messageId": message_id, "runId": run_id,
                "state": "reserved", "updatedAt": datetime.now(UTC),
            })
            return "new"
        except DuplicateKeyError:
            row = self._collection.find_one({"_id": self._key(message_id)})
        return "written" if row and row["state"] in ("written", "handled") else "held"

    def release(self, message_id: str, run_id: str) -> None:
        """Forget a reservation. Only for an append that is proven not to have run."""
        self._collection.delete_one(
            {"_id": self._key(message_id), "runId": run_id, "state": "reserved"},
        )

    def mark(self, message_id: str, state: Literal["written", "handled", "unknown"]) -> None:
        self._collection.update_one(
            {"_id": self._key(message_id)},
            {"$set": {"state": state, "updatedAt": datetime.now(UTC)}},
        )
