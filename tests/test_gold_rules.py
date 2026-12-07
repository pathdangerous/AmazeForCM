"""Phase 7.37c, T3 (plan docs/plans/phase-7.37c.md, 14 to 17): the gold copy hierarchy, a person's versioned setting.

A default provider order and per-element overrides; version 1 is written by migration 0057 (Bhupen's example). An edit is
the next version; the same rules again write nothing. Refused by the step before anything is written, and by the database:
an unknown element, an unknown provider, a provider twice in one order. No model call."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.seed import seed_glossary
from core.steps.gold_rules import (
    DuplicateProvider,
    GoldRulesSaved,
    GoldRulesUnchanged,
    UnknownElement,
    UnknownProvider,
    gold_rules_of,
    set_gold_rules,
)
from tests.conftest import dev_user_for, running_app

TEAM = dev_user_for("backend_team")


@pytest.fixture(autouse=True)
def glossary(db_session):
    """The elements an override may name are the glossary's (seeded after the migrations, as on dev)."""
    seed_glossary(db_session)
INITIAL = {"default_order": ["bloomberg", "refinitiv"],
           "overrides": {"eqy_sh_out": ["refinitiv", "bloomberg"], "eqy_free_float_pct": ["refinitiv", "bloomberg"]}}


def test_version_1_is_bhupens_example(db_session):
    shown = gold_rules_of(db_session)
    assert shown.outcome == "gold_rules_shown" and shown.providers == ["bloomberg", "refinitiv"]
    assert (shown.current.version, shown.current.default_order, shown.current.overrides, shown.current.decided_by) == (
        1, INITIAL["default_order"], INITIAL["overrides"], "seed")
    assert [v.version for v in shown.versions] == [1]


def test_an_edit_is_the_next_version_and_the_same_rules_write_nothing(db_session):
    overrides = {**INITIAL["overrides"], "eqy_sh_out": ["bloomberg", "refinitiv"]}
    saved = set_gold_rules(db_session, default_order=INITIAL["default_order"], overrides=overrides, user=TEAM)
    assert isinstance(saved, GoldRulesSaved) and (saved.version.version, saved.version.decided_by) == (2, TEAM.id)
    same = set_gold_rules(db_session, default_order=INITIAL["default_order"], overrides=overrides, user=TEAM)
    assert isinstance(same, GoldRulesUnchanged) and same.outcome == "gold_rules_unchanged"
    assert [v.version for v in gold_rules_of(db_session).versions] == [1, 2]
    assert gold_rules_of(db_session).current.overrides["eqy_sh_out"] == ["bloomberg", "refinitiv"]


@pytest.mark.parametrize(("default_order", "overrides", "error", "outcome"), [
    (["bloomberg"], {"no_such_element": ["refinitiv"]}, UnknownElement, "unknown_element"),
    (["bloomberg", "factset"], {}, UnknownProvider, "unknown_provider"),
    (["bloomberg"], {"eqy_beta": ["refinitiv", "markit"]}, UnknownProvider, "unknown_provider"),
    (["bloomberg", "bloomberg"], {}, DuplicateProvider, "duplicate_provider"),
    (["bloomberg"], {"eqy_beta": ["refinitiv", "refinitiv"]}, DuplicateProvider, "duplicate_provider"),
])
def test_each_refusal_is_named_and_writes_nothing(db_session, default_order, overrides, error, outcome):
    with pytest.raises(error) as refused:
        set_gold_rules(db_session, default_order=default_order, overrides=overrides, user=TEAM)
    assert refused.value.outcome == outcome
    assert db_session.execute(text("SELECT count(*) FROM gold_hierarchies")).scalar_one() == 1


INSERT = ("INSERT INTO gold_hierarchies (version, default_order, overrides, decided_by) "
          "VALUES (:v, :d, CAST(:o AS jsonb), 'p')")


@pytest.mark.parametrize(("version", "default_order", "overrides", "match_"), [
    (3, ["bloomberg"], {}, "not the next version"),
    (2, ["factset"], {}, "unknown provider"),
    (2, ["bloomberg", "bloomberg"], {}, "twice"),
    (2, [], {}, "at least one provider"),
    (2, ["bloomberg"], {"no_such_element": ["bloomberg"]}, "not a glossary element"),
    (2, ["bloomberg"], {"eqy_beta": []}, "at least one provider"),
])
def test_the_database_guard_refuses_what_the_step_refuses(db_session, version, default_order, overrides, match_):
    with pytest.raises(DBAPIError, match=match_):
        with db_session.begin_nested():
            db_session.execute(text(INSERT), {"v": version, "d": default_order, "o": json.dumps(overrides)})


def test_hierarchy_versions_are_append_only(db_session):
    for sql in ("UPDATE gold_hierarchies SET decided_by = 'x'", "DELETE FROM gold_hierarchies",
                "TRUNCATE gold_hierarchies CASCADE"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql))


@pytest.mark.anyio
async def test_every_backend_role_reads_and_the_backend_team_sets(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session) as client:
        url = "/api/amaze/masters/gold-rules"
        for who in ("dev-data-steward", "dev-operator"):
            shown = await client.get(url, headers={"X-Dev-User": who})
            assert shown.status_code == 200 and shown.json()["outcome"] == "gold_rules_shown"
        assert (await client.get(url, headers={"X-Dev-User": "dev-requester"})).status_code == 403
        body = {"default_order": ["refinitiv", "bloomberg"], "overrides": {}}
        assert (await client.post(url, json=body, headers={"X-Dev-User": "dev-data-steward"})).status_code == 403
        bad = await client.post(url, json={"default_order": ["bloomberg"], "overrides": {"nope": ["bloomberg"]}},
                                headers={"X-Dev-User": "dev-backend-team"})
        assert bad.status_code == 422 and "nope" in bad.json()["detail"]
        assert (await client.post(url, json={"default_order": []}, headers={"X-Dev-User": "dev-backend-team"})).status_code == 422
        saved = await client.post(url, json=body, headers={"X-Dev-User": "dev-backend-team"})
        assert saved.status_code == 200, saved.text
        assert (saved.json()["outcome"], saved.json()["version"]["version"]) == ("gold_rules_saved", 2)
