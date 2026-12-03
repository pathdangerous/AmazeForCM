"""sla_configs, sla_levels, sla_breaches, escalation_sends, breach_closures: SLAs by event, with escalation

Revision ID: 0047
Revises: 0046

Phase 7.31 (plan: docs/plans/phase-7.31.md, sections 2 and 3). An SLA is a person's setting, not an agent's proposal; rule 7
holds: a change is a new version with all its levels, never an edit in place.

- sla_configs: one version of a feed's SLA (who, a note, running_long_minutes). trg_sla_configs_a_guard needs version = the
  feed's previous version + 1 (the first is 1).
- sla_levels: one level of one event (late, failed, running_long) of a version: minutes after the breach and the recipients.
  trg_sla_levels_a_guard: the config is the feed's latest and of the same feed; the level is the previous level of that config
  and event + 1 (no gap); level 1 is at 0 minutes, each later one has more; every recipient is a non-blank name; running_long
  needs running_long_minutes; late is refused while the feed's current schedule is one-time.
- sla_breaches: an event that happened; late names its due instant, the others their load; one each (partial unique indexes).
- escalation_sends: a level of a breach was sent, once (unique breach and level). trg_escalation_sends_a_guard: the breach is of
  the same feed and not closed, and level n needs level n - 1 sent first.
- breach_closures: one per breach (trg_breach_closures_a_guard: the breach is of the same feed).
- All five append-only (UPDATE, DELETE, TRUNCATE refused; a DELETE only while amaze_delete_feed() deletes the row's own feed:
  each table has a feed_id, so amaze_may_delete() needs no new branch). amaze_delete_feed() (last patched by 0039) also deletes
  them.

No existing guard is loosened. Downgrade stops, naming 0047, while any SLA row exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
TABLES = ("sla_configs", "sla_levels", "sla_breaches", "escalation_sends", "breach_closures")


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delete_function_0039() -> str:
    return _module("0039")._delete_function_0039()


def _delete_function_0047() -> str:
    m27 = _module("0027")
    block = "".join(m27._delete_block(t, "feed_id = p_feed", t)
                    for t in ("escalation_sends", "breach_closures", "sla_breaches", "sla_levels", "sla_configs"))
    text = _delete_function_0039().replace("CREATE FUNCTION amaze_delete_feed", "CREATE OR REPLACE FUNCTION amaze_delete_feed", 1)
    needle = "    DELETE FROM delivery_alerts WHERE"
    assert text.count(needle) == 1, "0047 expected exactly one delivery_alerts delete block"
    return text.replace(needle, block + needle)


GUARDS = """
CREATE FUNCTION amaze_guard_sla_config() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
BEGIN
    SELECT COALESCE(max(version), 0) INTO last_version FROM sla_configs WHERE feed_id = NEW.feed_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'sla config: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_sla_level() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cfg sla_configs%ROWTYPE;
    latest integer;
    prev_level integer;
    prev_minutes integer;
    schedule_kind text;
BEGIN
    SELECT * INTO cfg FROM sla_configs WHERE id = NEW.sla_config_id;
    IF NOT FOUND OR cfg.feed_id IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'sla level: config % is not an SLA of feed %', NEW.sla_config_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT max(version) INTO latest FROM sla_configs WHERE feed_id = cfg.feed_id;
    IF cfg.version <> latest THEN
        RAISE EXCEPTION 'sla level: levels go on the feed''s latest SLA version (%) only, not version %', latest, cfg.version
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.recipients IS NULL OR cardinality(NEW.recipients) < 1
       OR EXISTS (SELECT 1 FROM unnest(NEW.recipients) r WHERE r IS NULL OR btrim(r) = '') THEN
        RAISE EXCEPTION 'sla level: recipients must name at least one person, none blank' USING ERRCODE = 'check_violation';
    END IF;
    SELECT level, minutes INTO prev_level, prev_minutes FROM sla_levels
     WHERE sla_config_id = NEW.sla_config_id AND event = NEW.event ORDER BY level DESC LIMIT 1;
    IF NEW.level <> COALESCE(prev_level, 0) + 1 THEN
        RAISE EXCEPTION 'sla level: % is not the next level (%) of %', NEW.level, COALESCE(prev_level, 0) + 1, NEW.event
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level = 1 AND NEW.minutes <> 0 THEN
        RAISE EXCEPTION 'sla level: level 1 starts at 0 minutes, not %', NEW.minutes USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level > 1 AND NEW.minutes <= prev_minutes THEN
        RAISE EXCEPTION 'sla level: level % needs more minutes than level % (%)', NEW.level, prev_level, prev_minutes
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.event = 'running_long' AND cfg.running_long_minutes IS NULL THEN
        RAISE EXCEPTION 'sla level: running_long levels need running_long_minutes on the SLA version'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.event = 'late' THEN
        SELECT kind INTO schedule_kind FROM feed_schedules WHERE feed_id = cfg.feed_id ORDER BY version DESC LIMIT 1;
        IF schedule_kind = 'one_time' THEN
            RAISE EXCEPTION 'sla level: a one-time feed has no late event' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_escalation_send() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    breach_feed uuid;
BEGIN
    SELECT feed_id INTO breach_feed FROM sla_breaches WHERE id = NEW.breach_id;
    IF breach_feed IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'escalation send: breach % is not of feed %', NEW.breach_id, NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM breach_closures WHERE breach_id = NEW.breach_id) THEN
        RAISE EXCEPTION 'escalation send: breach % is closed; no further level is sent', NEW.breach_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level > 1 AND NOT EXISTS (SELECT 1 FROM escalation_sends WHERE breach_id = NEW.breach_id AND level = NEW.level - 1) THEN
        RAISE EXCEPTION 'escalation send: level % of breach % before level % (level 1 first)', NEW.level, NEW.breach_id,
            NEW.level - 1 USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_breach_closure() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT feed_id FROM sla_breaches WHERE id = NEW.breach_id) IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'breach closure: breach % is not of feed %', NEW.breach_id, NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

GUARDED = (("sla_configs", "amaze_guard_sla_config"), ("sla_levels", "amaze_guard_sla_level"),
           ("escalation_sends", "amaze_guard_escalation_send"), ("breach_closures", "amaze_guard_breach_closure"))


def _id_and_created() -> list[sa.Column]:
    return [sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False)]


def _feed(table: str) -> list:
    return [sa.Column("feed_id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{table}_feed_id_feeds")),
            sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))]


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


EVENT_SQL = "event IN ('late', 'failed', 'running_long')"


def upgrade() -> None:
    op.create_table(
        "sla_configs", *_id_and_created(), *_feed("sla_configs"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("running_long_minutes", sa.Integer(), nullable=True),
        sa.UniqueConstraint("feed_id", "version", name=op.f("uq_sla_configs_feed_id_version")),
        _ck("sla_configs", "version", "version >= 1"),
        _ck("sla_configs", "decided_by", "length(btrim(decided_by)) > 0"),
        _ck("sla_configs", "running_long_minutes", "running_long_minutes IS NULL OR running_long_minutes BETWEEN 1 AND 1440"),
    )
    op.create_table(
        "sla_levels", *_id_and_created(), *_feed("sla_levels"),
        sa.Column("sla_config_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column("recipients", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(["sla_config_id"], ["sla_configs.id"], name=op.f("fk_sla_levels_sla_config_id_sla_configs")),
        sa.UniqueConstraint("sla_config_id", "event", "level", name=op.f("uq_sla_levels_sla_config_id_event_level")),
        _ck("sla_levels", "event", EVENT_SQL),
        _ck("sla_levels", "level", "level BETWEEN 1 AND 4"),
        _ck("sla_levels", "minutes", "minutes BETWEEN 0 AND 10080"),
        _ck("sla_levels", "recipients", "cardinality(recipients) >= 1"),
    )
    op.create_table(
        "sla_breaches", *_id_and_created(), *_feed("sla_breaches"),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("load_id", sa.Uuid(), nullable=True),
        sa.Column("sla_config_id", sa.Uuid(), nullable=False),
        sa.Column("breached_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"], name=op.f("fk_sla_breaches_load_id_loads")),
        sa.ForeignKeyConstraint(["sla_config_id"], ["sla_configs.id"], name=op.f("fk_sla_breaches_sla_config_id_sla_configs")),
        _ck("sla_breaches", "event", EVENT_SQL),
        _ck("sla_breaches", "due_or_load", "(event = 'late' AND due_at IS NOT NULL AND load_id IS NULL) "
                                           "OR (event <> 'late' AND load_id IS NOT NULL AND due_at IS NULL)"),
        _ck("sla_breaches", "detail", "length(btrim(detail)) > 0"),
    )
    op.create_index("uq_sla_breaches_due", "sla_breaches", ["feed_id", "event", "due_at"], unique=True,
                    postgresql_where=sa.text("event = 'late'"))
    op.create_index("uq_sla_breaches_load", "sla_breaches", ["feed_id", "event", "load_id"], unique=True,
                    postgresql_where=sa.text("event <> 'late'"))
    op.create_table(
        "escalation_sends", *_id_and_created(), *_feed("escalation_sends"),
        sa.Column("breach_id", sa.Uuid(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("recipients", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["breach_id"], ["sla_breaches.id"], name=op.f("fk_escalation_sends_breach_id_sla_breaches")),
        sa.UniqueConstraint("breach_id", "level", name=op.f("uq_escalation_sends_breach_id_level")),
        _ck("escalation_sends", "level", "level BETWEEN 1 AND 4"),
        _ck("escalation_sends", "recipients", "cardinality(recipients) >= 1"),
    )
    op.create_table(
        "breach_closures", *_id_and_created(), *_feed("breach_closures"),
        sa.Column("breach_id", sa.Uuid(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("load_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["breach_id"], ["sla_breaches.id"], name=op.f("fk_breach_closures_breach_id_sla_breaches")),
        sa.ForeignKeyConstraint(["load_id"], ["loads.id"], name=op.f("fk_breach_closures_load_id_loads")),
        sa.UniqueConstraint("breach_id", name=op.f("uq_breach_closures_breach_id")),
        _ck("breach_closures", "reason", "length(btrim(reason)) > 0"),
    )
    op.execute(GUARDS)
    for table, function in GUARDED:
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
    for table in TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
        op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")
    op.execute(_delete_function_0047())


def downgrade() -> None:
    exists = " OR ".join(f"EXISTS (SELECT 1 FROM {t})" for t in TABLES)
    op.execute(
        f"""
        DO $$
        BEGIN
            IF {exists} THEN
                RAISE EXCEPTION 'migration 0047 cannot be downgraded: there are SLA rows, which 0046 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0039().replace("CREATE FUNCTION amaze_delete_feed", "CREATE OR REPLACE FUNCTION amaze_delete_feed", 1))
    for table in reversed(TABLES):
        op.drop_table(table)
    for _table, function in GUARDED:
        op.execute(f"DROP FUNCTION {function}()")
