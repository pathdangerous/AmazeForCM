"""Get this data (phase 7.27; plan docs/plans/phase-7.27.md, section 5): the query builder, runs and saved queries for the
consumer-ui. The endpoint owns the transaction. A typed refusal of a step is an HTTP answer here and nowhere else:
not entitled is 403 with the route, an unknown product or nothing released is 404, each with its `outcome`.
"""

from __future__ import annotations

import csv
import tempfile
from collections.abc import Callable, Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from agents.query_builder import QueryBuilderAgent
from apps.api.deps import (current_user, get_app_settings, get_db_session, get_identity_port, get_query_builder_agent,
                           requester_user)
from apps.api.transactions import in_transaction as _in_transaction
from apps.api.transactions import read as _read
from core.domain.query import (BadOperatorForType, BadSpec, BadValue, NoReleasedData, NotYourQuery, QueryNotEntitled,
                               QueryProductNotFound, QuerySpec, TimedOut, TooManyRows, UnknownColumn)
from core.steps.query_propose import (REQUEST_LENGTH, QueryForm, QueryNotAllowed, QueryProposed, QueryRejected, propose_input,
                                      query_form, record_proposal, reject_proposal)
from core.steps.query_run import (Delivered, QueryResult, ResultPageOut, Writer, deliver_run, deliver_whole, run_page, run_query)
from core.steps.saved_queries import (Archived, ColumnsRemoved, NothingLeft, SavedQuery, archive_query, list_saved, new_version,
                                      run_saved, save_query)
from ports.config import Settings
from ports.identity import Identity, User

router = APIRouter(prefix="/api/consumer", tags=["consumer-query"])

DbSession = Annotated[Session, Depends(get_db_session)]
AnyUser = Annotated[User, Depends(current_user)]
Requester = Annotated[User, Depends(requester_user)]
IdentityPort = Annotated[Identity, Depends(get_identity_port)]
Builder = Annotated[QueryBuilderAgent, Depends(get_query_builder_agent)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CHUNK = 64 * 1024
SPOOL = 8 * 1024 * 1024  # a download is held in memory up to this size, then in a temporary file
SPEC_REFUSALS = (UnknownColumn, BadOperatorForType, BadValue, BadSpec)


def refuse(result) -> None:
    """The typed refusals of every product endpoint, as HTTP. A compiler refusal is 422, a download over the limit 413, a query
    that ran too long 408; each body is the refusal itself, so the page can say which filter or column."""
    if isinstance(result, QueryProductNotFound):
        raise HTTPException(status_code=404, detail={"outcome": "product_not_found", "code": result.code})
    if isinstance(result, QueryNotEntitled):
        raise HTTPException(status_code=403, detail={"outcome": "not_entitled", "route": result.route})
    if isinstance(result, NoReleasedData):
        raise HTTPException(status_code=404, detail={"outcome": "no_released_data"})
    if isinstance(result, SPEC_REFUSALS):
        raise HTTPException(status_code=422, detail=result.model_dump(mode="json"))
    if isinstance(result, TooManyRows):
        raise HTTPException(status_code=413, detail=result.model_dump(mode="json"))
    if isinstance(result, TimedOut):
        raise HTTPException(status_code=408, detail=result.model_dump(mode="json"))
    if isinstance(result, ColumnsRemoved):  # a saved query uses a column the product no longer has: the user confirms first
        raise HTTPException(status_code=409, detail=result.model_dump(mode="json"))
    if isinstance(result, NothingLeft):
        raise HTTPException(status_code=422, detail=result.model_dump(mode="json"))


class ProposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=REQUEST_LENGTH)]


@router.get("/products/{code}/query/form", response_model=QueryForm)
def get_form(code: str, session: DbSession, user: AnyUser, identity: IdentityPort) -> QueryForm:
    result = _read(session, lambda: query_form(session, code=code, user=user, identity=identity))
    refuse(result)
    return result


@router.post("/products/{code}/query/propose", response_model=QueryProposed)
def propose(code: str, body: ProposeBody, session: DbSession, user: Requester, identity: IdentityPort,
            agent: Builder) -> QueryProposed:
    """Entitlement first, then the model (the repository pattern: read, end the transaction, call, lock and check again,
    write). Nothing runs: the person confirms or edits the spec, then runs it."""
    agent_input = _read(session, lambda: propose_input(session, code=code, user=user, identity=identity, request=body.request))
    refuse(agent_input)
    try:
        return _in_transaction(session, lambda: record_proposal(session, agent=agent, agent_input=agent_input, user=user,
                                                                 identity=identity))
    except QueryNotAllowed as exc:
        refuse(exc.refusal)
        raise


@router.post("/products/{code}/query/proposals/{proposal_id}/reject", response_model=QueryRejected)
def start_over(code: str, proposal_id: UUID, session: DbSession, user: Requester) -> QueryRejected:
    result = _in_transaction(session, lambda: reject_proposal(session, proposal_id=proposal_id, user=user))
    if isinstance(result, NotYourQuery):  # another person's proposal: its existence is hidden
        raise HTTPException(status_code=404, detail="Not found")
    return result


# ---- run, page, download (T3)


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: QuerySpec
    proposal_id: UUID | None = None  # the QueryBuilderAgent's proposal this spec came from, if any


@router.post("/products/{code}/query/runs", response_model=QueryResult)
def run(code: str, body: RunBody, session: DbSession, user: AnyUser, identity: IdentityPort, settings: AppSettings) -> QueryResult:
    """Compiles and runs the spec in the body (never the proposal's): a person confirms or edits it before it runs. Approves the
    proposal, if one is named, after the query has run; records the run."""
    result = _in_transaction(session, lambda: run_query(session, code=code, spec=body.spec, user=user, identity=identity,
                                                         settings=settings, proposal_id=body.proposal_id))
    refuse(result)
    return result


@router.get("/query/runs/{run_id}/page", response_model=ResultPageOut)
def result_page(run_id: UUID, session: DbSession, user: AnyUser, identity: IdentityPort, settings: AppSettings,
                offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int | None, Query(ge=1)] = None) -> ResultPageOut:
    result = _read(session, lambda: run_page(session, run_id=run_id, user=user, identity=identity, settings=settings,
                                             offset=offset, limit=limit))
    refuse(result)
    return result


def _download(content: tempfile.SpooledTemporaryFile, media_type: str, filename: str) -> StreamingResponse:
    """The file was written inside the request (the session is closed once it ends); it is sent in chunks."""
    content.seek(0)

    def chunks():
        try:
            while block := content.read(CHUNK):
                yield block
        finally:
            content.close()

    return StreamingResponse(chunks(), media_type=media_type,
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _typed(value: Any, data_type: str) -> Any:
    """A JSON value as a spreadsheet cell: numbers as numbers, dates as dates; anything else as it is."""
    if value is None or not isinstance(value, str):
        return value
    try:
        if data_type == "decimal":
            return Decimal(value)
        if data_type == "date":
            return date.fromisoformat(value)
        if data_type == "datetime":
            return datetime.fromisoformat(value)
        if data_type == "integer":
            return int(value)
    except ValueError:
        pass
    return value


def _bold(sheet, value: str, font: Font) -> WriteOnlyCell:
    cell = WriteOnlyCell(sheet, value=value)
    cell.font = font
    return cell


def _csv_writer(out) -> Writer:
    def write(columns: list[str], data_types: list[str], rows: Iterator[list[Any]]) -> None:
        writer = csv.writer(out)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])

    return write


def _xlsx_writer(out, title: str) -> Writer:
    def write(columns: list[str], data_types: list[str], rows: Iterator[list[Any]]) -> None:
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet(title=title[:31])
        bold = Font(bold=True)
        sheet.append([_bold(sheet, label, bold) for label in columns])
        for row in rows:
            sheet.append([_typed(v, t) for v, t in zip(row, data_types, strict=True)])
        workbook.save(out)

    return write


def _file(session: Session, kind: str, title: str, deliver: Callable[[Writer], Delivered | object]) -> StreamingResponse:
    """One file, written inside the request: the run is recorded and committed only when the file was written whole."""
    if kind == "csv":
        out = tempfile.SpooledTemporaryFile(max_size=SPOOL, mode="w+", encoding="utf-8", newline="")
        writer, media = _csv_writer(out), "text/csv; charset=utf-8"
    else:
        out = tempfile.SpooledTemporaryFile(max_size=SPOOL)
        writer, media = _xlsx_writer(out, title), XLSX
    try:
        result = _in_transaction(session, lambda: deliver(writer))
        refuse(result)
    except BaseException:
        out.close()
        raise
    return _download(out, media, f"{result.product_code}{'' if title == result.product_code else '-query'}.{kind}")


@router.get("/query/runs/{run_id}/download.csv")
def run_csv(run_id: UUID, session: DbSession, user: AnyUser, identity: IdentityPort, settings: AppSettings) -> StreamingResponse:
    return _file(session, "csv", "Query result", lambda w: deliver_run(
        session, run_id=run_id, kind="csv", user=user, identity=identity, settings=settings, write=w))


@router.get("/query/runs/{run_id}/download.xlsx")
def run_xlsx(run_id: UUID, session: DbSession, user: AnyUser, identity: IdentityPort, settings: AppSettings) -> StreamingResponse:
    return _file(session, "xlsx", "Query result", lambda w: deliver_run(
        session, run_id=run_id, kind="xlsx", user=user, identity=identity, settings=settings, write=w))


# ---- my saved queries (T4)


class SaveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_code: str
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    spec: QuerySpec
    proposal_id: UUID | None = None


class VersionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    spec: QuerySpec


class RunSavedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    drop: list[str] = Field(default_factory=list, max_length=50)  # the columns the user confirmed to run without


@router.get("/saved-queries", response_model=list[SavedQuery])
def my_saved_queries(session: DbSession, user: AnyUser, identity: IdentityPort) -> list[SavedQuery]:
    return _read(session, lambda: list_saved(session, user=user, identity=identity))


@router.post("/saved-queries", response_model=SavedQuery)
def create_saved_query(body: SaveBody, session: DbSession, user: AnyUser, identity: IdentityPort) -> SavedQuery:
    result = _in_transaction(session, lambda: save_query(session, user=user, identity=identity, code=body.product_code,
                                                          name=body.name, spec=body.spec, proposal_id=body.proposal_id))
    refuse(result)
    return result


@router.post("/saved-queries/{saved_id}/versions", response_model=SavedQuery)
def edit_saved_query(saved_id: UUID, body: VersionBody, session: DbSession, user: AnyUser, identity: IdentityPort) -> SavedQuery:
    result = _in_transaction(session, lambda: new_version(session, user=user, identity=identity, saved_id=saved_id, name=body.name,
                                                           spec=body.spec))
    refuse(result)
    return result


@router.post("/saved-queries/{saved_id}/archive", response_model=Archived)
def archive_saved_query(saved_id: UUID, session: DbSession, user: AnyUser) -> Archived:
    return _in_transaction(session, lambda: archive_query(session, user=user, saved_id=saved_id))


@router.post("/saved-queries/{saved_id}/run", response_model=QueryResult)
def run_saved_query(saved_id: UUID, body: RunSavedBody, session: DbSession, user: AnyUser, identity: IdentityPort,
                    settings: AppSettings) -> QueryResult:
    """The latest version on the latest release. A column that left the product is answered 409 `columns_removed` until the
    user sends it back in `drop`."""
    result = _in_transaction(session, lambda: run_saved(session, user=user, identity=identity, settings=settings, saved_id=saved_id,
                                                         drop=body.drop))
    refuse(result)
    return result


@router.get("/products/{code}/download.csv")
def download_csv(code: str, session: DbSession, user: AnyUser, identity: IdentityPort, settings: AppSettings) -> StreamingResponse:
    return _file(session, "csv", code, lambda w: deliver_whole(
        session, code=code, kind="csv", user=user, identity=identity, settings=settings, write=w))


@router.get("/products/{code}/download.xlsx")
def download_xlsx(code: str, session: DbSession, user: AnyUser, identity: IdentityPort, settings: AppSettings) -> StreamingResponse:
    return _file(session, "xlsx", code, lambda w: deliver_whole(
        session, code=code, kind="xlsx", user=user, identity=identity, settings=settings, write=w))
