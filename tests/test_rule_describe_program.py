"""Phase 7.38, T4 (plan docs/plans/phase-7.38.md, section 7): a rule built by Describe it is an ordinary rule, so the generated
program (7.33a) and the ADF export (7.36) need no change. The bond feed is onboarded on the mock with "lot size is a multiple of
100" added by Describe it (built, previewed, added, approved with the step), then 7.33a's equivalence check runs on it: the program
and the engine give the same records and flags on every bond variant, the lot-size rule's included.
"""

from __future__ import annotations

import uuid

import pytest

from core.engine.run import configuration_of
from core.steps.codegen import code_for_feed
from core.steps.s00_intake import to_canonical
from ports.storage.local import LocalBlobStore
from tests.test_api_onboarding import Real, advance_to
from tests.test_commit_visibility import own_schema  # noqa: F401 (own_schema is a fixture)
from tests.test_feed_program import DEMO, engine_records, engine_run, load_program, program_records
from tests.test_rule_describe import LOT_100, onboarded_to_rules
from tests.test_demo_data_scores import generate

pytestmark = pytest.mark.anyio
CODE = "syn_bond_reference"


async def test_a_rule_built_by_describe_it_runs_the_same_in_the_generated_program_and_the_engine(own_schema, tmp_path):  # noqa: F811
    folder = generate(tmp_path / "demo")
    real = Real(own_schema, tmp_path)
    async with real.app() as r:
        oid, feed = await onboarded_to_rules(r, folder)
        built = await r.call("POST", f"/{oid}/rule-specs", json={"request": "lot size is a multiple of 100"})
        await r.call("POST", f"/{oid}/rule-specs/{built['proposal_id']}/preview", json={"spec": built["spec"], "size": 5})
        await r.call("POST", f"/{oid}/items", json={"kind": "rule", "spec": built["spec"], "built_from": built["proposal_id"],
                                                    "rule_key": built["rule_key"], "description": built["description"]})
        await advance_to(r, oid, "go_live")
        with real.sf() as session:
            config = configuration_of(session, uuid.UUID(feed))
            generated = code_for_feed(session, uuid.UUID(feed))

    [lot] = [rule for rule in config.rules if rule.rule_key == "lot_size_in_whole_lots"]
    assert lot.sql == LOT_100  # the SQL code wrote from the spec, stored as any rule's
    text = generated.files[f"pipeline/{CODE}.py"]
    assert repr(LOT_100) in text and "def rule_lot_size_in_whole_lots(" in text
    program = load_program(text, tmp_path)
    blobs = LocalBlobStore(tmp_path / "engine-blob")
    lot_flags = []
    for name in DEMO[CODE]:
        csv, _ = to_canonical((folder / name).read_bytes(), name, None)
        file = tmp_path / f"{name}.csv"
        file.write_bytes(csv)
        outcome = engine_run(config, csv, blobs)
        summary = program.main(str(file))
        if outcome.failed is None:
            assert summary["held"] is None and summary["exception_log"] == [], (name, summary["exception_log"])
            assert program_records(summary) == engine_records(outcome), name
            assert summary["flags"] == outcome.stages[2].detail["rules"], name
            lot_flags.append(summary["flags"].get("lot_size_in_whole_lots", 0))
        else:
            assert summary["held"] == outcome.failed.reason and summary["records"] == [], name
    assert lot_flags == [0, 7]  # v1 has no odd lot; v2 has 7 bonds at 250
    assert f"adf/{CODE}/pipeline.json" in generated.files  # the ADF export is made as for any feed
