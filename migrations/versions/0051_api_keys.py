"""JSON and text downloads; a saved query as an API (phase 7.34)

Revision ID: 0051
Revises: 0050

Phase 7.34 (plan: docs/plans/phase-7.34.md, section 3). Built across T1 and T2 as one file, like 0045.

T1: query_runs gets two kinds, `json` and `txt` (ck_query_runs_kind, a new version; every old kind stays valid).

T2: api_keys (one key of one saved query: owner, label, the SHA-256 of the key; never the key) and api_key_events (`created`,
then at most one `revoked`), both append-only; the view api_key_current. A key is its saved query owner's and is never made on
an archived saved query (amaze_guard_api_key); only the key's owner writes its events, `revoked` needs `created`, each once
(amaze_guard_api_key_event and a unique constraint). query_runs gets `api_key_id` (no foreign key, like the rest of the table):
a run that names a key is a json, csv or txt delivery of a saved query (ck_query_runs_api_key).

Downgrade stops, naming 0051, while an api key, a json or txt run, or a run naming a key exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
KINDS_0045 = "kind IN ('view', 'csv', 'xlsx')"
KINDS_0051 = "kind IN ('view', 'csv', 'xlsx', 'json', 'txt')"
RUN_KEY = "api_key_id IS NULL OR (saved_query_id IS NOT NULL AND kind IN ('json', 'csv', 'txt'))"


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


KEY_GUARD = """
CREATE FUNCTION amaze_guard_api_key() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    owner text;
BEGIN
    SELECT owner_id INTO owner FROM saved_queries WHERE id = NEW.saved_query_id;
    IF NEW.owner_id IS DISTINCT FROM owner THEN
        RAISE EXCEPTION 'only the owner (%) of saved query % has a key for it, not %', owner, NEW.saved_query_id, NEW.owner_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM saved_query_events WHERE saved_query_id = NEW.saved_query_id AND event = 'archived') THEN
        RAISE EXCEPTION 'saved query % is archived: no key can be created for it', NEW.saved_query_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

EVENT_GUARD = """
CREATE FUNCTION amaze_guard_api_key_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    owner text;
BEGIN
    SELECT owner_id INTO owner FROM api_keys WHERE id = NEW.api_key_id;
    IF NEW."by" IS DISTINCT FROM owner THEN
        RAISE EXCEPTION 'only the owner (%) of api key % writes its events, not %', owner, NEW.api_key_id, NEW."by"
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.event = 'revoked' AND NOT EXISTS (SELECT 1 FROM api_key_events WHERE api_key_id = NEW.api_key_id
                                                                         AND event = 'created') THEN
        RAISE EXCEPTION 'api key % was never created: it cannot be revoked', NEW.api_key_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

CURRENT = """
CREATE VIEW api_key_current AS
SELECT k.id, k.owner_id, k.saved_query_id, k.label, k.key_hash, k.created_at, r.created_at AS revoked_at,
       r.created_at IS NOT NULL AS revoked
  FROM api_keys k LEFT JOIN api_key_events r ON r.api_key_id = k.id AND r.event = 'revoked'
"""


def upgrade() -> None:
    m0039 = _module("0039")
    op.drop_constraint(op.f("ck_query_runs_kind"), "query_runs", type_="check")
    op.create_check_constraint(op.f("ck_query_runs_kind"), "query_runs", KINDS_0051)

    op.create_table(
        "api_keys",
        *m0039._id_and_created(),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("saved_query_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),  # sha256 of the key, hex; the key itself is never stored
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_keys")),
        sa.ForeignKeyConstraint(["saved_query_id"], ["saved_queries.id"], name=op.f("fk_api_keys_saved_query_id")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_api_keys_key_hash")),
        sa.CheckConstraint("length(btrim(owner_id)) > 0", name=op.f("ck_api_keys_owner_id")),
        sa.CheckConstraint("length(btrim(label)) BETWEEN 1 AND 80", name=op.f("ck_api_keys_label")),
        sa.CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_api_keys_key_hash")),
    )
    op.create_index("ix_api_keys_saved_query_id", "api_keys", ["saved_query_id"])
    m0039._append_only("api_keys")

    op.create_table(
        "api_key_events",
        *m0039._id_and_created(),
        sa.Column("api_key_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_key_events")),
        sa.ForeignKeyConstraint(["api_key_id"], ["api_keys.id"], name=op.f("fk_api_key_events_api_key_id")),
        sa.UniqueConstraint("api_key_id", "event", name=op.f("uq_api_key_events_api_key_id_event")),
        sa.CheckConstraint("event IN ('created', 'revoked')", name=op.f("ck_api_key_events_event")),
        sa.CheckConstraint("length(btrim(by)) > 0", name=op.f("ck_api_key_events_by")),
    )
    m0039._append_only("api_key_events")

    op.execute(KEY_GUARD)
    op.execute("CREATE TRIGGER trg_api_keys_a_guard BEFORE INSERT ON api_keys FOR EACH ROW EXECUTE FUNCTION amaze_guard_api_key()")
    op.execute(EVENT_GUARD)
    op.execute("CREATE TRIGGER trg_api_key_events_a_guard BEFORE INSERT ON api_key_events FOR EACH ROW "
               "EXECUTE FUNCTION amaze_guard_api_key_event()")
    op.execute(CURRENT)

    op.add_column("query_runs", sa.Column("api_key_id", sa.Uuid(), nullable=True))  # no foreign key: like the rest of the table
    op.create_check_constraint(op.f("ck_query_runs_api_key"), "query_runs", RUN_KEY)
    op.create_index("ix_query_runs_api_key_id", "query_runs", ["api_key_id"], postgresql_where=sa.text("api_key_id IS NOT NULL"))


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM api_keys) OR EXISTS (SELECT 1 FROM query_runs WHERE kind IN ('json', 'txt')
                                                                                     OR api_key_id IS NOT NULL) THEN
                RAISE EXCEPTION 'migration 0051 cannot be downgraded: there are api keys, or json, txt or api query runs, '
                                'which 0050 cannot hold';
            END IF;
        END $$;
        """)
    op.drop_index("ix_query_runs_api_key_id", table_name="query_runs")
    op.drop_constraint(op.f("ck_query_runs_api_key"), "query_runs", type_="check")
    op.drop_column("query_runs", "api_key_id")
    op.execute("DROP VIEW api_key_current")
    op.drop_table("api_key_events")
    op.drop_table("api_keys")
    op.execute("DROP FUNCTION amaze_guard_api_key_event()")
    op.execute("DROP FUNCTION amaze_guard_api_key()")
    op.drop_constraint(op.f("ck_query_runs_kind"), "query_runs", type_="check")
    op.create_check_constraint(op.f("ck_query_runs_kind"), "query_runs", KINDS_0045)
