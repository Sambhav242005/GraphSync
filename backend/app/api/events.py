"""Authenticated server-sent snapshot and event delivery."""

from collections.abc import AsyncIterator
import sqlite3
from time import monotonic
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from app.api.projects import authenticate
from app.contracts.domain import ApiError, BranchRef, CommitSha
from app.telemetry.replay import ReplayBatch, ReplayService, StreamScope

POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0

router = APIRouter(
    prefix="/api/v1/projects", tags=["events"], dependencies=[Depends(authenticate)],
    responses={status: {"model": ApiError} for status in (401, 403, 404, 422, 503)},
)


async def _stream(service: ReplayService, scope: StreamScope, batch: ReplayBatch) -> AsyncIterator[bytes]:
    last_delivery = monotonic()
    while True:
        for frame in batch.frames:
            yield frame.encode()
            last_delivery = monotonic()
        if batch.cursor is None:
            return
        if batch.caught_up:
            await anyio.sleep(POLL_SECONDS)
        if monotonic() - last_delivery >= HEARTBEAT_SECONDS:
            yield b": keep-alive\n\n"
            last_delivery = monotonic()
        try:
            batch = await anyio.to_thread.run_sync(service.poll, scope, batch.cursor, abandon_on_cancel=True)
        except sqlite3.Error:
            # Headers are already sent. Close so the client can reconnect with its last cursor.
            return


@router.get(
    "/{project_id}/events", response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def project_events(
    project_id: UUID, request: Request, snapshot: Annotated[UUID, Query()],
    ref: Annotated[BranchRef, Query()], commit: Annotated[CommitSha, Query()],
    last_event_id: Annotated[str | None, Header(max_length=128)] = None,
) -> StreamingResponse:
    replay: ReplayService = request.app.state.event_replay
    scope = StreamScope(project_id=project_id, snapshot_id=snapshot, ref=ref, commit_sha=commit)
    return StreamingResponse(
        _stream(replay, scope, replay.open(scope, last_event_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
    )
