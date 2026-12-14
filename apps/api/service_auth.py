"""Phase 7.41, T3 (plan docs/plans/phase-7.41.md, assumption 6): the service key another system sends to report an external
job's run. The key is the secret EXTERNAL_JOB_SERVICE_KEY, read through the Secrets port on every call (a changed key applies
at once), compared in constant time. It is read from the header only and never logged, stored, echoed or returned.

require_service_key   a FastAPI dependency; it runs before the body is read, so a caller without the key learns nothing else.
                      service_key_not_set (503) when the secret is not set; bad_service_key (401) when the header is missing
                      or wrong. The body is 7.34's shape: {"detail": {"outcome": ..., "message": ...}}.
"""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Depends, Header, HTTPException

from apps.api.deps import get_app_settings
from ports.config import Settings
from ports.secrets import SecretNotFound, get_secrets

SERVICE_KEY = "EXTERNAL_JOB_SERVICE_KEY"
HEADER = "X-Amaze-Service-Key"


def require_service_key(settings: Annotated[Settings, Depends(get_app_settings)],
                        x_amaze_service_key: Annotated[str | None, Header(alias=HEADER)] = None) -> None:
    try:
        expected = get_secrets(settings).get(SERVICE_KEY)
    except SecretNotFound:
        raise HTTPException(status_code=503, detail={
            "outcome": "service_key_not_set",
            "message": f"The service key is not set: the secret {SERVICE_KEY} is empty, so no job can report."}) from None
    presented = x_amaze_service_key or ""
    if not hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail={"outcome": "bad_service_key",
                                                     "message": f"The {HEADER} header is missing or wrong."})
