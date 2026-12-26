import logging
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from gridfs.errors import NoFile
from pymongo.errors import PyMongoError
from python_multipart.exceptions import MultipartParseError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.activation import router as activation_router
from app.drafts import router as drafts_router
from app.packet import build_packet
from app.recordings import RecordedSession, recordings, save_recording
from app.runs import router as runs_router
from app.schedules import router as schedules_router, scheduler_lifespan
from app.google_connections import router as google_router, OAuthAccessFilter, require_local_connection_access
from app.core.config import settings

# Parser warnings can include bytes from a malformed upload.
logging.getLogger("python_multipart.multipart").setLevel(logging.ERROR)

MAX_BYTES = 32 * 1024 * 1024
app = FastAPI(lifespan=scheduler_lifespan)


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    detail = [
        {"loc": err.get("loc"), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


app.include_router(activation_router)
app.include_router(drafts_router)
app.include_router(runs_router)
app.include_router(schedules_router)
app.include_router(google_router)
logging.getLogger("uvicorn.access").addFilter(OAuthAccessFilter())
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.google_dashboard_origin],
    allow_origin_regex=r"chrome-extension://[a-p]{32}",
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_credentials=True,
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def connection_privacy_headers(request: Request, call_next):
    path = request.scope.get("path", "")
    is_connection = path == "/api/v1/connections" or path.startswith("/api/v1/connections/")
    if is_connection:
        try:
            require_local_connection_access(request)
        except HTTPException as error:
            response = JSONResponse(status_code=error.status_code, content={"detail": error.detail})
            if request.headers.get("origin") == settings.google_dashboard_origin:
                response.headers["access-control-allow-origin"] = settings.google_dashboard_origin
                response.headers["access-control-allow-credentials"] = "true"
                response.headers["vary"] = "Origin"
        else:
            response = await call_next(request)
        response.headers["cache-control"] = "no-store"
        response.headers["referrer-policy"] = "no-referrer"
    else:
        response = await call_next(request)
    return response


@app.get("/")
def read_root():
    return {"message": "Hello World"}


async def read_upload(request: Request) -> bytes:
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media == "multipart/form-data":
        length = request.headers.get("content-length", "")
        if not length.isdecimal():
            raise HTTPException(411, "File upload requires Content-Length")
        if int(length) > MAX_BYTES + 65536:
            raise HTTPException(413, "Recording too large")
        async with request.form(max_files=1, max_fields=0) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise HTTPException(422, "Missing recording file")
            raw = await file.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise HTTPException(413, "Recording too large")
            return raw
    if media != "application/json":
        raise HTTPException(415, "Expected JSON or multipart file")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Recording too large")
        body.extend(chunk)
    return bytes(body)


def ingest(raw: bytes):
    try:
        RecordedSession.model_validate_json(raw)
    except ValueError:
        # Never include validation details containing recording data.
        raise HTTPException(422, "Invalid RecordedSession") from None
    recording_id = uuid4().hex
    try:
        save_recording(recording_id, raw)
    except PyMongoError:
        raise HTTPException(503, "Recording storage unavailable") from None
    return {"recordingId": recording_id}


@app.post("/api/v1/recordings", status_code=201)
async def upload_recording(request: Request):
    try:
        raw = await read_upload(request)
    except MultipartParseError:
        raise HTTPException(400, "Invalid multipart upload") from None
    return await run_in_threadpool(ingest, raw)


@app.get("/api/v1/recordings/{recording_id}/packet")
def recording_packet(recording_id: UUID):
    try:
        raw = recordings().get(recording_id.hex).read()
    except NoFile:
        raise HTTPException(404, "Recording not found") from None
    except PyMongoError:
        raise HTTPException(503, "Recording storage unavailable") from None
    try:
        session = RecordedSession.model_validate_json(raw)
        return build_packet(session, recording_id.hex)
    except ValueError:
        raise HTTPException(500, "Stored recording is invalid") from None
