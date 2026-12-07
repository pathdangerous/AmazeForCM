"""A second master source kept as its own copy, the gold copy hierarchy and the gold copy

Revision ID: 0057
Revises: 0056

Phase 7.37c (plan: docs/plans/phase-7.37c.md). No model call: mastering, matching and the gold copy are deterministic code.
Rules 1 and 7 hold: the hierarchy is a person's setting, versioned; every new table is append-only.

- ck_feed_master_sources_kind_and_provider and ck_securities_provider are re-created to accept the provider 'refinitiv'
  beside 'bloomberg' (the only change to 0055's tables; ck_security_xref_provider stays 'bloomberg': Bloomberg's copy).
- security_source_values: Refinitiv's copy. One version of one element of one security (value jsonb as delivered, NULL when
  it became blank; invalid_reason for an identifier that failed its check). trg_security_source_values_b_version needs
  version = the previous version of (security, provider, element) + 1. Provider 'refinitiv' only.
- gold_hierarchies: who wins over whom, on what field. One global sequence of versions (previous + 1, under the advisory
  lock 'amaze_gold_hierarchy'): a default provider order and per-element overrides; every provider known, none twice in
  one order, every override key a glossary element. Version 1 is written here (before the guard exists, as the glossary is
  seeded after the migrations): bloomberg then refinitiv; eqy_sh_out and eqy_free_float_pct refinitiv first.
- security_gold: one gold value of one element of one security, its winning provider, the hierarchy version and the load it
  came from; written only when the value or the winner changes.
- security_source_values and security_gold name a released load of their own feed (0055's amaze_guard_master_load()).
- amaze_delete_feed() (as 0056 left it), new version: refuses (dependent_objects_still_exist) while another feed's master
  rows name a security this feed first made; deletes the feed's gold rows and source values first.

No other guard is loosened. Downgrade stops, naming 0057, while a Refinitiv source or security, a source value, a gold row
or a hierarchy version after 1 exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
SOURCES = "feed_master_sources"
VALUES, HIERARCHIES, GOLD = "security_source_values", "gold_hierarchies", "security_gold"
PROVIDERS = "('bloomberg', 'refinitiv')"
FEED_TABLES = (GOLD, VALUES)  # deleted with their feed, before 0056's and 0055's
KIND_AND_PROVIDER = ("(kind IS NULL AND provider IS NULL) OR (kind IS NOT NULL AND provider IS NOT NULL "
                     f"AND kind = 'security_master' AND provider IN {PROVIDERS})")
KIND_AND_PROVIDER_0055 = ("(kind IS NULL AND provider IS NULL) OR (kind IS NOT NULL AND provider IS NOT NULL "
                          "AND kind = 'security_master' AND provider = 'bloomberg')")
# Master tables whose rows name a security (internal_id) and a feed: another feed's row naming this feed's security blocks
# the delete (it would fail on the foreign key to securities).
NAMING = ("security_source_values", "security_gold", "security_xref", "security_master", "security_equity",
          "security_issuer", "security_events", "match_conflict_decisions")


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delete_function_0056() -> str:
    return _module("0056")._delete_function_0056()


REFUSE_NAMED = ("    IF EXISTS (SELECT 1 FROM securities s WHERE s.feed_id = p_feed AND (\n"
                + "\n             OR ".join(f"EXISTS (SELECT 1 FROM {t} o WHERE o.internal_id = s.internal_id "
                                           "AND o.feed_id <> p_feed)" for t in NAMING)
                + ")) THEN\n"
                "        RAISE EXCEPTION 'feed % first made securities that other feeds'' master rows name', p_feed\n"
                "            USING ERRCODE = 'dependent_objects_still_exist';\n"
                "    END IF;\n")


def _delete_function_0057() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0056()
    assert text.count(start) == 1, "0057 expected exactly one set_config line"
    block = "".join(_module("0027")._delete_block(t, "feed_id = p_feed", t) for t in FEED_TABLES)
    return text.replace(start, REFUSE_NAMED + start + block)


VALUE_GUARD = """
CREATE FUNCTION amaze_guard_source_value() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
BEGIN
    SELECT COALESCE(max(version), 0) INTO last_version FROM security_source_values
     WHERE internal_id = NEW.internal_id AND provider = NEW.provider AND element_key = NEW.element_key;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'security_source_values: version % of % % is not the next version (%)', NEW.version,
            NEW.internal_id, NEW.element_key, last_version + 1 USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

# A provider list: an array of known providers, at least one, none twice.
HIERARCHY_GUARD = f"""
CREATE FUNCTION amaze_bad_provider_order(p_order jsonb) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN jsonb_typeof(p_order) IS DISTINCT FROM 'array' OR jsonb_array_length(p_order) = 0
            THEN 'an order names at least one provider'
        WHEN EXISTS (SELECT 1 FROM jsonb_array_elements(p_order) p
                      WHERE jsonb_typeof(p) <> 'string' OR NOT (p #>> '{{}}' IN {PROVIDERS}))
            THEN 'an order names an unknown provider'
        WHEN (SELECT count(*) FROM jsonb_array_elements_text(p_order))
             <> (SELECT count(DISTINCT p) FROM jsonb_array_elements_text(p_order) p)
            THEN 'an order names a provider twice'
    END
$$;

CREATE FUNCTION amaze_guard_gold_hierarchy() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
    bad text;
    element text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('amaze_gold_hierarchy'));
    SELECT COALESCE(max(version), 0) INTO last_version FROM gold_hierarchies;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'gold hierarchy: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    bad := amaze_bad_provider_order(to_jsonb(NEW.default_order));
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'gold hierarchy: the default order: %', bad USING ERRCODE = 'check_violation';
    END IF;
    FOR element IN SELECT k FROM jsonb_object_keys(NEW.overrides) AS k LOOP
        IF NOT EXISTS (SELECT 1 FROM glossary_elements g WHERE g.key = element) THEN
            RAISE EXCEPTION 'gold hierarchy: % is not a glossary element', element USING ERRCODE = 'check_violation';
        END IF;
        bad := amaze_bad_provider_order(NEW.overrides -> element);
        IF bad IS NOT NULL THEN
            RAISE EXCEPTION 'gold hierarchy: %: %', element, bad USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END $$;
"""

VALUE_GUARD_DROP = ("amaze_guard_gold_hierarchy()", "amaze_bad_provider_order(jsonb)", "amaze_guard_source_value()")


def _append_only(table: str) -> None:
    op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")


def _base(table: str) -> list:
    """id, created_at, a released load and its feed (as 0055's master tables), and the security."""
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("load_id", sa.Uuid(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("internal_id", sa.Text(), nullable=False),
        sa.Column("element_key", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"], name=op.f(f"fk_{table}_load_id_loads")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{table}_feed_id_feeds")),
        sa.ForeignKeyConstraint(["internal_id"], ["securities.internal_id"], name=op.f(f"fk_{table}_internal_id_securities")),
        sa.CheckConstraint("length(btrim(element_key)) > 0", name=op.f(f"ck_{table}_element_key")),
    ]


def _checks(kind_and_provider: str, securities_provider: str) -> None:
    op.drop_constraint(op.f(f"ck_{SOURCES}_kind_and_provider"), SOURCES, type_="check")
    op.create_check_constraint(op.f(f"ck_{SOURCES}_kind_and_provider"), SOURCES, kind_and_provider)
    op.drop_constraint(op.f("ck_securities_provider"), "securities", type_="check")
    op.create_check_constraint(op.f("ck_securities_provider"), "securities", securities_provider)


def upgrade() -> None:
    _checks(KIND_AND_PROVIDER, f"provider IN {PROVIDERS}")
    op.create_table(
        VALUES, *_base(VALUES),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("invalid_reason", sa.Text(), nullable=True),
        sa.UniqueConstraint("internal_id", "provider", "element_key", "version",
                            name=op.f(f"uq_{VALUES}_internal_id_provider_element_key_version")),
        sa.CheckConstraint("provider = 'refinitiv'", name=op.f(f"ck_{VALUES}_provider")),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{VALUES}_version")),
        sa.CheckConstraint("invalid_reason IS NULL OR length(btrim(invalid_reason)) > 0",
                           name=op.f(f"ck_{VALUES}_invalid_reason")),
    )
    op.create_table(
        HIERARCHIES,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("default_order", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{HIERARCHIES}")),
        sa.UniqueConstraint("version", name=op.f(f"uq_{HIERARCHIES}_version")),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{HIERARCHIES}_version")),
        sa.CheckConstraint("jsonb_typeof(overrides) = 'object'", name=op.f(f"ck_{HIERARCHIES}_overrides")),
        sa.CheckConstraint("length(btrim(decided_by)) > 0", name=op.f(f"ck_{HIERARCHIES}_decided_by")),
    )
    op.execute(f"INSERT INTO {HIERARCHIES} (version, default_order, overrides, decided_by) VALUES "
               "(1, ARRAY['bloomberg', 'refinitiv'], "
               "'{\"eqy_sh_out\": [\"refinitiv\", \"bloomberg\"], \"eqy_free_float_pct\": [\"refinitiv\", \"bloomberg\"]}', "
               "'seed')")
    op.create_table(
        GOLD, *_base(GOLD),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("hierarchy_version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["hierarchy_version"], [f"{HIERARCHIES}.version"],
                                name=op.f(f"fk_{GOLD}_hierarchy_version_{HIERARCHIES}")),
        sa.CheckConstraint(f"provider IN {PROVIDERS}", name=op.f(f"ck_{GOLD}_provider")),
        sa.CheckConstraint("jsonb_typeof(value) <> 'null'", name=op.f(f"ck_{GOLD}_value")),
    )
    op.create_index(op.f(f"ix_{GOLD}_internal_id_element_key"), GOLD, ["internal_id", "element_key"])
    op.execute(VALUE_GUARD)
    op.execute(HIERARCHY_GUARD)
    for table in (VALUES, GOLD):
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW "
                   "EXECUTE FUNCTION amaze_guard_master_load()")
    op.execute(f"CREATE TRIGGER trg_{VALUES}_b_version BEFORE INSERT ON {VALUES} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_source_value()")
    op.execute(f"CREATE TRIGGER trg_{HIERARCHIES}_a_guard BEFORE INSERT ON {HIERARCHIES} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_gold_hierarchy()")
    for table in (VALUES, HIERARCHIES, GOLD):
        _append_only(table)
    op.execute(_delete_function_0057())


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM {VALUES}) OR EXISTS (SELECT 1 FROM {GOLD})
               OR EXISTS (SELECT 1 FROM {HIERARCHIES} WHERE version > 1)
               OR EXISTS (SELECT 1 FROM securities WHERE provider <> 'bloomberg')
               OR EXISTS (SELECT 1 FROM {SOURCES} WHERE provider IS DISTINCT FROM 'bloomberg' AND provider IS NOT NULL) THEN
                RAISE EXCEPTION 'migration 0057 cannot be downgraded: there are Refinitiv sources or securities, source values, gold rows or gold hierarchy versions, which 0056 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0056())
    for table in (GOLD, HIERARCHIES, VALUES):
        op.drop_table(table)
    for function in VALUE_GUARD_DROP:
        op.execute(f"DROP FUNCTION {function}")
    _checks(KIND_AND_PROVIDER_0055, "provider = 'bloomberg'")
