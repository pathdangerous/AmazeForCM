"""Phase 7.27, T5 (plan docs/plans/phase-7.27.md, assumption 15): the consumer's data preview is gone, whole: the endpoint, the step, its
constant and the UI that showed it. "Get this data" is the only way to rows, and it goes through the compiler."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.steps import product_page
from tests.test_api_consumer_query import client, world  # noqa: F401

pytestmark = pytest.mark.anyio
APPS = Path(__file__).resolve().parents[1] / "apps"


def test_the_preview_step_its_constant_and_its_result_type_are_gone():
    for name in ("preview", "PREVIEW_ROWS", "Preview", "NoData", "_rows_of", "Export"):
        assert not hasattr(product_page, name), name


async def test_the_preview_endpoint_is_gone(world, client):  # noqa: F811
    response = await client.get("/api/consumer/products/syn_loadable/preview", headers={"X-Dev-User": "dev-requester"})
    assert response.status_code == 404 and response.json() == {"detail": "Not Found"}  # no such route (not a product answer)


def test_the_consumer_ui_has_no_preview_left():
    sources = [p for p in (APPS / "consumer-ui" / "src").rglob("*.ts*") if ".test." not in p.name and "test" not in p.parts]
    found = [f"{path.name}: {needle}" for path in sources
             for needle in ("ProductPreview", "/preview", "product-preview", "previewRows")
             if needle in path.read_text(encoding="utf-8")]
    assert found == []
