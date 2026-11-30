"""Make Riley Requester a consumer of the demo's product (phase 7.23): one grant, as the data owner would record it.

    python -m e2e.demo_consumer syn_security_master

The same environment e2e/serve_api.py gives the API (database amaze_test, schema e2e_story), then the real repository: the grant
is an append-only event of `product_grants`, so the story needs no other way in. The demo story calls it once the product exists,
with the API still running. Refused, like the API, when the database is the application's.
"""

from __future__ import annotations

import os
import sys

from e2e.prepare import BLOB, REPO_ROOT, SOURCES, NotTheTestDatabase, story_url


def main(product_code: str) -> None:
    os.environ["DATABASE_URL"] = story_url()  # set before anything reads the settings
    os.environ["SOURCE_CATALOGUE"] = str(SOURCES / "catalogue.json")
    os.environ["LOCAL_BLOB_ROOT"] = str(BLOB)
    os.environ["DROPZONE_ROOT"] = str(REPO_ROOT / "data" / "e2e" / "dropzone")
    from core.repositories.grants import ProductGrantRepository
    from core.repositories.products import ProductRepository
    from ports.db import get_sessionmaker

    with get_sessionmaker()() as session:
        product = ProductRepository(session).get_by_code(product_code)
        ProductGrantRepository(session).record(product_id=product.id, subject_type="user", subject="dev-requester",
                                               action="grant", decided_by="dev-operator")
        session.commit()
    print(f"granted dev-requester the product {product_code}")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except NotTheTestDatabase as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        sys.exit(1)
