"""A saved query as an API (phase 7.34, T2; plan docs/plans/phase-7.34.md, assumptions 5 to 16). Another system calls
GET /api/market/v1/saved-queries/{id}/data?format=json|csv|txt with the header X-Api-Key; no dev identity is read. The key is
read from the header only and is never logged, stored or echoed: a bad key is one 401 answer, `key_invalid`, whatever the cause.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from apps.api.deps import get_app_settings, get_db_session, get_identity_port
from apps.api.routers.consumer_queries import file_response, refuse
from core.domain.query import NotYourQuery
from core.steps.api_keys import ApiFormat, KeyInvalid, QueryArchived, deliver_saved
from ports.config import Settings
from ports.identity import Identity

router = APIRouter(prefix="/api/market/v1", tags=["market-api"])


def _refuse(result) -> None:
    if isinstance(result, KeyInvalid):
        raise HTTPException(status_code=401, detail={"outcome": "key_invalid"})
    if isinstance(result, NotYourQuery):
        raise HTTPException(status_code=403, detail={"outcome": "not_your_query"})
    if isinstance(result, QueryArchived):
        raise HTTPException(status_code=409, detail={"outcome": "query_archived"})
    refuse(result)


@router.get("/saved-queries/{saved_id}/data")
def saved_query_data(saved_id: UUID, session: Annotated[Session, Depends(get_db_session)],
                     identity: Annotated[Identity, Depends(get_identity_port)],
                     settings: Annotated[Settings, Depends(get_app_settings)],
                     fmt: Annotated[ApiFormat, Query(alias="format")] = "json",
                     x_api_key: Annotated[str | None, Header()] = None) -> StreamingResponse:
    def deliver(write):
        result = deliver_saved(session, presented=x_api_key, saved_id=saved_id, identity=identity, settings=settings, kind=fmt,
                               write=write)
        _refuse(result)
        return result

    return file_response(session, fmt, "Query result", deliver)
