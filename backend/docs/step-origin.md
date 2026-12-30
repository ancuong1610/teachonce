# Step `origin`

Optional field on backend `Step` (`backend/app/draft_provider.py`), strictly validated as:

- `"recorded"`: the step relates to an app observed in the recording (not necessarily the exact action taken).
- `"added"`: the step was added when building the draft rather than observed in the recording.
- `null` (default / omitted): unknown, including legacy AI drafts whose summary steps do not include `origin`.

## Backend handling

- `_to_backend_draft_result` in `backend/app/ai_provider.py` preserves `step.origin` via `getattr(step, "origin", None)`.
- Missing or `null` values stay `None`; the backend does not infer or fabricate `origin`.
- Invalid strings or non-string types are rejected by `ProviderStrictModel` (`strict=True, extra="forbid"`).
- `origin` is persisted and returned in draft detail and list responses as-is. It is informational only and does not change draft state transitions, retry permissions or execution permissions.
