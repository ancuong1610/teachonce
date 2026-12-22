from functools import lru_cache
from typing import Annotated, Literal

from gridfs import GridFS
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo import MongoClient

from app.core.config import settings

Millis = Annotated[int, Field(ge=0, le=253402300799999)]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True)


class Phase(StrictModel):
    id: Identifier
    at: Millis
    title: str


class Capture(StrictModel):
    id: Identifier
    at: Millis
    phaseId: Identifier
    thumb: str
    caption: str = Field(default="", max_length=200)


class Event(StrictModel):
    type: int
    timestamp: Millis
    data: dict


class Privacy(StrictModel):
    maskAllInputs: bool
    maskTextClass: Literal["rr-mask"]
    blockClass: Literal["rr-block"]
    ignoreClass: Literal["rr-ignore"]
    collectFonts: bool

    @model_validator(mode="after")
    def check_defaults(self):
        if not self.maskAllInputs or self.collectFonts:
            raise ValueError("Unsafe privacy settings")
        return self


class Review(StrictModel):
    approved: bool
    allowedForAI: bool
    taskDescription: str = Field(default="", max_length=1000)
    reviewedAt: Millis


class RecordedSession(StrictModel):
    id: Identifier
    version: Literal["1.0"]
    workflowName: str
    href: str
    startedAt: Millis
    endedAt: Millis
    events: list[Event]
    phases: list[Phase] = Field(min_length=1)
    captures: list[Capture]
    privacy: Privacy
    review: Review | None = None

    @model_validator(mode="after")
    def check_markers(self):
        # Legacy exports omit review. An explicit null or denial is not consent.
        if "review" in self.model_fields_set and (self.review is None or not self.review.approved):
            raise ValueError("Recording not approved")
        if self.startedAt > self.endedAt:
            raise ValueError("Invalid recording duration")
        ids = {phase.id for phase in self.phases}
        if len(ids) != len(self.phases) or any(c.phaseId not in ids for c in self.captures):
            raise ValueError("Invalid phase reference")
        # SessionRecorder creates the first marker just before startedAt.
        times = [p.at for p in self.phases]
        if times != sorted(times) or times[-1] > self.endedAt:
            raise ValueError("Invalid phase order")
        return self


@lru_cache
def recordings():
    client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    return GridFS(client.teachonce, collection="recordings")


def save_recording(recording_id: str, raw: bytes):
    recordings().put(raw, _id=recording_id)
