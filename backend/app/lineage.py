"""Shared draft-replacement lineage resolution."""

from fastapi import HTTPException

from app.drafts import _get_draft_or_404


def lineage_id(drafts, draft: dict) -> str:
    """Walk replacesDraftId links back to the root draftId of the lineage."""
    seen = {draft["draftId"]}
    while parent := draft.get("replacesDraftId"):
        if not isinstance(parent, str) or parent in seen:
            raise HTTPException(409, "Invalid draft replacement history")
        seen.add(parent)
        draft = _get_draft_or_404(drafts, parent)
    return draft["draftId"]
