"""feed_master_sources, securities and their master tables: the security master from one Bloomberg feed

Revision ID: 0055
Revises: 0054

Phase 7.37a (plan: docs/plans/phase-7.37a.md). No model call: mastering is deterministic code, like step 13. Rules 1 and 7
hold: the setting is a person's, versioned; every master table is append-only, a change is a new version or a new row.

- feed_master_sources: one version of a feed's master-source setting (kind and provider both NULL: not a master source; else
  security_master and bloomberg, the only ones in 7.37a). trg_feed_master_sources_a_guard takes the advisory lock
  'amaze_master_sources' and needs version = the feed's previous version + 1 and no other feed whose current version is the
  same kind and provider.
- securities: one internal ID per security ('AMZ' and six digits or more, from the sequence security_internal_id_seq, which
  the repository asks: no column default), unique per provider and provider id (the FIGI for Bloomberg).
- security_xref: one row per section A value that is new or changed for its security and identifier type.
- security_master (sections B, C, D), security_equity (E), security_issuer (J): one version of a security's fields
  (jsonb keyed by mnemonic). trg_<table>_b_version needs version = previous + 1 and only the table's mnemonics (the lists
  below are this migration's own: a later section map never changes them).
- security_events: not_in_latest_load / in_latest_load, never a delete.
- mastering_runs: one per load (unique load_id): mastered, or mastering_failed with its error. 'mastered' needs the feed to
  be the current master source.
- Every row above names a released load of its own feed (trg_<table>_a_guard, amaze_guard_master_load()). All of them are
  append-only, and have a feed_id: amaze_may_delete() needs no new branch.
- amaze_delete_feed() (as 0053 left it), new version: deletes the feed's rows of these tables first, children first.

No existing guard is loosened. Downgrade stops, naming 0055, while any of these tables has a row. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
SOURCES = "feed_master_sources"
SECTION_TABLES = ("security_master", "security_equity", "security_issuer")
# Deleted with their feed, in this order (children first), right after amaze_delete_feed() names the feed.
FEED_TABLES = ("security_xref", *SECTION_TABLES, "security_events", "mastering_runs", "securities", SOURCES)
# Both NULL, or both known. Written so that it is never NULL: a CHECK lets a NULL result through.
KIND_AND_PROVIDER = ("(kind IS NULL AND provider IS NULL) OR (kind IS NOT NULL AND provider IS NOT NULL "
                     "AND kind = 'security_master' AND provider = 'bloomberg')")
# fixtures/masters/bbg_sections.json when 0055 was written (tests/test_mastering.py compares).
XREF_FIELDS = ("ID_BB_GLOBAL", "ID_BB_UNIQUE", "ID_BB_COMPANY", "ID_BB_SEC_NUM_DES", "ID_BB_SEC_NUM_SRC", "ID_ISIN", "ID_CUSIP",
               "ID_SEDOL1", "ID_SEDOL2", "ID_COMMON", "ID_WERTPAPIER", "ID_CINS", "ID_BB_PARENT_CO",
               "ID_BB_ULTIMATE_PARENT_CO", "ID_LEI", "ID_MIC_PRIM_EXCH")
FIELDS = {
    "security_master": (
        "NAME", "LONG_COMP_NAME", "SHORT_NAME", "TICKER", "SECURITY_TYP", "SECURITY_TYP2", "MARKET_SECTOR_DES",
        "MARKET_SECTOR", "SECURITY_DES", "ISSUER", "ISSUER_NAME", "ID_BB_COMPANY", "PARSEKYABLE_DES", "FEED_SOURCE",
        "COUNTRY", "COUNTRY_ISO", "COUNTRY_FULL_NAME", "COUNTRY_OF_DOMICILE", "COUNTRY_OF_RISK", "EXCH_CODE",
        "ID_MIC_PRIM_EXCH", "PRIMARY_EXCHANGE_NAME", "CRNCY", "QUOTE_CRNCY", "SETTLE_CRNCY", "EQY_PRIM_SECURITY_COMP_EXCH",
        "INDUSTRY_SECTOR", "INDUSTRY_GROUP", "INDUSTRY_SUBGROUP", "GICS_SECTOR_NAME", "GICS_INDUSTRY_GROUP_NAME",
        "GICS_INDUSTRY_NAME", "GICS_SUB_INDUSTRY_NAME", "BICS_LEVEL_1_SECTOR_NAME", "BICS_LEVEL_2_INDUSTRY_GROUP_NAME",
        "BICS_LEVEL_3_INDUSTRY_NAME", "BICS_LEVEL_4_SUB_INDUSTRY_NAME"),
    "security_equity": (
        "EQY_SH_OUT", "EQY_FREE_FLOAT_PCT", "EQY_SH_OUT_REAL", "EQY_PRIM_SHARES_OUT", "EQY_DVD_YLD_IND", "EQY_DVD_YLD_12M",
        "EQY_BETA", "EQY_SPLIT_DT", "EQY_SPLIT_RATIO", "EQY_PRIM_SECURITY_COMP_EXCH", "VOTING_RIGHTS", "PAR_AMT",
        "MARKET_CAP", "CUR_MKT_CAP"),
    "security_issuer": (
        "ID_BB_ULTIMATE_PARENT_CO", "ID_LEI", "LEGAL_ENTITY", "PARENT_COMP_NAME", "ULT_PARENT_COMP_NAME",
        "CNTRY_OF_INCORPORATION", "CNTRY_OF_RISK", "INDUSTRY_SECTOR", "INDUSTRY_GROUP", "INDUSTRY_SUBGROUP"),
}


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delete_function_0053() -> str:
    return _module("0053")._delete_function_0053()


def _delete_function_0055() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0053()
    assert text.count(start) == 1, "0055 expected exactly one set_config line"
    block = "".join(_module("0027")._delete_block(t, "feed_id = p_feed", t) for t in FEED_TABLES)
    return text.replace(start, start + block)


SOURCE_GUARD = """
CREATE FUNCTION amaze_guard_feed_master_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
    holder text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('amaze_master_sources'));
    SELECT COALESCE(max(version), 0) INTO last_version FROM feed_master_sources WHERE feed_id = NEW.feed_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'feed master source: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind IS NOT NULL THEN
        SELECT f.code INTO holder
          FROM feed_master_sources s JOIN feeds f ON f.id = s.feed_id
         WHERE s.feed_id <> NEW.feed_id AND s.kind = NEW.kind AND s.provider = NEW.provider
           AND s.version = (SELECT max(version) FROM feed_master_sources WHERE feed_id = s.feed_id)
         LIMIT 1;
        IF holder IS NOT NULL THEN
            RAISE EXCEPTION 'feed master source: % is already the current % % source', holder, NEW.provider, NEW.kind
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

# Every master row names a released load of its own feed (securities: the load that first named it).
LOAD_GUARD = """
CREATE FUNCTION amaze_guard_master_load() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    row_load uuid := COALESCE(to_jsonb(NEW) ->> 'load_id', to_jsonb(NEW) ->> 'first_load_id')::uuid;
    load_status text;
    load_feed uuid;
BEGIN
    SELECT status, feed_id INTO load_status, load_feed FROM loads WHERE id = row_load;
    IF load_status IS DISTINCT FROM 'released' OR load_feed IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION '%: load % is not a released load of feed %', TG_TABLE_NAME, row_load, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

# TG_ARGV[0]: the table's mnemonics, comma-separated.
VERSION_GUARD = """
CREATE FUNCTION amaze_guard_security_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
    bad text;
BEGIN
    EXECUTE format('SELECT COALESCE(max(version), 0) FROM %I WHERE internal_id = $1', TG_TABLE_NAME)
        INTO last_version USING NEW.internal_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION '%: version % of % is not the next version (%)', TG_TABLE_NAME, NEW.version, NEW.internal_id,
            last_version + 1 USING ERRCODE = 'check_violation';
    END IF;
    SELECT k INTO bad FROM jsonb_object_keys(NEW.fields) AS k WHERE NOT (k = ANY (string_to_array(TG_ARGV[0], ','))) LIMIT 1;
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION '%: % is not a field of %', TG_TABLE_NAME, bad, TG_TABLE_NAME USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

XREF_GUARD = """
CREATE FUNCTION amaze_guard_security_xref() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (NEW.id_type = ANY (string_to_array(TG_ARGV[0], ','))) THEN
        RAISE EXCEPTION 'security_xref: % is not a section A field', NEW.id_type USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

RUN_GUARD = """
CREATE FUNCTION amaze_guard_mastering_run() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.outcome = 'mastered' AND NOT EXISTS (
        SELECT 1 FROM feed_master_sources s
         WHERE s.feed_id = NEW.feed_id AND s.kind IS NOT NULL
           AND s.version = (SELECT max(version) FROM feed_master_sources WHERE feed_id = NEW.feed_id)) THEN
        RAISE EXCEPTION 'mastering run: feed % is not the current master source', NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def _append_only(table: str) -> None:
    op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
               "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
    op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
               "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")


def _base(table: str, *, load_column: str = "load_id") -> list:
    """The columns and constraints every master table shares: id, created_at, a released load, its feed."""
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column(load_column, sa.Uuid(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.ForeignKeyConstraint([load_column], ["loads.id"], name=op.f(f"fk_{table}_{load_column}_loads")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{table}_feed_id_feeds")),
    ]


def _security(table: str) -> list:
    return [sa.Column("internal_id", sa.Text(), nullable=False),
            sa.ForeignKeyConstraint(["internal_id"], ["securities.internal_id"],
                                    name=op.f(f"fk_{table}_internal_id_securities"))]


def upgrade() -> None:
    op.create_table(
        SOURCES,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{SOURCES}_feed_id_feeds")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{SOURCES}")),
        sa.UniqueConstraint("feed_id", "version", name=op.f(f"uq_{SOURCES}_feed_id_version")),
        sa.CheckConstraint("version >= 1", name=op.f(f"ck_{SOURCES}_version")),
        sa.CheckConstraint(KIND_AND_PROVIDER, name=op.f(f"ck_{SOURCES}_kind_and_provider")),
        sa.CheckConstraint("length(btrim(decided_by)) > 0", name=op.f(f"ck_{SOURCES}_decided_by")),
    )
    op.execute(SOURCE_GUARD)
    op.execute(f"CREATE TRIGGER trg_{SOURCES}_a_guard BEFORE INSERT ON {SOURCES} FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_feed_master_source()")

    op.execute("CREATE SEQUENCE security_internal_id_seq")
    op.create_table(
        "securities",
        sa.Column("internal_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("first_load_id", sa.Uuid(), nullable=False),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("internal_id", name=op.f("pk_securities")),
        sa.ForeignKeyConstraint(["first_load_id"], ["loads.id"], name=op.f("fk_securities_first_load_id_loads")),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f("fk_securities_feed_id_feeds")),
        sa.UniqueConstraint("provider", "provider_id", name=op.f("uq_securities_provider_provider_id")),
        sa.CheckConstraint("internal_id ~ '^AMZ[0-9]{6,}$'", name=op.f("ck_securities_internal_id")),
        sa.CheckConstraint("provider = 'bloomberg'", name=op.f("ck_securities_provider")),
        sa.CheckConstraint("length(btrim(provider_id)) > 0", name=op.f("ck_securities_provider_id")),
    )
    op.create_table(
        "security_xref", *_base("security_xref"), *_security("security_xref"),
        sa.Column("id_type", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.CheckConstraint("length(btrim(value)) > 0", name=op.f("ck_security_xref_value")),
        sa.CheckConstraint("provider = 'bloomberg'", name=op.f("ck_security_xref_provider")),
    )
    op.create_index(op.f("ix_security_xref_internal_id_id_type"), "security_xref", ["internal_id", "id_type"])
    for table in SECTION_TABLES:
        op.create_table(
            table, *_base(table), *_security(table),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
            sa.UniqueConstraint("internal_id", "version", name=op.f(f"uq_{table}_internal_id_version")),
            sa.CheckConstraint("version >= 1", name=op.f(f"ck_{table}_version")),
            sa.CheckConstraint("jsonb_typeof(fields) = 'object'", name=op.f(f"ck_{table}_fields")),
        )
    op.create_table(
        "security_events", *_base("security_events"), *_security("security_events"),
        sa.Column("event", sa.Text(), nullable=False),
        sa.UniqueConstraint("internal_id", "load_id", name=op.f("uq_security_events_internal_id_load_id")),
        sa.CheckConstraint("event IN ('not_in_latest_load', 'in_latest_load')", name=op.f("ck_security_events_event")),
    )
    counts = ("securities", "new_securities", "versions", "gone", "skipped_rows")
    op.create_table(
        "mastering_runs", *_base("mastering_runs"),
        sa.Column("outcome", sa.Text(), nullable=False),
        *[sa.Column(c, sa.Integer(), server_default=sa.text("0"), nullable=False) for c in counts],
        sa.Column("error", sa.Text(), nullable=True),
        sa.UniqueConstraint("load_id", name=op.f("uq_mastering_runs_load_id")),
        sa.CheckConstraint("(outcome = 'mastered' AND error IS NULL) OR (outcome = 'mastering_failed' "
                           "AND error IS NOT NULL AND length(btrim(error)) > 0)", name=op.f("ck_mastering_runs_outcome")),
        sa.CheckConstraint(" AND ".join(f"{c} >= 0" for c in counts), name=op.f("ck_mastering_runs_counts")),
    )
    for function in (LOAD_GUARD, VERSION_GUARD, XREF_GUARD, RUN_GUARD):
        op.execute(function)
    for table in FEED_TABLES[:-1]:
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW "
                   "EXECUTE FUNCTION amaze_guard_master_load()")
    for table in SECTION_TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_b_version BEFORE INSERT ON {table} FOR EACH ROW "
                   f"EXECUTE FUNCTION amaze_guard_security_version('{','.join(FIELDS[table])}')")
    op.execute("CREATE TRIGGER trg_security_xref_b_type BEFORE INSERT ON security_xref FOR EACH ROW "
               f"EXECUTE FUNCTION amaze_guard_security_xref('{','.join(XREF_FIELDS)}')")
    op.execute("CREATE TRIGGER trg_mastering_runs_b_source BEFORE INSERT ON mastering_runs FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_mastering_run()")
    for table in FEED_TABLES:
        _append_only(table)
    op.execute(_delete_function_0055())


def downgrade() -> None:
    exists = " OR ".join(f"EXISTS (SELECT 1 FROM {t})" for t in FEED_TABLES)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF {exists} THEN
                RAISE EXCEPTION 'migration 0055 cannot be downgraded: there are master sources or mastered securities, which 0054 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0053())
    for table in FEED_TABLES:
        op.drop_table(table)
    op.execute("DROP SEQUENCE security_internal_id_seq")
    for function in ("amaze_guard_mastering_run", "amaze_guard_security_xref", "amaze_guard_security_version",
                     "amaze_guard_master_load", "amaze_guard_feed_master_source"):
        op.execute(f"DROP FUNCTION {function}()")
