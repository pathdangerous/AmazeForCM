"""Phase 7.37c, T5 (plan docs/plans/phase-7.37c.md, 23 to 24): the Masters page shows the gold copy. A security's answer has
its providers and a gold view by Bhupen's sections (then "Other provider fields"): each field's gold value, winner, each
provider's value and whether they disagree, with its gold history. The list has Providers (B, R, B+R) and a "providers
disagree" filter. Read only; no model call."""

from __future__ import annotations

import pytest

from core.steps.gold_rules import set_gold_rules
from core.steps.masters_page import securities_list, security_detail
from tests.conftest import running_app
from tests.test_gold_copy import DEFAULT, INITIAL, mastered, noted  # noqa: F401 (fixtures)
from tests.test_mastering import files, source  # noqa: F401 (fixtures)
from tests.test_rft_mastering import TEAM, both, internal_of_figi, rft  # noqa: F401 (fixtures)


def field(shown, label: str):
    return next(f for s in shown.gold for f in s.fields if f.label == label)


def test_the_list_shows_who_holds_each_security_and_filters_disagreements(db_session, mastered):
    _, manifest = mastered
    listed = securities_list(db_session, q=None)
    providers = [s.providers for s in listed.securities]
    # B: the 10 Bloomberg-only and the security whose ISIN the undecided conflict carries (its record is not mastered)
    assert {p: providers.count(p) for p in set(providers)} == {"B": 11, "R": 10, "B+R": 89}
    rivermark = next(s for s in listed.securities if s.providers == "R")
    assert rivermark.name.startswith("Rivermark") and rivermark.isin  # from the gold copy
    disagree = securities_list(db_session, q=None, disagree=True)
    assert disagree.total == sum(1 for s in listed.securities if s.disagree) > 0
    assert {s.providers for s in disagree.securities} == {"B+R"}
    torn = noted(manifest, "gics_sector_differs")[0]
    assert internal_of_figi(db_session, torn["bbg_figi"]) in {s.internal_id for s in disagree.securities}


def test_a_security_whose_shares_differ_shows_refinitivs_gold_and_both_values(db_session, mastered):
    _, manifest = mastered
    internal = internal_of_figi(db_session, noted(manifest, "shares_outstanding_differs")[0]["bbg_figi"])
    shown = security_detail(db_session, internal)
    assert shown.providers == ["bloomberg", "refinitiv"]
    assert [s.section for s in shown.gold] == ["A", "B", "C", "D", "E", "J", "other"]
    assert shown.gold[-1].title == "Other provider fields"
    shares = field(shown, "EQY_SH_OUT")
    assert (shares.provider, shares.disagree) == ("refinitiv", True)
    assert shares.value == shares.values["refinitiv"] != shares.values["bloomberg"]
    assert [h.provider for h in shares.history] == ["bloomberg", "refinitiv"]


def test_a_gics_disagreement_is_bloombergs_with_refinitivs_value_visible(db_session, mastered):
    _, manifest = mastered
    internal = internal_of_figi(db_session, noted(manifest, "gics_sector_differs")[0]["bbg_figi"])
    gics = field(security_detail(db_session, internal), "GICS_SECTOR_NAME")
    assert (gics.provider, gics.disagree, gics.value) == ("bloomberg", True, gics.values["bloomberg"])
    assert gics.values["refinitiv"] not in (None, gics.value)


def test_refinitiv_only_fields_sit_under_other_provider_fields(db_session, mastered):
    _, manifest = mastered
    shown = security_detail(db_session, internal_of_figi(db_session, manifest["rows"][0]["bbg_figi"]))
    other = {f.element: f for f in shown.gold[-1].fields}
    assert {"ric", "perm_id", "issuer_perm_id", "trbc_economic_sector", "trbc_industry"} <= set(other)
    assert other["ric"].provider == "refinitiv" and other["ric"].label == "RIC"


def test_the_history_shows_a_hierarchy_change(db_session, mastered):
    _, manifest = mastered
    set_gold_rules(db_session, default_order=DEFAULT, overrides={**INITIAL, "eqy_sh_out": ["bloomberg", "refinitiv"]},
                   user=TEAM)
    internal = internal_of_figi(db_session, noted(manifest, "shares_outstanding_differs")[0]["bbg_figi"])
    shares = field(security_detail(db_session, internal), "EQY_SH_OUT")
    assert [(h.provider, h.hierarchy_version) for h in shares.history] == [("bloomberg", 1), ("refinitiv", 1),
                                                                           ("bloomberg", 2)]
    assert shares.value == shares.values["bloomberg"]


def test_a_refinitiv_only_security_is_shown_from_its_own_copy(db_session, mastered):
    listed = securities_list(db_session, q=None)
    only = next(s for s in listed.securities if s.providers == "R")
    shown = security_detail(db_session, only.internal_id)
    assert (shown.providers, shown.provider, shown.feed_code) == (["refinitiv"], "refinitiv", "syn_rft_master")
    assert {f.provider for s in shown.gold for f in s.fields if f.provider} == {"refinitiv"}


@pytest.mark.anyio
async def test_the_api_filters_disagreements(db_session, migrated_engine, mastered):
    db_session.commit()  # a GET ends its read with a rollback; the master must outlive it
    async with running_app(engine=migrated_engine, session=db_session) as client:
        listed = await client.get("/api/amaze/masters/securities", params={"disagree": "true"},
                                  headers={"X-Dev-User": "dev-data-steward"})
        assert listed.status_code == 200 and {s["providers"] for s in listed.json()["securities"]} == {"B+R"}
        one = listed.json()["securities"][0]["internal_id"]
        shown = (await client.get(f"/api/amaze/masters/securities/{one}", headers={"X-Dev-User": "dev-operator"})).json()
        assert shown["gold"][-1]["title"] == "Other provider fields"
