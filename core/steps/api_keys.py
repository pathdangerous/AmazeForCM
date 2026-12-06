"""A saved query as an API (phase 7.34, T2; plan docs/plans/phase-7.34.md, assumptions 5 to 16). No model call.

The owner of a saved query creates a key for it: 32 random bytes, URL-safe, returned once in ApiKeyCreated and never again; only
its SHA-256 is stored. The owner lists their keys (never the key) and revokes one. A call presents the key: it is hashed, found by
its hash and compared in constant time; then the saved query's latest version runs as the key's user, entitlement asked now, and is
delivered as a file with one query_runs row naming the key by id. The key is never logged, stored or put in an error.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.domain.query import NotYourQuery
from core.repositories.api_keys import ApiKeyCurrent, ApiKeyRepository
from core.repositories.errors import ApiKeyNotFound, SavedQueryArchived
from core.repositories.saved_queries import SavedQueryRepository
from core.steps.errors import StepInputError
from core.steps.product_page import IdentityLike
from core.steps.query_run import Delivered, Refused, Writer, deliver_spec
from core.steps.result import StepResult
from core.steps.saved_queries import ColumnsRemoved, NothingLeft, _own, runnable
from ports.config import Settings
from ports.identity.base import User

KEY_BYTES = 32
LABEL_LENGTH = 80
ApiFormat = Literal["json", "csv", "txt"]


class ApiKeyInfo(BaseModel):
    id: UUID
    label: str
    created_at: datetime
    last_used_at: datetime | None
    revoked: bool
    revoked_at: datetime | None


class ApiKeyCreated(StepResult):
    """The one answer that carries the key."""

    outcome: Literal["api_key_created"] = "api_key_created"
    id: UUID
    label: str
    created_at: datetime
    key: str


class ApiKeysListed(StepResult):
    outcome: Literal["api_keys_listed"] = "api_keys_listed"
    saved_query_id: UUID
    keys: list[ApiKeyInfo]


class ApiKeyRevoked(StepResult):
    outcome: Literal["api_key_revoked"] = "api_key_revoked"
    id: UUID


class AlreadyRevoked(StepResult):
    outcome: Literal["already_revoked"] = "already_revoked"


class KeyInvalid(StepResult):
    """No key, an unknown key, a revoked key or a key whose user is gone: one answer for all."""

    outcome: Literal["key_invalid"] = "key_invalid"


class QueryArchived(StepResult):
    outcome: Literal["query_archived"] = "query_archived"


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _label(label: str) -> str:
    label = label.strip()
    if not 1 <= len(label) <= LABEL_LENGTH:
        raise StepInputError(f"A label must be 1 to {LABEL_LENGTH} characters")
    return label


def _info(key: ApiKeyCurrent, last: dict[UUID, datetime]) -> ApiKeyInfo:
    return ApiKeyInfo(id=key.id, label=key.label, created_at=key.created_at, last_used_at=last.get(key.id), revoked=key.revoked,
                      revoked_at=key.revoked_at)


def create_key(session: Session, *, user: User, saved_id: UUID, label: str) -> ApiKeyCreated:
    label = _label(label)
    SavedQueryRepository(session).lock(saved_id)  # the archive takes the same lock
    current = _own(session, saved_id, user)
    if current.archived:
        raise SavedQueryArchived(f"Saved query {saved_id} is archived")
    key = secrets.token_urlsafe(KEY_BYTES)
    repository = ApiKeyRepository(session)
    key_id = repository.create(owner_id=user.id, saved_query_id=saved_id, label=label, key_hash=key_hash(key))
    made = repository.get(key_id)
    return ApiKeyCreated(id=key_id, label=made.label, created_at=made.created_at, key=key)


def list_keys(session: Session, *, user: User, saved_id: UUID) -> ApiKeysListed:
    _own(session, saved_id, user)
    repository = ApiKeyRepository(session)
    keys = repository.for_saved_query(saved_id)
    last = repository.last_used([k.id for k in keys]) if keys else {}
    return ApiKeysListed(saved_query_id=saved_id, keys=[_info(k, last) for k in keys])


def revoke_key(session: Session, *, user: User, key_id: UUID) -> ApiKeyRevoked | AlreadyRevoked:
    repository = ApiKeyRepository(session)
    repository.lock(key_id)
    key = repository.get(key_id)
    if key is None or key.owner_id != user.id:
        raise ApiKeyNotFound(f"No API key {key_id}")  # another person's key is not found: its existence is hidden
    if key.revoked:
        return AlreadyRevoked()
    repository.revoke(key_id, by=user.id)
    return ApiKeyRevoked(id=key_id)


def resolve_key(session: Session, presented: str | None) -> ApiKeyCurrent | KeyInvalid:
    """The live key the caller presented, or key_invalid. Found by its hash (unique); the hashes compared in constant time."""
    if not presented:
        return KeyInvalid()
    wanted = key_hash(presented)
    key = ApiKeyRepository(session).by_hash(wanted)
    if key is None or not hmac.compare_digest(key.key_hash, wanted) or key.revoked:
        return KeyInvalid()
    return key


def deliver_saved(session: Session, *, presented: str | None, saved_id: UUID, identity: IdentityLike, settings: Settings,
                  kind: ApiFormat, write: Writer) -> Delivered | KeyInvalid | NotYourQuery | QueryArchived | ColumnsRemoved | NothingLeft | Refused:
    """One API call: the saved query's latest version on the latest release, as the key's user, exactly as Run in the app (no
    `drop`: a removed column is refused until the owner saves an edit)."""
    key = resolve_key(session, presented)
    if isinstance(key, KeyInvalid):
        return key
    if key.saved_query_id != saved_id:
        return NotYourQuery()
    user = identity.get_user(key.owner_id)
    if user is None:
        return KeyInvalid()
    current = SavedQueryRepository(session).get(saved_id)
    if current.archived:
        return QueryArchived()
    checked = runnable(session, current, user=user, identity=identity, drop=[])
    if not isinstance(checked, tuple):
        return checked
    context, spec, _ = checked
    return deliver_spec(session, context, spec, kind=kind, user=user, settings=settings, write=write,
                        saved=(current.id, current.version), api_key_id=key.id)
